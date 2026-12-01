# FS Generator (fsgen) v0.5.0

Reads a Tally trial balance in any supported layout, checks it, and collects the client details the
statements need. Statement generation (balance sheet, P&L, notes, tax) is the next stage.

## For clients and staff: the Windows program

1. Open the repository's **Releases** page and download `FSGenerator-windows-X.Y.Z.zip` from the latest release.
2. Unzip it somewhere permanent (for example `C:\FSGenerator`) and double-click **FSGenerator.exe**.
   No Python or other software is needed.
3. If Windows says "Windows protected your PC", click **More info**, then **Run anyway**. This appears because the
   program is not signed with a paid code-signing certificate.

**Updates ask first.** Each time the program starts (and every few hours while it is open) it quietly checks your
GitHub releases. If there is a newer version, a small box appears at the bottom right: "Update available - v0.x.x.
Update now?" with **Yes** and **Remind me later**. **Yes** downloads and verifies the update and restarts the program
(if client details are unsaved it waits for you). **Remind me later** stays quiet for four hours; a still newer version
asks again straight away. **Check for updates** in the left menu checks on demand without opening any window
(a small note says "You are up to date", or the same box appears). **Update settings** lets you change the repository,
turn the start-up check off, or choose to install updates without asking. A bigger change that cannot be applied as a
small update (for example a new library) is announced with a link to download the new full package instead.

Saved clients and your default CA details live in `%APPDATA%\fsgen` and are never touched by updates.
Installed updates live in `%APPDATA%\fsgen\app`; delete that folder to go back to the version in the unzipped folder.
If the program fails to start, a message appears and the details are saved in `%APPDATA%\fsgen\logs\error.log`.

## Trial balance layouts it reads

| Layout | How it looks |
|---|---|
| Detailed | One header row: Opening Dr/Cr, Debit, Credit, Closing Dr/Cr; groups shown by indentation |
| Closing only | Particulars, Debit, Credit (closing balances), main groups in bold |
| Opening and closing under two-row headers | "Opening Balance" and "Closing Balance" (and optionally "Transactions") each over Debit and Credit. Groups are worked out from the amounts because the indentation is unreliable; a stand-alone "Profit & Loss A/c" line is kept as a top-level line. Movement is closing minus opening when there are no transaction columns. |

New layouts are added as small "readers" (see `fsgen/readers/`); the app picks the right one by itself.

## The screens

1. **Import** - choose or drop the Excel/CSV file. The format and sheet are detected; you can override both.
2. **Review** - error/warning/note counts, a filterable list of checks, the ledger tree (with opening balances when the
   file has them, and a switch to hide ledgers with no balance) with problem markers, and the main groups. Download the checks as CSV.
3. **Client details** - company, CIN, financial year (filled from the file where possible), CA name /
   FRN / membership number (saved defaults, changeable per client), UDIN (always per client),
   place and date, directors with DIN, shareholders, related parties. Save clients and reopen them later.
4. **Generate** - readiness checklist. The statements themselves come in a later release.

## Privacy

The program runs only on the computer it is installed on (it listens on 127.0.0.1, protected by a per-run token) and
imported files are kept in a temporary folder deleted on exit. The only internet use is the update check: GitHub sees
the computer's internet address and the repository name. No client data is ever sent. Turn the check off in
**Check for updates**.

## For you: publishing a version

See `docs/RELEASING.md`. In short: change the version, push, then `git tag vX.Y.Z` and `git push origin vX.Y.Z`.
GitHub builds the update package, the full package and the Windows program and attaches them to the release.

## Run from source (developers)

    pip install openpyxl
    python run.py                      # opens the screens (same as Start_fsgen.bat)
    python -m fsgen inspect FILE.xlsx  # command-line check [--all] [--json] [--sheet NAME] [--reader NAME]
    python -m fsgen version
    python -m fsgen update [--install] [--repo owner/name]
    python run.py --no-updates         # ignore installed updates
    python -m unittest discover -s tests -v
    python tools/build_exe.py --dry-run   # shows the Windows build command (the build itself needs Windows + PyInstaller)

## Layout

- `fsgen/readers/` one reader per trial balance layout (add new formats here), `fsgen/detect.py` picks one
- `fsgen/validate.py` import checks; `fsgen/profile.py` client details; `fsgen/settings.py` saved defaults and clients
- `fsgen/server.py` local server; `fsgen/ui/index.html` the screens; `fsgen/gui.py` opens the window
- `fsgen/updater.py` GitHub update check and safe install; `run.py` launcher (also the .exe entry point)
- `tools/build_release.py` update/full packages; `tools/build_exe.py` Windows program; `.github/workflows/` automation

Never commit client trial balances or saved client files. Test data is generated in code.
