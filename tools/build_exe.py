#!/usr/bin/env python3
"""Builds the Windows program with PyInstaller (one folder, no console window), proves it runs, and zips it:
  FSGenerator-windows-X.Y.Z.zip (+ .sha256)  ->  unzip anywhere and double-click FSGenerator.exe

The app's own code (fsgen/) is shipped as plain files next to the program, not frozen inside it, so
the in-app updater can replace it. PyInstaller therefore cannot see what fsgen imports; this script scans
the code and tells PyInstaller about every library it needs.

  python tools/build_exe.py --tag v0.4.0     full build + self-test + zip (used by the release workflow)
  python tools/build_exe.py --check          build + self-test only
  python tools/build_exe.py --dry-run        print the PyInstaller command and stop (works without PyInstaller)"""
import argparse
import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
NAME = "FSGenerator"
OPTIONAL = {"webview"}  # imported only if installed (pywebview); never needed in the program


def read_version(root: Path) -> str:
    m = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"', (root / "fsgen" / "__init__.py").read_text(encoding="utf-8"))
    if not m:
        sys.exit("Could not find a version like 1.2.3 in fsgen/__init__.py")
    return m.group(1)


def imported_modules(pkg: Path) -> list:
    """Every module the package imports (absolute imports only), found by reading the code."""
    found = set()
    for f in pkg.rglob("*.py"):
        if "__pycache__" in f.parts:
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module)
    return sorted(m for m in found if m.split(".")[0] not in {"fsgen", "__future__"} | OPTIONAL)


def pyinstaller_args(root: Path, work: Path, dist: Path, data_src: Path) -> list:
    args = ["--noconfirm", "--clean", "--onedir", "--noconsole", "--name", NAME,
            "--distpath", str(dist), "--workpath", str(work / "work"), "--specpath", str(work),
            "--add-data", f"{data_src}{os.pathsep}app/fsgen"]
    args += [f"--hidden-import={m}" for m in imported_modules(root / "fsgen")]
    args += ["--collect-submodules", "openpyxl", str(root / "run.py")]
    return args


def write_zip(zip_path: Path, folder: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                z.write(f, f"{folder.name}/{f.relative_to(folder).as_posix()}")


README = """FS Generator
============
1. Keep this whole folder together (for example C:\\FSGenerator or your Documents folder).
2. Double-click FSGenerator.exe.
3. If Windows shows "Windows protected your PC", click "More info" and then "Run anyway".
   (This appears because the program is not signed with a paid certificate.)

The program checks for updates when it starts and installs them by itself.
Use "Check for updates" in the left menu to check at any time. Updates apply the next time you start it.
Your saved clients and settings are kept in %APPDATA%\\fsgen and are not touched by updates.
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--out", default=None)
    ap.add_argument("--check", action="store_true", help="build and self-test, but do not zip")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    out = Path(a.out) if a.out else root / "dist"
    v = read_version(root)
    if a.tag and a.tag.lstrip("v") != v:
        print(f"Tag {a.tag} does not match the version in fsgen/__init__.py ({v}). Fix one of them and tag again.")
        return 1
    work = root / "build" / "pyinstaller"
    data_src = work / "bundle_src" / "fsgen"
    cmd = [sys.executable, "-m", "PyInstaller", *pyinstaller_args(root, work, work / "dist", data_src)]
    if a.dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return 0
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(root / "fsgen", data_src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print("Building with PyInstaller ...")
    subprocess.run(cmd, check=True, cwd=root)
    folder = work / "dist" / NAME
    exe = folder / f"{NAME}.exe"
    if not exe.exists():  # building on Linux/macOS (for a dry check only)
        exe = folder / NAME
    print("Self-test of the built program ...")
    result = work / "selftest.txt"
    proc = subprocess.run([str(exe), "--self-test", str(result)], timeout=180)
    text = result.read_text(encoding="utf-8") if result.exists() else "(no result file written)"
    print(text)
    if proc.returncode != 0 or not text.strip().endswith("OK"):
        print("The built program failed its self-test, so no release file was made.")
        return 1
    if a.check:
        return 0
    (folder / "README.txt").write_text(README, encoding="utf-8")
    out.mkdir(parents=True, exist_ok=True)
    zip_path = out / f"{NAME}-windows-{v}.zip"
    write_zip(zip_path, folder)
    (out / f"{zip_path.name}.sha256").write_text(f"{hashlib.sha256(zip_path.read_bytes()).hexdigest()}  {zip_path.name}\n")
    print(f"Built {zip_path.name} ({zip_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
