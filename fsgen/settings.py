"""App settings (default signatory) and saved client profiles, stored on the user's own machine."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

DEFAULT_SETTINGS = {
    "signatory": {"ca_name": "", "frn": "", "m_no": ""},
    "last": {"sign_place": ""},
    "updates": {"repo": "", "check_on_start": "1", "auto_install": "0", "snooze_until": "", "snooze_version": ""},
}
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+\.json$")


def app_dir(home=None) -> Path:
    """Where settings and client files live. Override with the FSGEN_HOME environment variable."""
    if home:
        base = Path(home)
    elif os.environ.get("FSGEN_HOME"):
        base = Path(os.environ["FSGEN_HOME"])
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home()) / "fsgen"
    else:
        base = Path.home() / ".fsgen"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _atomic_write(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_settings(home=None) -> dict:
    path = app_dir(home) / "settings.json"
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for section in out:
                if isinstance(data.get(section), dict):
                    for k in out[section]:
                        if isinstance(data[section].get(k), str):
                            out[section][k] = data[section][k]
        except (OSError, ValueError):
            pass  # a damaged settings file falls back to blanks
    return out


def save_settings(data: dict, home=None) -> dict:
    cur = load_settings(home)
    for section in cur:
        if isinstance(data.get(section), dict):
            for k in cur[section]:
                if isinstance(data[section].get(k), str):
                    cur[section][k] = data[section][k].strip()
    _atomic_write(app_dir(home) / "settings.json", cur)
    return cur


def slugify(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")
    return s[:60] or "client"


def client_filename(company: str, fy_start: str) -> str:
    year = (fy_start or "")[:4]
    return f"{slugify(company)}_{year or 'fy'}.json"


def clients_dir(home=None) -> Path:
    d = app_dir(home) / "clients"
    d.mkdir(exist_ok=True)
    return d


def save_client(profile: dict, home=None) -> str:
    name = client_filename(profile.get("company", ""), profile.get("fy_start", ""))
    _atomic_write(clients_dir(home) / name, profile)
    return name


def load_client(filename: str, home=None) -> dict:
    if not _SAFE_NAME.match(filename or ""):
        raise ValueError("Invalid client file name")
    return json.loads((clients_dir(home) / filename).read_text(encoding="utf-8"))


def list_clients(home=None) -> list:
    out = []
    for p in sorted(clients_dir(home).glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({
            "file": p.name,
            "company": d.get("company", ""),
            "fy_start": d.get("fy_start", ""),
            "fy_end": d.get("fy_end", ""),
            "modified": datetime.fromtimestamp(p.stat().st_mtime).strftime("%d-%m-%Y %H:%M"),
        })
    return out


def load_mapping_memory(home=None) -> dict:
    """Ledger name -> line choices you made for earlier clients."""
    path = app_dir(home) / "mapping_memory.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(data, dict) else {}


def save_mapping_memory(memory: dict, home=None) -> None:
    _atomic_write(app_dir(home) / "mapping_memory.json", memory)
