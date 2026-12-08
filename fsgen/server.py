"""Local web server behind the screens. It listens on this computer only (127.0.0.1), every
request needs a per-run token, and uploaded files live in a temp folder that is deleted on exit."""
from __future__ import annotations

import csv
import io
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .detect import detect
from .grid import UnsupportedFile
from .mapping import load_rules, resolve
from .model import ZERO
from .profile import ClientProfile, fy_label, prefill, validate_profile
from .readers import READERS
from .settings import (list_clients, load_client, load_mapping_memory, load_settings, save_client,
                       save_mapping_memory, save_settings)
from .statements import build_statements, jsonable
from .readers.common import norm
from .validate import validate

MAX_UPLOAD = 60 * 1024 * 1024
SNOOZE_SECONDS = 4 * 3600  # "Remind me later" stays quiet for this long (a newer version asks again at once)
UI_DIR = Path(__file__).parent / "ui"


class Session:
    """State for the one person using the app."""

    def __init__(self, home=None):
        self.home = home
        self.tmpdir = Path(tempfile.mkdtemp(prefix="fsgen_"))
        self.path = None
        self.filename = ""
        self.tb = None
        self.issues = []
        self.detection = None
        self.error = None
        self.profile = None
        self.mapping_overrides = {}  # this client's choices: {"Group / Ledger": {"debit": id, "credit": id}}
        self.last_ping = None
        self.lock = threading.Lock()
        self.release = None  # last release found by "check for updates"
        self.update_kw = {}  # lets tests point the updater at a fake server
        self.restart = _restart_process

    def cleanup(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # ---- importing -------------------------------------------------------------------------
    def import_file(self, data: bytes, filename: str) -> dict:
        ext = Path(filename).suffix.lower()
        if ext not in (".xlsx", ".xlsm", ".csv", ".xls"):
            return {"ok": False, "error": f"Unsupported file type '{ext or 'none'}'. Use .xlsx, .xlsm or .csv."}
        for old in self.tmpdir.glob("upload*"):
            old.unlink(missing_ok=True)
        self.path = self.tmpdir / f"upload{ext}"
        self.path.write_bytes(data)
        self.filename = Path(filename).name
        self.profile = None
        self.mapping_overrides = {}
        return self.read(None, None)

    def read(self, sheet, reader) -> dict:
        self.tb, self.issues, self.error = None, [], None
        try:
            det = detect(self.path)
        except UnsupportedFile as e:
            self.detection = None
            self.error = str(e)
            return {"ok": False, "error": str(e)}
        except Exception as e:  # damaged or password-protected file
            self.detection = None
            self.error = f"The file could not be opened: {e}"
            return {"ok": False, "error": self.error}
        self.detection = det
        chosen = None
        if sheet or reader:
            for c in det.candidates:
                if (not sheet or c.grid.name == sheet) and (not reader or c.reader.name == reader):
                    chosen = c
                    break
            if chosen is None or chosen.score.value <= 0:
                self.error = "That sheet does not look like the chosen format."
                return {"ok": False, "error": self.error, **self.detection_info()}
        else:
            chosen = det.best
        if chosen is None:
            self.error = "No trial balance layout was recognised in this file. Pick the sheet and format below if you know them."
            return {"ok": False, "error": self.error, **self.detection_info()}
        tb = chosen.reader.read(chosen.grid)
        tb.meta.source_file = self.filename
        self.tb = tb
        self.chosen = chosen
        self.issues = validate(tb)
        return self.payload()

    # ---- payloads --------------------------------------------------------------------------
    def detection_info(self) -> dict:
        det = self.detection
        cands = [{"sheet": c.grid.name, "reader": c.reader.name, "reader_label": c.reader.label,
                  "score": round(c.score.value, 2)} for c in det.candidates if c.score.value > 0][:10]
        info = {
            "file": self.filename,
            "sheets": det.sheet_names,
            "readers": [{"name": r.name, "label": r.label} for r in READERS],
            "candidates": cands,
            "ambiguous": det.ambiguous,
        }
        if self.tb is not None:
            c = self.chosen
            info["chosen"] = {"sheet": c.grid.name, "reader": c.reader.name, "reader_label": c.reader.label,
                              "score": round(c.score.value, 2), "reasons": c.score.reasons}
        return info

    def payload(self) -> dict:
        tb = self.tb
        leaves = tb.leaves()
        counts = {"error": 0, "warning": 0, "info": 0}
        for i in self.issues:
            counts[i.severity] = counts.get(i.severity, 0) + 1
        m = tb.meta
        f = float
        return {
            "ok": True,
            **self.detection_info(),
            "meta": {
                "company": m.company, "address": m.address,
                "period_start": str(m.period_start) if m.period_start else None,
                "period_end": str(m.period_end) if m.period_end else None,
                "has_opening": m.has_opening, "has_movement": m.has_movement,
                "party_detail": tb.party_detail(),
                "rows": len(tb.rows), "groups": sum(r.is_group for r in tb.rows), "ledgers": len(tb.ledgers()),
            },
            "counts": counts,
            "issues": [{"severity": i.severity, "code": i.code, "message": i.message, "row": i.source_row}
                       for i in self.issues],
            "ledger_totals": {"dr": f(sum((r.close_dr for r in leaves), ZERO)),
                              "cr": f(sum((r.close_cr for r in leaves), ZERO))},
            "groups": [{"name": g.name, "dr": f(g.close_dr), "cr": f(g.close_cr), "odr": f(g.open_dr),
                        "ocr": f(g.open_cr), "children": len(g.children)} for g in tb.top_groups()],
            "tree": [{"id": r.index, "parent": r.parent, "level": r.level, "name": r.name,
                      "group": r.is_group, "dr": f(r.close_dr), "cr": f(r.close_cr), "odr": f(r.open_dr),
                      "ocr": f(r.open_cr), "kids": len(r.children), "row": r.source_row} for r in tb.rows],
        }

    def issues_csv(self) -> bytes:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Severity", "Code", "Message", "Source row"])
        for i in self.issues:
            w.writerow([i.severity, i.code, i.message, i.source_row or ""])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM so Excel shows rupee/unicode text correctly

    # ---- mapping and statements ------------------------------------------------------------
    def entries(self) -> list:
        return resolve(self.tb, self.mapping_overrides, load_mapping_memory(self.home))

    def mapping_payload(self) -> dict:
        rules = load_rules()
        titles = {n["no"]: n["title"] for n in rules["notes"]}
        titles.update({n["no"]: n["title"] for n in rules["pl_notes"]})
        targets = [{"id": k, "note": v["note"], "label": v["label"], "side": v["side"]} for k, v in rules["targets"].items()]
        sections, seen = [], {}
        for t in targets:
            title = f"Note {t['note']} \u2013 {titles.get(t['note'], '')}" if t["note"] else "Other"
            if title not in seen:
                seen[title] = {"title": title, "ids": []}
                sections.append(seen[title])
            seen[title]["ids"].append(t["id"])
        leaves = [{"key": e.key, "name": e.row.name, "group": " / ".join(e.row.path[:-1]), "open": float(e.row.net_open),
                   "close": float(e.row.net_close), "debit": e.debit, "credit": e.credit, "source": e.source,
                   "has_balance": e.has_balance} for e in self.entries()]
        with_bal = [x for x in leaves if x["has_balance"]]
        return {"ok": True, "targets": targets, "sections": sections, "leaves": leaves, "has_opening": self.tb.meta.has_opening,
                "summary": {"with_balance": len(with_bal), "unmapped": sum(1 for x in with_bal if x["source"] == "none"),
                            "changed": sum(1 for x in with_bal if x["source"] == "client")}}

    def statements_payload(self) -> dict:
        st = jsonable(build_statements(self.tb, self.entries()))
        end = self.tb.meta.period_end
        prof = self.profile or {}
        try:
            end = date.fromisoformat(prof.get("fy_end", "")) or end
        except ValueError:
            pass
        label = lambda d: d.strftime("%d-%b-%Y") if d else ""
        prev = None
        if end:
            import calendar
            prev = date(end.year - 1, end.month, min(end.day, calendar.monthrange(end.year - 1, end.month)[1]))
        return {"ok": True, **st, "cy_label": label(end), "py_label": label(prev)}

    # ---- client profile --------------------------------------------------------------------
    def current_profile(self) -> dict:
        if self.profile is None:
            self.profile = prefill(self.tb, load_settings(self.home)).to_dict()
        return self.profile

    def profile_report(self, d: dict) -> dict:
        p = ClientProfile.from_dict(d)
        return {"issues": validate_profile(p), "fy_label": fy_label(p.fy_start, p.fy_end)}


def _restart_process():
    """Start a fresh copy of the app (the caller then stops this one)."""
    import os
    import subprocess
    import sys

    if getattr(sys, "frozen", False):  # the Windows program
        cmd = [sys.executable, "gui"]
    else:
        run = os.environ.get("FSGEN_RUN")
        cmd = [sys.executable, run, "gui"] if run else [sys.executable, "-m", "fsgen", "gui"]
    kw = {"creationflags": 0x00000008 | 0x00000200} if sys.platform.startswith("win") else {"start_new_session": True}
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, **kw)


