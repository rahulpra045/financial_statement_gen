# FS Generator (fsgen) v0.3.0

Reads a Tally trial balance in any supported layout, checks it, and collects the client details
the statements need. Statement generation (balance sheet, P&L, notes, tax) is the next stage.

## Start the app (screens)

1. Install Python 3.10+ from python.org (tick "Add Python to PATH").
2. Open a command prompt once and run: `pip install openpyxl`
3. Double-click **Start_fsgen.bat**. The app opens in your browser (or in its own window if you also
   run `pip install pywebview`).

Or from a command prompt: `python run.py` (the launcher that also uses installed updates).

The app runs only on your computer (127.0.0.1) and needs no internet. Imported files live in a
temporary folder that is deleted when you quit. Saved client details and your default CA details are
stored in `%APPDATA%\fsgen` (Windows) or `~/.fsgen`. Use the **Quit** button when finished.

## The screens

1. **Import** - choose or drop the Excel/CSV file. The format and sheet are detected; you can override both.
2. **Review** - error/warning/note counts, a filterable list of checks, the ledger tree with problem
   markers, and the main groups. Download the checks as CSV.
3. **Client details** - company, CIN, financial year (filled from the file where possible), CA name /
   FRN / membership number (saved defaults, changeable per client), UDIN (always per client),
   place and date, directors with DIN, shareholders, related parties. Add as many rows as needed.
   Save clients and reopen them later.
4. **Generate** - readiness checklist. The statements themselves come in the next release.

## Updates from GitHub

The left menu has **Updates**: enter your repository (owner/name), **Check now**, **Install**, **Restart now**.
Updates are downloaded from your GitHub Releases, verified against a SHA-256 checksum and installed into your own
folder (`%APPDATA%\fsgen\app`), never over the original files. A broken update is skipped automatically. Nothing is
checked or installed unless you ask (or tick "Check automatically when the app starts"). Only the repository name goes to
GitHub; no client data does. See `docs/RELEASING.md` for how to publish a new version.

## Command line (still available)

    python -m fsgen inspect path/to/trial_balance.xlsx [--all] [--json] [--sheet NAME] [--reader NAME]
    python -m fsgen version
    python -m fsgen update [--install] [--repo owner/name]
    python run.py --no-updates      # run the originally installed files, ignoring installed updates

## Tests

    python -m unittest discover -s tests -v
    FSGEN_SAMPLES=/path/to/real/files python -m unittest discover -s tests -v   # optional

## Layout

- `fsgen/readers/` one reader per trial balance layout (add new formats here), `fsgen/detect.py` picks one
- `fsgen/validate.py` import checks; `fsgen/profile.py` client details and their validation
- `fsgen/updater.py` GitHub update check and safe install; `run.py` launcher; `tools/build_release.py` release files
- `fsgen/settings.py` saved defaults and clients; `fsgen/server.py` local server; `fsgen/ui/index.html` the screens

Never commit client trial balances or saved client files. Test data is generated in code.
