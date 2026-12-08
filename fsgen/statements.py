"""The 13 balance sheet notes (Notes 3 to 15) and the Balance Sheet built from them.

Every ledger's balance is placed on its note line (see mapping.py); each note adds up its lines; the Balance Sheet
takes each note's total. The profit and loss ledgers are summed into the year's result, which is used to work out
whether Reserve & Surplus in the trial balance already contains it (as in files where the books are closed) or
needs it added (as in files taken before the result is transferred)."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from .mapping import MapEntry, load_rules
from .model import ZERO, TrialBalance

TOL = Decimal("0.01")
_DEBIT_POSITIVE = ("asset", "expense", "memo")


def _fmt(x: Decimal) -> str:
    return f"{x:,.2f}"


def build_statements(tb: TrialBalance, entries: list) -> dict:
    rules = load_rules()
    cat = rules["targets"]
    has_py = tb.meta.has_opening
    lines = {tid: {"cy": ZERO, "py": ZERO, "members": {}} for tid in cat}
    netted = {}  # target id -> {"cy", "py", "leaves": {key: {...}}}: ledgers set off against each other
    unmapped = []

    for e in entries:
        cy_net = e.row.net_close
        py_net = e.row.net_open if has_py else ZERO
        missing = False
        for period, net in (("cy", cy_net), ("py", py_net)):
            if abs(net) <= TOL:
                continue
            tid = e.debit if net > 0 else e.credit
            if tid is None:
                missing = True
                continue
            if cat[tid]["side"] == "net":
                group = netted.setdefault(tid, {"cy": ZERO, "py": ZERO, "leaves": {}})
                group[period] += net
                leaf = group["leaves"].setdefault(e.key, {"name": e.row.name, "path": " / ".join(e.row.path[:-1]),
                                                           "cy": ZERO, "py": ZERO})
                leaf[period] += net
                continue
            amount = net if cat[tid]["side"] in _DEBIT_POSITIVE else -net
            line = lines[tid]
            line[period] += amount
            m = line["members"].setdefault(e.key, {"name": e.row.name, "path": " / ".join(e.row.path[:-1]),
                                                   "cy": ZERO, "py": ZERO})
            m[period] += amount
        if missing:
            unmapped.append(e)

    # a netted total lands on the liability line when it is a net credit, on the asset line when a net debit
    for tid, group in netted.items():
        for period in ("cy", "py"):
            total = group[period]
            if abs(total) <= TOL:
                continue
            land, sign = (cat[tid]["liability"], -1) if total < 0 else (cat[tid]["asset"], 1)
            for key, leaf in group["leaves"].items():
                if abs(leaf[period]) <= TOL:
                    continue
                lines[land][period] += sign * leaf[period]
                m = lines[land]["members"].setdefault(key, {"name": leaf["name"], "path": leaf["path"], "cy": ZERO, "py": ZERO})
                m[period] += sign * leaf[period]

    def tot(ids, period):
        return sum((lines[i][period] for i in ids), ZERO)

    income = [i for i, t in cat.items() if t["side"] == "income"]
    expense = [i for i, t in cat.items() if t["side"] == "expense"]
    result_cy = tot(income, "cy") - tot(expense, "cy")

    note_ids = {n["no"]: n["lines"] for n in rules["notes"]}
    amount = lambda no, period: tot(note_ids[no], period)

    # deferred tax: a net debit is an asset, a net credit is a liability
    dt = {p: amount(6, p) for p in ("cy", "py")}
    dt_asset = {p: max(dt[p], ZERO) for p in dt}
    dt_liab = {p: max(-dt[p], ZERO) for p in dt}

    # reserve & surplus: is this year's result already in the trial balance's reserve?
    res_cy, res_py = lines["n4.reserves"]["cy"], lines["n4.reserves"]["py"]

    def liabilities(period, reserve):
        return (amount(3, period) + reserve + amount(5, period) + dt_liab[period] + amount(7, period)
                + amount(8, period) + amount(9, period) + amount(10, period))

    def assets(period):
        return (dt_asset[period] + amount(11, period) + amount(12, period) + amount(13, period)
                + amount(14, period) + amount(15, period))

    a_cy, a_py = assets("cy"), assets("py")
    diff0 = a_cy - liabilities("cy", res_cy)
    if abs(diff0) <= TOL:
        case, added = "included", ZERO
    elif abs(diff0 - result_cy) <= TOL:
        case, added = "added", result_cy
    else:
        case, added = "unresolved", ZERO
    reserve_cy = res_cy + added

    # ---- notes ----
    notes = []
    for spec in rules["notes"]:
        no = spec["no"]
        items = []
        if no == 4:
            if has_py:
                items.append({"id": "n4.opening", "label": "Balance at the beginning of the year", "cy": res_py, "py": None})
                if case == "included":
                    items.append({"id": "n4.profit", "label": "Profit/(loss) for the year (after tax, as already booked)",
                                  "cy": res_cy - res_py, "py": None})
                elif case == "added":
                    items.append({"id": "n4.profit", "label": "Add: profit/(loss) for the year", "cy": result_cy, "py": None})
                    if abs(res_cy - res_py) > TOL:
                        items.append({"id": "n4.other", "label": "Other movements as per books", "cy": res_cy - res_py, "py": None})
                else:
                    items.append({"id": "n4.other", "label": "Movement as per books", "cy": res_cy - res_py, "py": None})
            else:
                items.append({"id": "n4.books", "label": "Balance as per books", "cy": res_cy, "py": None})
                if case == "added":
                    items.append({"id": "n4.profit", "label": "Add: profit/(loss) for the year", "cy": result_cy, "py": None})
            for line in items:
                line["members"] = []
            members = [dict(m, cy=m["cy"], py=m["py"]) for m in lines["n4.reserves"]["members"].values()]
            total = {"cy": reserve_cy, "py": res_py}
            notes.append({"no": 4, "title": spec["title"], "lines": items, "cy": total["cy"], "py": total["py"],
                          "ledgers": members})
            continue
        for tid in spec["lines"]:
            L = lines[tid]
            if abs(L["cy"]) > TOL or abs(L["py"]) > TOL:
                items.append({"id": tid, "label": cat[tid]["label"], "cy": L["cy"], "py": L["py"],
                              "members": sorted(L["members"].values(), key=lambda m: -abs(m["cy"]))})
        notes.append({"no": no, "title": spec["title"], "lines": items, "cy": amount(no, "cy"), "py": amount(no, "py")})
    note_total = {n["no"]: n for n in notes}

    # ---- balance sheet ----
    nt = lambda no, p: note_total[no][p]
    liab_rows = [
        ("Shareholders' funds", None, None, None, "head"),
        ("Share capital", 3, nt(3, "cy"), nt(3, "py"), ""),
        ("Reserves and surplus", 4, reserve_cy, res_py, ""),
        ("Non-current liabilities", None, None, None, "head"),
        ("Long-term borrowings", 5, nt(5, "cy"), nt(5, "py"), ""),
        ("Deferred tax liabilities (net)", 6, dt_liab["cy"], dt_liab["py"], ""),
        ("Current liabilities", None, None, None, "head"),
        ("Short-term borrowings", 7, nt(7, "cy"), nt(7, "py"), ""),
        ("Trade payables", 8, nt(8, "cy"), nt(8, "py"), ""),
        ("Other current liabilities", 9, nt(9, "cy"), nt(9, "py"), ""),
        ("Short-term provisions", 10, nt(10, "cy"), nt(10, "py"), ""),
    ]
    asset_rows = [
        ("Non-current assets", None, None, None, "head"),
        ("Property, plant and equipment", 11, nt(11, "cy"), nt(11, "py"), ""),
        ("Deferred tax assets (net)", 6, dt_asset["cy"], dt_asset["py"], ""),
        ("Current assets", None, None, None, "head"),
        ("Inventories", 12, nt(12, "cy"), nt(12, "py"), ""),
        ("Trade receivables", 13, nt(13, "cy"), nt(13, "py"), ""),
        ("Cash and cash equivalents", 14, nt(14, "cy"), nt(14, "py"), ""),
        ("Other current assets", 15, nt(15, "cy"), nt(15, "py"), ""),
    ]
    liab_total = {"cy": liabilities("cy", reserve_cy), "py": liabilities("py", res_py)}
    asset_total = {"cy": a_cy, "py": a_py}
    diff = {"cy": asset_total["cy"] - liab_total["cy"], "py": asset_total["py"] - liab_total["py"]}

    # ---- checks ----
    checks = []

    def add(sev, code, msg):
        checks.append({"severity": sev, "code": code, "message": msg})

    if unmapped:
        bal = sum((abs(e.row.net_close) for e in unmapped), ZERO)
        names = ", ".join(f"'{e.row.name}'" for e in unmapped[:5]) + (" and more" if len(unmapped) > 5 else "")
        add("error", "UNMAPPED", f"{len(unmapped)} ledger(s) with a balance have no line yet (closing total {_fmt(bal)}): "
                                 f"{names}. Choose a line for them on the Mapping step.")
    if abs(diff["cy"]) > TOL:
        hint = ""
        if case == "unresolved":
            hint = (f" The year's profit from the income and expense ledgers is {_fmt(result_cy)}; the gap does not match it. "
                    f"Either some ledgers are on the wrong line, or the trial balance's ledger lines do not add up to its own "
                    f"totals (see the import checks on the Review step).")
        add("error", "BS_NOT_BALANCED_CY", f"The balance sheet does not balance: assets {_fmt(asset_total['cy'])}, "
                                          f"equity and liabilities {_fmt(liab_total['cy'])} (difference {_fmt(abs(diff['cy']))}).{hint}")
    if has_py and abs(diff["py"]) > TOL:
        add("error", "BS_NOT_BALANCED_PY", f"The previous year's balance sheet (from the opening balances) does not balance: "
                                          f"assets {_fmt(asset_total['py'])}, equity and liabilities {_fmt(liab_total['py'])} "
                                          f"(difference {_fmt(abs(diff['py']))}).")
    if not has_py:
        add("info", "NO_PREVIOUS_YEAR", "This file has no opening balances, so previous year figures are not available.")
    if case == "included":
        add("info", "RESERVE_INCLUDES_RESULT", "Reserves and surplus in the trial balance already contain this year's result "
                                               "(the books are closed to reserves), so the profit is not added again.")
    elif case == "added":
        add("info", "RESULT_ADDED_TO_RESERVE", f"This year's profit/(loss) of {_fmt(result_cy)} was not yet in reserves and "
                                               f"has been added to Reserves and surplus (Note 4).")
    memo = lines["memo.pl_account"]
    if abs(memo["cy"]) > TOL and abs(memo["cy"] - result_cy) > TOL:
        add("warning", "PL_LINE_DIFFERS", f"The 'Profit & Loss A/c' line shows {_fmt(memo['cy'])} but the income and expense "
                                          f"ledgers give {_fmt(result_cy)}.")
    if abs(memo["py"]) > TOL:
        add("warning", "PL_LINE_OPENING", "The 'Profit & Loss A/c' line has an opening balance. If it is accumulated profit "
                                          "or loss, map it to Reserves and surplus.")
    for no, n in note_total.items():
        if no in (4, 6):
            continue
        for line in n["lines"]:
            if line["cy"] < -TOL:
                add("warning", "OPPOSITE_BALANCE", f"Note {no} line '{line['label']}' is negative ({_fmt(line['cy'])}): it contains "
                                                   f"balances on the opposite side. Check the mapping.")
    add("info", "PL_RESULT", f"Profit/(loss) before tax from the income and expense ledgers: {_fmt(result_cy)}.")

    return {
        "has_previous_year": has_py,
        "notes": notes,
        "balance_sheet": {
            "liabilities": [dict(zip(("label", "note", "cy", "py", "kind"), r)) for r in liab_rows],
            "assets": [dict(zip(("label", "note", "cy", "py", "kind"), r)) for r in asset_rows],
            "total_liabilities": liab_total, "total_assets": asset_total, "difference": diff,
        },
        "reserve_case": case,
        "result_before_tax": result_cy,
        "unmapped": [e.key for e in unmapped],
        "checks": checks,
        "ready": not any(c["severity"] == "error" for c in checks),
    }


def jsonable(x):
    """Decimals to floats, recursively, for the screens."""
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    return x
