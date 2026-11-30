#!/usr/bin/env python3
"""Applies a new package zip (for example fsgen_v0.4.2.zip) to this repository in one command.

  python tools/apply_zip.py "C:\\Users\\you\\Downloads\\fsgen_v0.4.2.zip"
      pull from GitHub, copy the files in, run the tests, show what changed (nothing is committed)

  python tools/apply_zip.py "<zip>" --publish "What changed"
      ... and then commit and push to GitHub

  python tools/apply_zip.py "<zip>" --publish "What changed" --tag
      ... and also create and push the version tag (v + the version in the code), which starts the release build

Your .git folder is never touched. Nothing is changed if the zip is wrong, the tag already exists, or the tests fail."""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "__pycache__", "dist", "build", ".venv"}


def git(*args, check=True):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed:\n{(r.stdout + r.stderr).strip()}")
    return r


def read_version(pkg: Path) -> str:
    m = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"', (pkg / "fsgen" / "__init__.py").read_text(encoding="utf-8"))
    if not m:
        raise SystemExit("Could not find a version like 1.2.3 in the package's fsgen/__init__.py")
    return m.group(1)


def extract(zip_path: Path, dest: Path) -> Path:
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            p = PurePosixPath(name)
            if p.is_absolute() or ".." in p.parts or "\\" in name:
                raise SystemExit(f"The zip contains an unsafe path ({name}); nothing was changed.")
        z.extractall(dest)
    for cand in [dest, *[d for d in dest.iterdir() if d.is_dir()]]:
        if (cand / "fsgen" / "__init__.py").exists():
            return cand
    raise SystemExit("This does not look like an FS Generator package (no fsgen/__init__.py inside); nothing was changed.")


def copy_files(src: Path, dst: Path) -> tuple:
    new, changed = [], []
    for f in sorted(src.rglob("*")):
        rel = f.relative_to(src)
        if not f.is_file() or SKIP_DIRS & set(rel.parts) or f.suffix == ".pyc":
            continue
        target = dst / rel
        if target.exists():
            if target.read_bytes() == f.read_bytes():
                continue
            changed.append(rel.as_posix())
        else:
            new.append(rel.as_posix())
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
    return new, changed


def tag_exists(tag: str) -> bool:
    if git("tag", "-l", tag).stdout.strip():
        return True
    remote = git("ls-remote", "--tags", "origin", tag, check=False)
    return remote.returncode == 0 and bool(remote.stdout.strip())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Apply a package zip to this repository.")
    ap.add_argument("zip")
    ap.add_argument("--publish", metavar="MESSAGE", help="commit with this message and push")
    ap.add_argument("--tag", action="store_true", help="also create and push the version tag (needs --publish)")
    ap.add_argument("--no-pull", action="store_true")
    ap.add_argument("--skip-tests", action="store_true")
    a = ap.parse_args(argv)
    zip_path = Path(a.zip).expanduser()
    if not zip_path.is_file():
        print(f"Cannot find {zip_path}")
        return 1
    if a.tag and not a.publish:
        print("--tag needs --publish (the tag must point at a pushed commit).")
        return 1
    if git("rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
        print(f"{ROOT} is not a git repository. Run this from your cloned repository folder.")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        pkg = extract(zip_path, Path(tmp))
        version = read_version(pkg)
        tag = f"v{version}"
        print(f"Package version: {version}")
        if a.tag and tag_exists(tag):
            print(f"The tag {tag} already exists, so nothing was changed. Raise the version number in the package, "
                  f"or delete the tag if no release was published under it.")
            return 1
        if not a.no_pull:
            print("Getting the latest from GitHub ...")
            r = git("pull", "--ff-only", check=False)
            if r.returncode != 0:
                print("git pull did not work, so nothing was changed:\n" + (r.stdout + r.stderr).strip())
                return 1
        new, changed = copy_files(pkg, ROOT)
    print(f"Copied: {len(new)} new, {len(changed)} changed files.")
    for n in new:
        print(f"   new      {n}")
    for c in changed:
        print(f"   changed  {c}")
    if not new and not changed:
        print("The repository already has everything in this zip.")

    if not a.skip_tests:
        print("Running the tests (about a minute) ...")
        t = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ROOT)
        if t.returncode != 0:
            print("\nThe tests failed, so nothing was committed or pushed. Fix them (or send the output to get help).")
            return 1
    if not a.publish:
        print("\nDone. Nothing was committed. To publish, run again with:  --publish \"What changed\"  [--tag]")
        return 0

    git("add", ".")
    if git("status", "--porcelain").stdout.strip():
        git("commit", "-m", a.publish)
        print("Committed.")
    else:
        print("Nothing new to commit.")
    git("push")
    print("Pushed to GitHub.")
    if a.tag:
        git("tag", tag)
        git("push", "origin", tag)
        print(f"Tag {tag} pushed. The release build has started: check the Actions page, then the Releases page.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
