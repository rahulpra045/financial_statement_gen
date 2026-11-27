#!/usr/bin/env python3
"""Builds the release files in dist/:
  fsgen-app-X.Y.Z.zip (+ .sha256)  the update package: just the fsgen/ folder (what the in-app updater installs)
  fsgen-full-X.Y.Z.zip             first-time install: run.py, Start_fsgen.bat, README and fsgen/
Zips are reproducible (fixed timestamps, sorted files)."""
import argparse
import hashlib
import re
import sys
import zipfile
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def read_version(root: Path) -> str:
    m = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"', (root / "fsgen" / "__init__.py").read_text(encoding="utf-8"))
    if not m:
        sys.exit("Could not find a version like 1.2.3 in fsgen/__init__.py")
    return m.group(1)


def package_files(root: Path):
    for f in sorted((root / "fsgen").rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
            yield f"fsgen/{f.relative_to(root / 'fsgen').as_posix()}", f


def write_zip(path: Path, entries) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, f in sorted(entries):
            info = zipfile.ZipInfo(arc, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, f.read_bytes())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", help="the git tag being released, e.g. v0.3.0; must match fsgen/__init__.py")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    out = Path(a.out) if a.out else root / "dist"
    v = read_version(root)
    if a.tag and a.tag.lstrip("v") != v:
        print(f"Tag {a.tag} does not match the version in fsgen/__init__.py ({v}). Fix one of them and tag again.")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    app = list(package_files(root))
    app_zip = out / f"fsgen-app-{v}.zip"
    write_zip(app_zip, app)
    digest = hashlib.sha256(app_zip.read_bytes()).hexdigest()
    (out / f"{app_zip.name}.sha256").write_text(f"{digest}  {app_zip.name}\n")
    extras = [(n, root / n) for n in ("run.py", "Start_fsgen.bat", "README.md", "pyproject.toml") if (root / n).exists()]
    write_zip(out / f"fsgen-full-{v}.zip", app + extras)
    print(f"Built version {v} in {out}:")
    for f in sorted(out.iterdir()):
        print(f"  {f.name}  ({f.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
