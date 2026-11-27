# Releasing a new version

One-time setup
1. Create a GitHub repository (a public one works with no extra setup; keep client data out of it).
2. Put it in `fsgen/updater.py` as `UPDATE_REPO = "yourname/fsgen"` (or type it into the app's
   Updates window on each PC), commit, and push to `main`.
3. Share `fsgen-full-X.Y.Z.zip` from the first release with your team. After that they update from inside the app.

Each release
1. Change `__version__` in `fsgen/__init__.py` (and `version` in `pyproject.toml`) to the new number, e.g. 0.3.0.
2. Commit and push. The Tests workflow runs on Windows and Linux.
3. Tag and push the tag:

       git tag v0.3.0
       git push origin v0.3.0

4. GitHub Actions runs the tests, builds `fsgen-app-0.3.0.zip` (+ `.sha256`) and `fsgen-full-0.3.0.zip`,
   and publishes the release with notes generated from your commits. If the tag and the version in the code
   differ, the build stops with a message.

On each PC: **Updates** (left menu) > **Check now** > **Install** > **Restart now**.

Notes
- Only tags like v1.2.3 are offered. Pre-releases and drafts are ignored.
- Updates install into the user's own folder (`%APPDATA%\fsgen\app`) and are used by `run.py` / `Start_fsgen.bat`.
  Start with `python run.py --no-updates` to run the originally installed files, or delete that folder to remove updates.
- A broken update that cannot start is skipped automatically and the installed version is used.
