"""Starts FS Generator. If a newer verified update has been installed, that copy is used instead of the
files next to this script. Options: --no-updates ignores installed updates."""
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _home():
    if os.environ.get("FSGEN_HOME"):
        return Path(os.environ["FSGEN_HOME"])
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA") or Path.home()) / "fsgen"
    return Path.home() / ".fsgen"


def _ver(path):
    try:
        m = re.search(r'__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"', Path(path).read_text(encoding="utf-8"))
    except OSError:
        return None
    return tuple(int(x) for x in m.groups()) if m else None


def _newest_update():
    bundled = _ver(HERE / "fsgen" / "__init__.py") or (0, 0, 0)
    root, best = _home() / "app", None
    if root.is_dir():
        for d in root.iterdir():
            v = _ver(d / "fsgen" / "__init__.py")
            if v and v > bundled and (d / ".ok").exists() and not (d / ".bad").exists():
                if best is None or v > best[0]:
                    best = (v, d)
    return best[1] if best else None


def main():
    use_updates = "--no-updates" not in sys.argv
    if not use_updates:
        sys.argv.remove("--no-updates")
    overlay = _newest_update() if use_updates else None
    os.environ["FSGEN_RUN"] = str(Path(__file__).resolve())
    if overlay:
        sys.path.insert(0, str(overlay))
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
    sys.exit(run())


if __name__ == "__main__":
    main()
