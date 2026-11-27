from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from .detect import NoReaderMatched, detect, read_trial_balance
from .grid import UnsupportedFile
from .model import ZERO
from .validate import fmt, validate

ICON = {"error": "ERROR  ", "warning": "WARNING", "info": "INFO   "}


def cmd_inspect(args) -> int:
    try:
        det = detect(args.file, sheet=args.sheet, reader=args.reader)
    except UnsupportedFile as e:
        print(f"Cannot read file: {e}")
        return 2
    print("Candidates (best first):")
    for c in det.candidates[:6]:
        if c.score.value > 0:
            print(f"  {c.score.value:4.2f}  sheet '{c.grid.name}'  reader '{c.reader.name}'  - {'; '.join(c.score.reasons)}")
    if not det.best:
        print("\nNo trial balance layout recognised. Choose the format manually with --reader / --sheet.")
        return 1
    if det.ambiguous:
        print("\nNote: more than one sheet looks like a trial balance; using the best match. Override with --sheet.")
    try:
        tb = read_trial_balance(args.file, sheet=args.sheet or det.best.grid.name, reader=args.reader or det.best.reader.name)
    except NoReaderMatched as e:
        print(e)
        return 1
    issues = validate(tb)

    if args.json:
        out = tb.to_dict()
        out["issues"] = [vars(i) for i in issues]
        print(json.dumps(out, indent=2, default=str))
        return 0

    m = tb.meta
    print(f"\nFormat   : {m.source_format}   sheet: {m.sheet_name}")
    print(f"Company  : {m.company or '(not in file)'}")
    if m.address:
        print(f"Address  : {', '.join(m.address)}")
    print(f"Period   : {m.period_start or '?'} to {m.period_end or '?'}")
    print(f"Has opening balances: {m.has_opening}   Has period movement: {m.has_movement}")
    print(f"Rows     : {len(tb.rows)}  (groups {sum(r.is_group for r in tb.rows)}, ledgers {len(tb.ledgers())})")
    print(f"Party detail: {tb.party_detail() or 'n/a'}")
    print("\nPrimary groups (closing, debit positive):")
    for g in tb.top_groups():
        print(f"  {g.name:<32} {fmt(g.net_close):>18}   ({len(g.children)} children)")
    leaves = tb.leaves()
    print(f"\nLedger totals: debit {fmt(sum((r.close_dr for r in leaves), ZERO))}   credit {fmt(sum((r.close_cr for r in leaves), ZERO))}")
    counts = Counter(i.severity for i in issues)
    print(f"\nChecks: {counts.get('error', 0)} errors, {counts.get('warning', 0)} warnings, {counts.get('info', 0)} notes")
    limit = None if args.all else 25
    shown = 0
    for sev in ("error", "warning", "info"):
        for i in [x for x in issues if x.severity == sev]:
            if limit is not None and shown >= limit:
                break
            print(f"  [{ICON[sev]}] {i.code}: {i.message}")
            shown += 1
    if limit is not None and len(issues) > shown:
        print(f"  ... {len(issues) - shown} more (use --all)")
    return 0


def cmd_version(args) -> int:
    from pathlib import Path

    from . import __version__

    print(f"fsgen {__version__}  ({Path(__file__).resolve().parent})")
    return 0


def cmd_update(args) -> int:
    from . import updater
    from .settings import load_settings

    repo = args.repo or load_settings()["updates"]["repo"] or updater.UPDATE_REPO
    try:
        res = updater.check(repo)
        print(f"Installed: {res['current']}   Latest: {res['latest']}")
        if not res["available"]:
            print("You are up to date.")
            return 0
        print(res["release"].notes or "(no release notes)")
        if args.install:
            path = updater.download_and_stage(res["release"])
            print(f"Installed {res['latest']} to {path}. Start the app with run.py to use it.")
        else:
            print("Run again with --install to install it.")
        return 0
    except updater.UpdateError as e:
        print(e)
        return 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="fsgen", description="Financial statement generator")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("version", help="Show the version").set_defaults(func=cmd_version)
    pu = sub.add_parser("update", help="Check GitHub for a newer version")
    pu.add_argument("--repo", help="owner/name of the GitHub repository")
    pu.add_argument("--install", action="store_true")
    pu.set_defaults(func=cmd_update)
    pg = sub.add_parser("gui", help="Open the app window (default)")
    pg.add_argument("--port", type=int, default=0)
    pg.add_argument("--no-window", action="store_true", help="start the server without opening a window")
    pi = sub.add_parser("inspect", help="Detect the trial balance format and run import checks")
    pi.add_argument("file")
    pi.add_argument("--sheet")
    pi.add_argument("--reader")
    pi.add_argument("--json", action="store_true")
    pi.add_argument("--all", action="store_true", help="show every issue")
    pi.set_defaults(func=cmd_inspect)
    args = p.parse_args(argv)
    if args.cmd in (None, "gui"):
        from .gui import main as gui_main

        return gui_main(port=getattr(args, "port", 0), open_window=not getattr(args, "no_window", False))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
