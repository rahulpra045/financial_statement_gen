import hashlib
import http.client
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from fsgen import __version__, updater
from fsgen.server import make_server

REPO = Path(__file__).resolve().parent.parent


def make_zip(version="9.9.9", extra=None, drop=()):
    files = {"fsgen/__init__.py": f'__version__ = "{version}"\n', "fsgen/ui/index.html": "<html></html>"}
    files.update(extra or {})
    for d in drop:
        files.pop(d)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, c in files.items():
            z.writestr(n, c)
    return buf.getvalue()


class FakeGitHub:
    """Imitates the two GitHub endpoints the updater uses, on this machine."""

    def __init__(self):
        self.release, self.files, self.status = None, {}, 200
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                parts = self.path.strip("/").split("/")
                if self.path == "/owner/repo/releases/latest":  # the web redirect (not the API)
                    if outer.release is None:
                        self.send_response(404); self.end_headers(); return
                    self.send_response(302)
                    self.send_header("Location", f"/owner/repo/releases/tag/{outer.release['tag_name']}")
                    self.end_headers(); return
                if len(parts) == 6 and parts[:2] == ["owner", "repo"] and parts[2:4] == ["releases", "download"]:
                    body = outer.files.get(parts[5])
                    if body is None:
                        self.send_response(404); self.end_headers(); return
                    self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                    self.wfile.write(body); return
                if self.path == "/repos/owner/repo/releases/latest":
                    if outer.status != 200:
                        self.send_response(outer.status); self.end_headers(); return
                    body = json.dumps(outer.release).encode()
                elif self.path.startswith("/dl/") and self.path[4:] in outer.files:
                    body = outer.files[self.path[4:]]
                else:
                    self.send_response(404); self.end_headers(); return
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()

    @property
    def kw(self):
        return {"api_base": f"http://127.0.0.1:{self.port}", "hosts": {"127.0.0.1"}, "allow_http": True,
                "web_base": f"http://127.0.0.1:{self.port}"}

    @property
    def stage_kw(self):
        return {"hosts": {"127.0.0.1"}, "allow_http": True}

    def publish(self, version="9.9.9", blob=None, sha="good", digest=False, tag=None, name=None):
        blob = blob if blob is not None else make_zip(version)
        name = name or f"fsgen-app-{version}.zip"
        url = lambda n: f"http://127.0.0.1:{self.port}/dl/{n}"
        h = hashlib.sha256(blob).hexdigest()
        assets = [{"name": name, "browser_download_url": url(name)}]
        self.files[name] = blob
        if digest:
            assets[0]["digest"] = "sha256:" + h
        if sha:
            content = (h if sha == "good" else "0" * 64) + f"  {name}\n"
            assets.append({"name": name + ".sha256", "browser_download_url": url(name + ".sha256")})
            self.files[name + ".sha256"] = content.encode()
        self.release = {"tag_name": tag or f"v{version}", "body": "Notes here", "html_url": "https://example/r",
                        "published_at": "2026-01-01T00:00:00Z", "assets": assets}


class UpdaterBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = str(Path(self.tmp.name) / "home")
        self.gh = FakeGitHub()

    def tearDown(self):
        self.gh.close(); self.tmp.cleanup()

    def stage(self, **publish):
        self.gh.publish(**publish)
        rel = updater.fetch_latest("owner/repo", **self.gh.kw)
        return updater.download_and_stage(rel, self.home, **self.gh.stage_kw)