def make_server(home=None, port=0):
    """Create (not start) the server. Returns (httpd, url, session)."""
    session = Session(home)
    token = secrets.token_urlsafe(24)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(session, token))
    httpd.session, httpd.token = session, token
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    return httpd, url, session


def _make_handler(session: Session, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "fsgen"

        def log_message(self, *a):  # keep the console quiet
            pass

        # ---- helpers ----
        def _send(self, status, body: bytes, ctype="application/json; charset=utf-8", extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status=200):
            self._send(status, json.dumps(obj, default=str).encode("utf-8"))

        def _host_ok(self):
            host = (self.headers.get("Host") or "").lower()
            port = self.server.server_address[1]
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _authorised(self, query):
            return secrets.compare_digest(self.headers.get("X-Token", query.get("t", [""])[0]), token)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                raise ValueError("File is too large (limit 60 MB).")
            return self.rfile.read(n) if n else b""

        def _read_json(self) -> dict:
            raw = self._body()
            return json.loads(raw.decode("utf-8")) if raw else {}

        # ---- routing ----
        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def _route(self, method):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            path = url.path
            if not self._host_ok():
                return self._json({"error": "Bad host"}, 403)
            try:
                if method == "GET" and path == "/":
                    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
                    html = html.replace("__TOKEN__", token).replace("__VERSION__", __version__)
                    return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                if not path.startswith("/api/"):
                    return self._json({"error": "Not found"}, 404)
                if not self._authorised(query):
                    return self._json({"error": "Unauthorised"}, 403)
                if path.startswith("/api/update/"):
                    return self._api_update(method, path)  # network calls must not block the rest of the app
                with session.lock:
                    return self._api(method, path, query)
            except ValueError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except FileNotFoundError:
                return self._json({"ok": False, "error": "File not found"}, 404)
            except Exception as e:  # never crash the window; report the problem
                return self._json({"ok": False, "error": f"Unexpected error: {e}"}, 500)

        def _api_update(self, method, path):
            from . import updater

            home = session.home
            cfg = load_settings(home)["updates"]
            repo = cfg["repo"] or updater.UPDATE_REPO
            stage_kw = {k: v for k, v in session.update_kw.items() if k in ("hosts", "allow_http")}
            if method == "GET" and path == "/api/update/status":
                return self._json({"current": __version__, "repo": repo, "check_on_start": cfg["check_on_start"] == "1",
                                   "auto_install": cfg["auto_install"] == "1", "pending": updater.pending_version(home)})
            if method == "POST" and path == "/api/update/settings":
                d = self._read_json()
                save_settings({"updates": {"repo": str(d.get("repo", cfg["repo"])),
                                           "check_on_start": "1" if d.get("check_on_start") else "0",
                                           "auto_install": "1" if d.get("auto_install", cfg["auto_install"] == "1") else "0"}}, home)
                return self._json({"ok": True})
            if method == "POST" and path == "/api/update/check":
                d = self._read_json()
                if isinstance(d.get("repo"), str):
                    save_settings({"updates": {"repo": d["repo"]}}, home)
                    repo = d["repo"].strip() or updater.UPDATE_REPO
                try:
                    res = updater.check(repo, **session.update_kw)
                except updater.UpdateError as e:
                    return self._json({"ok": False, "error": str(e)})
                session.release = res["release"]
                return self._json({"ok": True, "current": res["current"], "latest": res["latest"],
                                   "available": res["available"], "release": res["release"].to_dict(),
                                   "pending": updater.pending_version(home)})
            if method == "POST" and path == "/api/update/auto":
                # Start-up routine: check quietly and, if allowed, download and install without asking.
                if cfg["check_on_start"] != "1" or not repo:
                    return self._json({"ok": True, "skipped": True})
                try:
                    res = updater.check(repo, **session.update_kw)
                except updater.UpdateError as e:
                    return self._json({"ok": False, "error": str(e)})  # offline etc.: the page ignores this quietly
                rel = res["release"]
                session.release = rel
                try:
                    snoozed = cfg["snooze_version"] == res["latest"] and float(cfg["snooze_until"] or 0) > time.time()
                except ValueError:
                    snoozed = False
                out = {"ok": True, "current": res["current"], "latest": res["latest"], "available": res["available"],
                       "release": rel.to_dict(), "installed": False, "pending": updater.pending_version(home),
                       "snoozed": snoozed}
                if res["available"] and cfg["auto_install"] == "1":
                    have = updater.parse_version(out["pending"]) if out["pending"] else None
                    if have and have >= updater.parse_version(rel.version):
                        out["installed"] = True  # already downloaded earlier; waiting for a restart
                    else:
                        try:
                            updater.download_and_stage(rel, home, **stage_kw)
                            out["installed"], out["pending"] = True, updater.pending_version(home)
                        except updater.UpdateError as e:
                            out["install_error"] = str(e)
                return self._json(out)
            if method == "POST" and path == "/api/update/snooze":
                ver = str(self._read_json().get("version", ""))
                if updater.parse_version(ver) is None:
                    raise ValueError("Unknown version.")
                until = int(time.time() + SNOOZE_SECONDS)
                save_settings({"updates": {"snooze_until": str(until), "snooze_version": ver}}, home)
                return self._json({"ok": True, "until": until})
            if method == "POST" and path == "/api/update/install":
                if session.release is None:
                    raise ValueError("Check for updates first.")
                try:
                    updater.download_and_stage(session.release, home, **stage_kw)
                except updater.UpdateError as e:
                    return self._json({"ok": False, "error": str(e)})
                return self._json({"ok": True, "version": session.release.version})
            if method == "POST" and path == "/api/update/restart":
                session.restart()
                threading.Timer(0.5, self.server.shutdown).start()
                return self._json({"ok": True})
            return self._json({"error": "Not found"}, 404)

        def _api(self, method, path, query):
            home = session.home
            if method == "GET" and path == "/api/state":
                return self._json({
                    "version": __version__, "settings": load_settings(home), "clients": list_clients(home),
                    "import": (session.payload() if session.tb is not None else
                               ({"ok": False, "error": session.error, **session.detection_info()}
                                if session.detection is not None and session.error else None)),
                })
            if method == "POST" and path == "/api/ping":
                session.last_ping = time.time()
                return self._json({"ok": True})
            if method == "POST" and path == "/api/import":
                name = unquote(self.headers.get("X-Filename", "upload.xlsx"))
                return self._json(session.import_file(self._body(), name))
            if method == "POST" and path == "/api/reread":
                if session.path is None:
                    raise ValueError("Choose a file first.")
                d = self._read_json()
                return self._json(session.read(d.get("sheet") or None, d.get("reader") or None))
            if method == "GET" and path == "/api/mapping":
                if session.tb is None:
                    raise ValueError("Import a trial balance first.")
                return self._json(session.mapping_payload())
            if method == "POST" and path == "/api/mapping/set":
                if session.tb is None:
                    raise ValueError("Import a trial balance first.")
                d = self._read_json()
                targets = load_rules()["targets"]
                target = d.get("target") or None
                if target is not None and target not in targets:
                    raise ValueError("Unknown line.")
                names = {e.key: e.row.name for e in session.entries()}
                keys = [k for k in d.get("keys", []) if k in names]
                memory = load_mapping_memory(home)
                forgot = False
                for k in keys:
                    if target is None:  # back to the default rules: forget this client's choice and the remembered one
                        session.mapping_overrides.pop(k, None)
                        forgot = memory.pop(norm(names[k]), None) is not None or forgot
                    else:
                        session.mapping_overrides[k] = {"debit": target, "credit": target}
                        if d.get("remember", True):
                            memory[norm(names[k])] = {"debit": target, "credit": target}
                if forgot or (target is not None and d.get("remember", True)):
                    save_mapping_memory(memory, home)
                return self._json({"ok": True, "changed": len(keys)})
            if method == "GET" and path == "/api/statements":
                if session.tb is None:
                    raise ValueError("Import a trial balance first.")
                return self._json(session.statements_payload())
            if method == "GET" and path == "/api/profile":
                prof = session.current_profile()
                return self._json({"profile": prof, "defaults": load_settings(home)["signatory"],
                                   **session.profile_report(prof)})
            if method == "POST" and path == "/api/profile/validate":
                d = self._read_json().get("profile", {})
                session.profile = ClientProfile.from_dict(d).to_dict()
                session.profile["mapping_overrides"] = session.mapping_overrides
                return self._json(session.profile_report(session.profile))
            if method == "POST" and path == "/api/profile/save":
                d = self._read_json().get("profile", {})
                prof = ClientProfile.from_dict(d).to_dict()
                prof["mapping_overrides"] = session.mapping_overrides
                session.profile = prof
                name = save_client(prof, home)
                if prof["sign_place"].strip():
                    save_settings({"last": {"sign_place": prof["sign_place"]}}, home)
                return self._json({"saved": name, "clients": list_clients(home), **session.profile_report(prof)})
            if method == "POST" and path == "/api/settings":
                d = self._read_json()
                return self._json({"settings": save_settings(d, home)})
            if method == "GET" and path == "/api/clients":
                return self._json({"clients": list_clients(home)})
            if method == "POST" and path == "/api/clients/load":
                prof = ClientProfile.from_dict(load_client(self._read_json().get("file", ""), home)).to_dict()
                session.profile = prof
                session.mapping_overrides = prof.get("mapping_overrides", {})
                return self._json({"profile": prof, "defaults": load_settings(home)["signatory"],
                                   **session.profile_report(prof)})
            if method == "GET" and path == "/api/export/issues.csv":
                if session.tb is None:
                    raise ValueError("Nothing imported yet.")
                stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(session.filename).stem)
                return self._send(200, session.issues_csv(), "text/csv; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="{stem}_checks.csv"'})
            if method == "GET" and path == "/api/export/tb.json":
                if session.tb is None:
                    raise ValueError("Nothing imported yet.")
                stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(session.filename).stem)
                return self._send(200, json.dumps(session.tb.to_dict(), indent=2).encode("utf-8"),
                                  "application/json; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="{stem}_standard.json"'})
            if method == "POST" and path == "/api/quit":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return self._json({"ok": True})
            return self._json({"error": "Not found"}, 404)

    return Handler
