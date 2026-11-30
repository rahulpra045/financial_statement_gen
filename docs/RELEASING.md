# Releasing a new version

## The easy way: one command
When you receive a new package zip (for example `fsgen_v0.4.2.zip`), put it in your Downloads folder and run this
from your cloned repository folder:

    python tools\apply_zip.py "$HOME\Downloads\fsgen_v0.4.2.zip" --publish "What changed" --tag

It pulls the latest from GitHub, copies the new files in (never touching `.git`), runs the tests, commits, pushes, and
pushes the version tag that starts the release build. If anything is wrong (bad zip, tag already exists, a test fails)
it stops before changing or publishing anything. Leave off `--tag` to publish the code now and tag later, or leave off
`--publish` to only copy the files and run the tests. It does not delete files that a release removed; delete those by hand.

## The manual way

## Each release
1. Change `__version__` in `fsgen/__init__.py` and `version` in `pyproject.toml` (for example 0.4.2).
2. Commit and push to `main`. The **Tests** workflow runs on Windows and Linux and also builds and self-tests the
   Windows program (`exe-check`), so a broken build shows up before you publish.
3. Tag and push the tag:

       git tag v0.4.2
       git push origin v0.4.2

4. The **Release** workflow then
   - runs the tests and builds `fsgen-app-0.4.2.zip` (+ `.sha256`) and `fsgen-full-0.4.2.zip`, and publishes the release;
   - on Windows, builds `FSGenerator-windows-0.4.2.zip` (+ `.sha256`), starts the built program to prove it works
     (`--self-test`), and adds it to the same release.
   If the tag and the version in the code differ, the build stops with a message.

The first run takes a few minutes. Clients with the program see an "Update available" box the next time it starts (or when they click Check for updates) and choose Yes or Remind me later.

## Which file is for whom
| File | Used by |
|---|---|
| `FSGenerator-windows-X.Y.Z.zip` | Clients: first installation of the program (unzip, double-click). Also the "full reinstall". |
| `fsgen-app-X.Y.Z.zip` + `.sha256` | The program's updater (small, a few dozen KB). Nobody downloads it by hand. |
| `fsgen-full-X.Y.Z.zip` | People running from Python source. |

## When an update needs a full reinstall
Small updates replace only the app's own code. If a release needs something the installed program does not contain
(a new library, a newer Python), raise `REQUIRES_RUNTIME` in `fsgen/__init__.py` **and** `RUNTIME_LEVEL` in `run.py`
to the next number. Programs at the old level will not install that update; they show a message with a link to
download the new Windows package. (Leave both numbers alone for normal releases.)

## Good to know
- Only tags like v1.2.3 are offered. Pre-releases and drafts are ignored.
- Never move or delete a tag that has been released. Fix forward with a new version number.
- If GitHub's API is limiting requests (many computers behind one office connection), the updater falls back to the
  public release page automatically.
- The Windows program is unsigned, so Windows SmartScreen shows "Windows protected your PC" on first launch
  (More info > Run anyway). A code-signing certificate removes this; some antivirus products can also flag unsigned
  programs, which signing and time reduce.
- To test an update on one PC without publishing: run `python run.py --no-updates` to see the bundled version.
