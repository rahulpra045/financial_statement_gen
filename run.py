"""Starts FS Generator. Works from source (python run.py) and inside the Windows program (FSGenerator.exe).

If a newer verified update has been installed, that copy is used instead of the bundled code.
Options: --no-updates ignores installed updates;  --self-test FILE checks the program can run and writes the result."""
import os
import re
import sys
import traceback
from pathlib import Path

RUNTIME_LEVEL = 1  # what this launcher can run; an update needing more must be installed as a full package
FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE = (Path(sys._MEIPASS) / "app") if FROZEN else Path(__file__).resolve().parent  # holds the fsgen/ folder


def _home():
    if os.environ.get("FSGEN_HOME"):
        return Path(os.environ["FSGEN_HOME"])
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA") or Path.home()) / "fsgen"
    return Path.home() / ".fsgen"


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""


def _ver(path):
    m = re.search(r'__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"', _read(path))
    return tuple(int(x) for x in m.groups()) if m else None


def _requires(path):
    m = re.search(r"REQUIRES_RUNTIME\s*=\s*(\d+)", _read(path))
    return int(m.group(1)) if m else 1


def _newest_update():
    bundled = _ver(BUNDLE / "fsgen" / "__init__.py") or (0, 0, 0)
    root, best = _home() / "app", None
    if root.is_dir():
        for d in root.iterdir():
            init = d / "fsgen" / "__init__.py"
            v = _ver(init)
            if (v and v > bundled and (d / ".ok").exists() and not (d / ".bad").exists()
                    and _requires(init) <= RUNTIME_LEVEL):
                if best is None or v > best[0]:
                    best = (v, d)
    return best[1] if best else None


def _fatal(text):
    """Windows users get a message box instead of a silent failure; details go to a log file."""
    log = _home() / "logs" / "error.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(text, encoding="utf-8")
    except OSError:
        pass
    if sys.platform.startswith("win") and not os.environ.get("FSGEN_NO_DIALOG"):  # tests and CI must never wait for a click
        try:
            import ctypes

            last = text.strip().splitlines()[-1] if text.strip() else ""
            ctypes.windll.user32.MessageBoxW(0, f"FS Generator could not start.\n\n{last}\n\nDetails were saved to:\n{log}",
                                             "FS Generator", 0x10)
        except Exception:
            pass
    else:
        sys.stderr.write(text)


def _self_test(out_path):
    """Used by the build to prove the packaged program works: server, page, and a trial balance import."""
    lines, ok = [], True
    try:
        import http.client
        import tempfile
        import threading

        import fsgen
        import openpyxl
        from fsgen.server import make_server

        lines.append(f"version {fsgen.__version__} from {Path(fsgen.__file__).resolve().parent}")
        work = Path(tempfile.mkdtemp(prefix="fsgen_selftest_"))
        httpd, url, session = make_server(home=str(work / "home"))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        c.request("GET", "/")
        r = c.getresponse()
        body = r.read().decode("utf-8", "replace")
        assert r.status == 200 and "FS Generator" in body, f"page not served ({r.status})"
        lines.append("page served")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Trial"
        for row in (["Particulars", "Debit", "Credit"], ["Capital Account", None, 100], ["Cash", 100, None],
                    ["Grand Total", 100, 100]):
            ws.append(row)
        f = work / "t.xlsx"
        wb.save(f)
        res = session.import_file(f.read_bytes(), "t.xlsx")
        assert res.get("ok") and res["meta"]["rows"] == 2 and res["ledger_totals"]["dr"] == 100, f"import failed: {res}"
        lines.append("trial balance imported")
        stm = session.statements_payload()
        assert stm.get("ok") and len(stm["notes"]) == 13 and session.mapping_payload()["leaves"], "statements could not be built"
        lines.append("notes and balance sheet built")
        httpd.shutdown()
        session.cleanup()
    except Exception:
        ok = False
        lines.append(traceback.format_exc())
    lines.append("OK" if ok else "FAILED")
    Path(out_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


def main():
    use_updates = "--no-updates" not in sys.argv
    if not use_updates:
        sys.argv.remove("--no-updates")
    os.environ["FSGEN_RUNTIME"] = str(RUNTIME_LEVEL)
    if not FROZEN:
        os.environ["FSGEN_RUN"] = str(Path(__file__).resolve())
    else:
        sys.path.insert(0, str(BUNDLE))
    overlay = _newest_update() if use_updates else None
    if overlay:
        sys.path.insert(0, str(overlay))
    try:
        try:
            from fsgen.cli import main as run
        except Exception:
            if not overlay:
                raise
            (overlay / ".bad").write_text("failed to start")  # never try this copy again
            sys.path.remove(str(overlay))
            for name in [m for m in sys.modules if m == "fsgen" or m.startswith("fsgen.")]:
                del sys.modules[name]
            from fsgen.cli import main as run
        if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
            code = _self_test(sys.argv[2])
        else:
            code = run()
    except SystemExit:
        raise
    except Exception:
        if not FROZEN:
            raise
        _fatal(traceback.format_exc())
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
