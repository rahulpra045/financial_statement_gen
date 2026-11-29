"""Checks GitHub Releases for a newer version and stages it safely.

An update is a zip (fsgen-app-X.Y.Z.zip) holding the `fsgen/` folder. It is verified against a SHA-256
checksum and unpacked into the user's own app folder (never over the installed files). `run.py` starts the
newest verified copy. Nothing is downloaded or installed unless the user asks; no client data is sent."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional
from urllib.parse import urljoin, urlparse

from . import __version__
from .settings import app_dir

UPDATE_REPO = "rahulpra045/financial_statement_gen"  # "owner/name" of the GitHub repository that holds the releases
API_BASE = "https://api.github.com"
WEB_BASE = "https://github.com"
API_HOSTS = {"api.github.com"}
DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
                  "github-releases.githubusercontent.com"}
MAX_ZIP = 50 * 1024 * 1024
MAX_UNPACKED = 80 * 1024 * 1024
UA = "fsgen-updater"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ASSET_RE = re.compile(r"^fsgen-app-(\d+\.\d+\.\d+)\.zip$")


class UpdateError(Exception):
    """A problem worth showing to the user in plain words."""


class RateLimited(UpdateError):
    """GitHub is limiting API requests (common on shared office internet connections)."""


def runtime_level() -> int:
    """Version of the program shell running this code (set by run.py)."""
    try:
        return int(os.environ.get("FSGEN_RUNTIME", "1"))
    except ValueError:
        return 1


def parse_version(text) -> Optional[tuple]:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", str(text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def version_text(t: tuple) -> str:
    return ".".join(str(x) for x in t)


@dataclass
class Release:
    tag: str
    version: str
    notes: str
    asset_name: str
    asset_url: str
    sha_url: str = ""
    digest: str = ""
    html_url: str = ""
    published: str = ""

    def to_dict(self) -> dict:
        return {"tag": self.tag, "version": self.version, "notes": self.notes,
                "html_url": self.html_url, "published": self.published}


# ---- network helpers -------------------------------------------------------------------------------
def _check_url(url: str, hosts: set, allow_http: bool) -> None:
    u = urlparse(url)
    if u.scheme != "https" and not (allow_http and u.scheme == "http"):
        raise UpdateError("Only secure (https) addresses are allowed for updates.")
    if (u.hostname or "").lower() not in hosts:
        raise UpdateError(f"Updates may not be downloaded from {u.hostname}.")


def _get(url, hosts, allow_http, max_bytes, timeout=15, accept=None) -> bytes:
    _check_url(url, hosts, allow_http)
    headers = {"User-Agent": UA}
    if accept:
        headers["Accept"] = accept
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
            _check_url(r.geturl(), hosts, allow_http)  # after any redirect
            data = r.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("No release was found. Check the repository name (owner/name), that it is public, "
                              "and that it has a published release.") from None
        if e.code in (403, 429):
            raise RateLimited("GitHub is limiting requests right now. Try again in a few minutes.") from None
        raise UpdateError(f"GitHub returned an error ({e.code}).") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise UpdateError("Could not reach GitHub. Check the internet connection and try again.") from None
    if len(data) > max_bytes:
        raise UpdateError("The download is larger than expected, so it was refused.")
    return data


def _latest_via_web(repo: str, web_base: str, hosts: set, allow_http: bool) -> Release:
    """Fallback that does not use the rate-limited API: read the tag GitHub redirects /releases/latest to."""
    url = f"{web_base}/{repo}/releases/latest"
    _check_url(url, hosts, allow_http)

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=15)
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location", "") if e.code in (301, 302, 303, 307, 308) else ""
    except (urllib.error.URLError, TimeoutError, OSError):
        raise UpdateError("Could not reach GitHub. Check the internet connection and try again.") from None
    else:
        loc = ""
    target = urljoin(url, loc) if loc else ""
    _check_url(target, hosts, allow_http) if target else None
    m = re.search(r"/releases/tag/(v?\d+\.\d+\.\d+)$", urlparse(target).path) if target else None
    if not m:
        raise UpdateError("No release was found. Check the repository name (owner/name), that it is public, "
                          "and that it has a published release.")
    tag = m.group(1)
    vtxt = version_text(parse_version(tag))
    name = f"fsgen-app-{vtxt}.zip"
    base = f"{web_base}/{repo}/releases/download/{tag}"
    return Release(tag=tag, version=vtxt, notes="", asset_name=name, asset_url=f"{base}/{name}",
                   sha_url=f"{base}/{name}.sha256", html_url=f"{web_base}/{repo}/releases/tag/{tag}")


def fetch_latest(repo: str, api_base: str = API_BASE, hosts: Optional[set] = None, allow_http: bool = False,
                 web_base: str = WEB_BASE) -> Release:
    repo = (repo or "").strip()
    if not _REPO_RE.match(repo):
        raise UpdateError("Enter the GitHub repository as owner/name, for example myfirm/fsgen.")
    try:
        raw = _get(f"{api_base}/repos/{repo}/releases/latest", hosts or API_HOSTS, allow_http, 2_000_000,
                   accept="application/vnd.github+json")
    except RateLimited as limited:
        try:
            return _latest_via_web(repo, web_base, hosts or DOWNLOAD_HOSTS, allow_http)
        except UpdateError:
            raise limited from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise UpdateError("GitHub sent a reply that could not be understood.") from None
    ver = parse_version(data.get("tag_name"))
    if ver is None:
        raise UpdateError(f"The latest release is tagged '{data.get('tag_name')}', which is not a version like v1.2.3.")
    vtxt = version_text(ver)
    assets = data.get("assets") or []
    app = next((a for a in assets if (_ASSET_RE.match(a.get("name", "")) or [None, ""])[1] == vtxt), None)
    if app is None:
        raise UpdateError(f"Release {data.get('tag_name')} has no update package (fsgen-app-{vtxt}.zip).")
    sha = next((a for a in assets if a.get("name") == app["name"] + ".sha256"), None)
    digest = app.get("digest", "") if str(app.get("digest", "")).startswith("sha256:") else ""
    return Release(tag=data["tag_name"], version=vtxt, notes=(data.get("body") or "")[:6000],
                   asset_name=app["name"], asset_url=app.get("browser_download_url", ""),
                   sha_url=(sha or {}).get("browser_download_url", ""), digest=digest,
                   html_url=data.get("html_url", ""), published=data.get("published_at", ""))


def check(repo: str, current: str = __version__, **kw) -> dict:
    rel = fetch_latest(repo, **kw)
    cur, new = parse_version(current) or (0, 0, 0), parse_version(rel.version)
    return {"current": current, "latest": rel.version, "available": new > cur, "release": rel}


# ---- staging ---------------------------------------------------------------------------------------
def overlay_root(home=None) -> Path:
    return app_dir(home) / "app"


def list_overlays(home=None) -> list:
    """Verified, usable installed updates as [(version_tuple, path)], newest first."""
    out = []
    root = overlay_root(home)
    if root.is_dir():
        for d in root.iterdir():
            v = parse_version(d.name)
            if v and (d / ".ok").exists() and not (d / ".bad").exists() and (d / "fsgen" / "__init__.py").exists():
                out.append((v, d))
    return sorted(out, reverse=True)


def pending_version(home=None, running: str = __version__) -> Optional[str]:
    """An installed update newer than the version running now (needs a restart)."""
    run = parse_version(running) or (0, 0, 0)
    ov = list_overlays(home)
    return version_text(ov[0][0]) if ov and ov[0][0] > run else None


def _unsafe_member(name: str) -> bool:
    """True for a zip entry name that could land outside fsgen/ on Windows, macOS or Linux."""
    if not name or "\\" in name or ":" in name or name.startswith("/"):
        return True  # backslashes, drive letters / NTFS streams, absolute paths
    parts = name.split("/")  # the raw name, so doubled slashes and "." / ".." segments are all caught
    if parts[0] != "fsgen" or any(p in ("", ".", "..") for p in parts):
        return True
    w = PureWindowsPath(name)
    return bool(w.drive or w.root)


def _expected_hash(rel: Release, hosts, allow_http) -> str:
    if rel.sha_url:
        txt = _get(rel.sha_url, hosts, allow_http, 4096).decode("utf-8", "replace")
        m = re.search(r"\b([0-9a-fA-F]{64})\b", txt)
        if m:
            return m.group(1).lower()
    if rel.digest:
        return rel.digest.split(":", 1)[1].strip().lower()
    raise UpdateError("This release has no checksum file, so it was not installed.")


def download_and_stage(rel: Release, home=None, hosts: Optional[set] = None, allow_http: bool = False) -> Path:
    hosts = hosts or DOWNLOAD_HOSTS
    expected = _expected_hash(rel, hosts, allow_http)
    blob = _get(rel.asset_url, hosts, allow_http, MAX_ZIP, timeout=60)
    if hashlib.sha256(blob).hexdigest() != expected:
        raise UpdateError("The downloaded file does not match its checksum, so it was not installed.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise UpdateError("The downloaded update is not a valid zip file.") from None
    members = [i for i in zf.infolist() if not i.is_dir()]
    total = 0
    for i in members:
        if _unsafe_member(i.filename):
            raise UpdateError("The update contains unexpected files, so it was not installed.")
        total += i.file_size
    if total > MAX_UNPACKED:
        raise UpdateError("The update is larger than expected, so it was not installed.")
    root = overlay_root(home)
    root.mkdir(parents=True, exist_ok=True)
    stage = root / f".staging-{uuid.uuid4().hex[:8]}"
    try:
        try:
            for i in members:
                dest = stage / i.filename
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(i))
        except OSError as e:
            raise UpdateError(f"The update could not be unpacked ({e.__class__.__name__}), so it was not installed.") from None
        init = stage / "fsgen" / "__init__.py"
        m = re.search(r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8")) if init.exists() else None
        if not m or m.group(1) != rel.version:
            raise UpdateError("The update's version does not match the release, so it was not installed.")
        need = re.search(r"REQUIRES_RUNTIME\s*=\s*(\d+)", init.read_text(encoding="utf-8"))
        if need and int(need.group(1)) > runtime_level():
            raise UpdateError(f"Version {rel.version} needs a new full installation and cannot be applied as a small update. "
                              f"Download the latest Windows package from {rel.html_url or 'the releases page'} "
                              f"and replace your program folder.")
        if not (stage / "fsgen" / "ui" / "index.html").exists():
            raise UpdateError("The update is missing its screens, so it was not installed.")
        (stage / ".ok").write_text(json.dumps({"version": rel.version, "sha256": expected,
                                                "installed": datetime.now().isoformat(timespec="seconds")}))
        final = root / rel.version
        if final.exists():
            shutil.rmtree(final)
        stage.rename(final)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    for _, old in list_overlays(home)[2:]:  # keep the two newest
        shutil.rmtree(old, ignore_errors=True)
    return final