class VersionAndCheck(UpdaterBase):
    def test_parse_and_compare(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertGreater(updater.parse_version("0.10.0"), updater.parse_version("0.9.9"))
        for bad in ("1.2", "v1.2.3-rc1", "latest", "", None):
            self.assertIsNone(updater.parse_version(bad))

    def test_newer_older_and_same(self):
        self.gh.publish("9.9.9")
        self.assertTrue(updater.check("owner/repo", **self.gh.kw)["available"])
        self.gh.publish("0.0.1")
        self.assertFalse(updater.check("owner/repo", **self.gh.kw)["available"])
        self.gh.publish(__version__)
        self.assertFalse(updater.check("owner/repo", **self.gh.kw)["available"])

    def test_release_without_package_or_with_odd_tag(self):
        self.gh.publish("9.9.9", name="something-else.zip")
        with self.assertRaisesRegex(updater.UpdateError, "no update package"):
            updater.fetch_latest("owner/repo", **self.gh.kw)
        self.gh.publish("9.9.9", tag="latest")
        with self.assertRaisesRegex(updater.UpdateError, "not a version"):
            updater.fetch_latest("owner/repo", **self.gh.kw)

    def test_friendly_errors(self):
        with self.assertRaisesRegex(updater.UpdateError, "owner/name"):
            updater.fetch_latest("not a repo", **self.gh.kw)
        self.gh.status = 404
        with self.assertRaisesRegex(updater.UpdateError, "No release was found"):
            updater.fetch_latest("owner/repo", **self.gh.kw)
        self.gh.status = 403
        with self.assertRaisesRegex(updater.UpdateError, "limiting"):
            updater.fetch_latest("owner/repo", **self.gh.kw)
        self.gh.close()
        with self.assertRaisesRegex(updater.UpdateError, "Could not reach"):
            updater.fetch_latest("owner/repo", **self.gh.kw)
        self.gh = FakeGitHub()  # so tearDown has something to close

    def test_https_and_host_rules(self):
        with self.assertRaisesRegex(updater.UpdateError, "secure"):
            updater.fetch_latest("owner/repo", api_base=f"http://127.0.0.1:{self.gh.port}", hosts={"127.0.0.1"})
        with self.assertRaisesRegex(updater.UpdateError, "may not be downloaded"):
            updater.fetch_latest("owner/repo", **{**self.gh.kw, "hosts": {"api.github.com"}})
        self.gh.publish("9.9.9")
        self.gh.release["assets"][0]["browser_download_url"] = "http://evil.example/fsgen-app-9.9.9.zip"
        rel = updater.fetch_latest("owner/repo", **self.gh.kw)
        with self.assertRaisesRegex(updater.UpdateError, "may not be downloaded"):
            updater.download_and_stage(rel, self.home, **self.gh.stage_kw)


class Staging(UpdaterBase):
    def test_good_update_is_staged_and_marked(self):
        path = self.stage()
        self.assertTrue((path / ".ok").exists() and (path / "fsgen" / "ui" / "index.html").exists())
        self.assertEqual(updater.pending_version(self.home), "9.9.9")
        self.assertEqual([p.name for _, p in updater.list_overlays(self.home)], ["9.9.9"])

    def test_checksum_from_digest_field_when_no_sha_file(self):
        self.stage(sha=None, digest=True)
        self.assertEqual(updater.pending_version(self.home), "9.9.9")

    def test_wrong_checksum_is_refused_and_leaves_nothing(self):
        with self.assertRaisesRegex(updater.UpdateError, "does not match its checksum"):
            self.stage(sha="bad")
        self.assertIsNone(updater.pending_version(self.home))
        root = updater.overlay_root(self.home)
        self.assertEqual([p for p in root.iterdir()] if root.exists() else [], [])

    def test_no_checksum_at_all_is_refused(self):
        with self.assertRaisesRegex(updater.UpdateError, "no checksum"):
            self.stage(sha=None, digest=False)

    def test_malicious_zip_layouts_are_refused(self):
        # refused on Windows and Linux alike (Windows turns backslashes into slashes before we see the name)
        for evil in ({"fsgen/../evil.py": "x"}, {"/abs/evil.py": "x"}, {"other/evil.py": "x"},
                     {"fsgen\\..\\evil.py": "x"}, {"C:/evil.py": "x"}, {"fsgen/C:evil.py": "x"}):
            with self.subTest(evil=list(evil)):
                with self.assertRaisesRegex(updater.UpdateError, "unexpected files"):
                    self.stage(blob=make_zip(extra=evil))
        self.assertFalse((Path(self.tmp.name) / "evil.py").exists())

    def test_member_name_rules(self):
        for bad in ("fsgen/../x.py", "../x.py", "/x.py", "x.py", "other/x.py", "fsgen\\x.py", "C:/x.py", "C:\\x.py",
                    "fsgen/C:x.py", "fsgen//x.py", "fsgen/a/../../x.py", ""):
            self.assertTrue(updater._unsafe_member(bad), bad)
        for good in ("fsgen/__init__.py", "fsgen/ui/index.html", "fsgen/readers/base.py"):
            self.assertFalse(updater._unsafe_member(good), good)

    def test_version_inside_zip_must_match_release(self):
        with self.assertRaisesRegex(updater.UpdateError, "does not match the release"):
            self.stage(version="9.9.9", blob=make_zip("1.0.0"))

    def test_package_must_include_the_screens(self):
        with self.assertRaisesRegex(updater.UpdateError, "missing its screens"):
            self.stage(blob=make_zip(drop=("fsgen/ui/index.html",)))

    def test_not_a_zip(self):
        with self.assertRaisesRegex(updater.UpdateError, "not a valid zip"):
            self.stage(blob=b"this is not a zip")

    def test_only_two_newest_updates_are_kept(self):
        for v in ("9.9.7", "9.9.8", "9.9.9"):
            self.stage(version=v)
        self.assertEqual([p.name for _, p in updater.list_overlays(self.home)], ["9.9.9", "9.9.8"])


def run_py(home, *args, cwd=None):
    env = {**os.environ, "FSGEN_HOME": home}
    return subprocess.run([sys.executable, str(REPO / "run.py"), *args], env=env, cwd=cwd or home,
                          capture_output=True, text=True, timeout=60)


def make_overlay(home, version, broken=False, requires=None):
    d = Path(home) / "app" / version
    shutil.copytree(REPO / "fsgen", d / "fsgen", ignore=shutil.ignore_patterns("__pycache__"))
    init = d / "fsgen" / "__init__.py"
    init.write_text(f'__version__ = "{version}"\n' + (f"REQUIRES_RUNTIME = {requires}\n" if requires else ""))
    if broken:
        (d / "fsgen" / "cli.py").write_text("def main(:\n")
    (d / ".ok").write_text("{}")
    return d


class Launcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_runs_installed_files_when_no_update(self):
        r = run_py(self.home, "version")
        self.assertIn(f"fsgen {__version__}", r.stdout)

    def test_newer_update_is_used_and_older_or_flagged_ones_are_not(self):
        make_overlay(self.home, "9.9.9")
        self.assertIn("fsgen 9.9.9", run_py(self.home, "version").stdout)
        self.assertIn(f"fsgen {__version__}", run_py(self.home, "version", "--no-updates").stdout)
        shutil.rmtree(Path(self.home) / "app")
        make_overlay(self.home, "0.0.1")
        self.assertIn(f"fsgen {__version__}", run_py(self.home, "version").stdout)

    def test_broken_update_falls_back_and_is_never_tried_again(self):
        d = make_overlay(self.home, "9.9.9", broken=True)
        r = run_py(self.home, "version")
        self.assertIn(f"fsgen {__version__}", r.stdout, r.stderr)
        self.assertTrue((d / ".bad").exists())

    def test_update_without_ok_marker_is_ignored(self):
        d = make_overlay(self.home, "9.9.9")
        (d / ".ok").unlink()
        self.assertIn(f"fsgen {__version__}", run_py(self.home, "version").stdout)


class BuildAndEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, root, out, *extra):
        return subprocess.run([sys.executable, str(REPO / "tools" / "build_release.py"), "--root", str(root), "--out", str(out), *extra],
                              capture_output=True, text=True)

    def test_build_is_reproducible_and_has_expected_files(self):
        r1, r2 = self.build(REPO, self.t / "a"), self.build(REPO, self.t / "b")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        n = f"fsgen-app-{__version__}.zip"
        self.assertEqual((self.t / "a" / n).read_bytes(), (self.t / "b" / n).read_bytes())
        names = zipfile.ZipFile(self.t / "a" / n).namelist()
        self.assertTrue(all(x.startswith("fsgen/") for x in names))
        self.assertIn("fsgen/ui/index.html", names)
        self.assertFalse(any("__pycache__" in x or x.endswith(".pyc") for x in names))
        full = zipfile.ZipFile(self.t / "a" / f"fsgen-full-{__version__}.zip").namelist()
        self.assertIn("run.py", full)
        self.assertIn("Start_fsgen.bat", full)
        sha = (self.t / "a" / (n + ".sha256")).read_text().split()[0]
        self.assertEqual(sha, hashlib.sha256((self.t / "a" / n).read_bytes()).hexdigest())

    def test_tag_must_match_version(self):
        self.assertNotEqual(self.build(REPO, self.t / "x", "--tag", "v99.0.0").returncode, 0)
        self.assertEqual(self.build(REPO, self.t / "y", "--tag", f"v{__version__}").returncode, 0)

    def test_release_to_running_new_version(self):
        """Build 9.9.9 from a copy of the code, publish it to a fake GitHub, update, and start it."""
        src = self.t / "src"
        shutil.copytree(REPO, src, ignore=shutil.ignore_patterns("__pycache__", ".git", "dist"))
        (src / "fsgen" / "__init__.py").write_text('__version__ = "9.9.9"\n')
        self.assertEqual(self.build(src, self.t / "dist").returncode, 0)
        gh = FakeGitHub()
        try:
            blob = (self.t / "dist" / "fsgen-app-9.9.9.zip").read_bytes()
            gh.publish("9.9.9", blob=blob)
            home = str(self.t / "home")
            res = updater.check("owner/repo", **gh.kw)
            self.assertTrue(res["available"])
            updater.download_and_stage(res["release"], home, **gh.stage_kw)
            out = run_py(home, "version")
            self.assertIn("fsgen 9.9.9", out.stdout, out.stderr)
        finally:
            gh.close()


class ServerUpdateEndpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gh = FakeGitHub()
        self.httpd, self.url, self.session = make_server(home=str(Path(self.tmp.name) / "home"))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        self.session.update_kw = {**self.gh.kw}
        self.restarted = []
        self.session.restart = lambda: self.restarted.append(True)
        html = self.req("GET", "/", token=None)[1].decode()
        self.token = html.split('const TOKEN = "')[1].split('"')[0]

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close(); self.session.cleanup(); self.gh.close(); self.tmp.cleanup()

    def req(self, method, path, body=None, token="auto"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = {}
        if token == "auto":
            token = self.token
        if token:
            h["X-Token"] = token
        if isinstance(body, dict):
            body = json.dumps(body).encode(); h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, data

    def j(self, *a, **k):
        s, d = self.req(*a, **k)
        return s, json.loads(d)

    def test_needs_token(self):
        self.assertEqual(self.req("GET", "/api/update/status", token=None)[0], 403)

    def test_no_repo_configured(self):
        from unittest import mock
        with mock.patch.object(updater, "UPDATE_REPO", ""):
            s, r = self.j("POST", "/api/update/check", {})
        self.assertFalse(r["ok"])
        self.assertIn("owner/name", r["error"])

    def test_install_before_check_is_refused(self):
        self.assertEqual(self.j("POST", "/api/update/install", {})[0], 400)

    def test_full_flow_check_install_restart(self):
        self.gh.publish("9.9.9")
        s, r = self.j("POST", "/api/update/check", {"repo": "owner/repo"})
        self.assertTrue(r["ok"] and r["available"])
        self.assertEqual(r["release"]["notes"], "Notes here")
        st = self.j("GET", "/api/update/status")[1]
        self.assertEqual(st["repo"], "owner/repo")           # remembered
        self.assertIsNone(st["pending"])
        s, r = self.j("POST", "/api/update/install", {})
        self.assertTrue(r["ok"])
        self.assertEqual(self.j("GET", "/api/update/status")[1]["pending"], "9.9.9")
        self.assertTrue(self.j("POST", "/api/update/restart", {})[1]["ok"])
        self.assertEqual(self.restarted, [True])

    def test_bad_checksum_is_reported_not_installed(self):
        self.gh.publish("9.9.9", sha="bad")
        self.j("POST", "/api/update/check", {"repo": "owner/repo"})
        s, r = self.j("POST", "/api/update/install", {})
        self.assertFalse(r["ok"])
        self.assertIn("checksum", r["error"])
        self.assertIsNone(self.j("GET", "/api/update/status")[1]["pending"])

    def test_auto_check_setting_is_saved(self):
        self.j("POST", "/api/update/settings", {"repo": "owner/repo", "check_on_start": True})
        st = self.j("GET", "/api/update/status")[1]
        self.assertEqual((st["repo"], st["check_on_start"]), ("owner/repo", True))


if __name__ == "__main__":
    unittest.main()
