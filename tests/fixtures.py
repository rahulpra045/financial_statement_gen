"""Builds small, anonymised trial-balance files that imitate each supported Tally layout."""
from __future__ import annotations

import csv
from decimal import Decimal as D

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

# (name, opening_dr, opening_cr, debit, credit); closing is derived.
DEBTORS = [
    ("M/s Alpha Traders Pvt. Ltd.", 1000, 0, 5000, 3000),
    ("Alpha Traders Private Limited", 0, 0, 200, 0),
    ("Beta Stores", 0, 500, 1500, 400),
]
CREDITORS = [
    ("Supplier One", 0, 4000, 1000, 6000),
    ("Supplier Two", 0, 0, 0, 2500),
    ("Supplier Three", 100, 0, 600, 0),
    ("Supplier Four", 0, 800, 800, 300),
]


def _closing(o_dr, o_cr, dr, cr):
    net = D(o_dr) - D(o_cr) + D(dr) - D(cr)
    return (net, D(0)) if net >= 0 else (D(0), -net)


def _tree():
    """Group structure with ledgers: (group, subgroup or None, ledger rows)."""
    return [
        ("Capital Account", None, [("Partner A", 0, 20000, 0, 0)]),
        ("Current Assets", "Bank Accounts", [("Test Bank", 5000, 0, 9000, 4000)]),
        ("Current Assets", "Sundry Debtors", DEBTORS),
        ("Current Liabilities", "Sundry Creditors", CREDITORS),
        ("Revenue Accounts", "Income (Direct/Opr.)", [("Sales", 0, 0, 0, 12000)]),
        ("Revenue Accounts", "Expenses (Indirect/Admn.)", [("Rent", 0, 0, 3000, 0), ("Salary", 0, 0, 2000, 0)]),
    ]


def _sum(rows):
    """Group row as Tally shows it: closing debit and credit are the separate sums of the ledgers'."""
    o_dr = sum(D(r[1]) for r in rows); o_cr = sum(D(r[2]) for r in rows)
    dr = sum(D(r[3]) for r in rows); cr = sum(D(r[4]) for r in rows)
    c_dr = sum(_closing(*r[1:5])[0] for r in rows); c_cr = sum(_closing(*r[1:5])[1] for r in rows)
    return o_dr, o_cr, dr, cr, (c_dr, c_cr)


def make_detailed(path, column_order=None, edit_closing=None, stray=True, unindent_creditors=True,
                  company_header=False):
    """7-column export with indentation by leading spaces. Balanced by an offsetting 'Cash' ledger."""
    cols = column_order or ["name", "open_dr", "open_cr", "debit", "credit", "close_dr", "close_cr"]
    titles = {"name": "Account/Group Name", "open_dr": "Opening Bal(Dr)", "open_cr": "Opening Bal(Cr)",
              "debit": "Debit", "credit": "Credit", "close_dr": "Closing Bal(Dr)", "close_cr": "Closing Bal(Cr)"}
    tree = _tree()
    # Balancing "Cash" ledger: makes opening, period and closing columns each balance.
    allrows = [r for _, _, rs in tree for r in rs]
    open_net = sum(D(r[1]) - D(r[2]) for r in allrows)
    tot_dr = sum(D(r[3]) for r in allrows)
    tot_cr = sum(D(r[4]) for r in allrows)
    cash = ("Cash", max(-open_net, D(0)), max(open_net, D(0)),
            100000 + max(tot_cr - tot_dr, D(0)), 100000 + max(tot_dr - tot_cr, D(0)))
    tree.append(("Current Assets", "Cash-in-hand", [cash]))
    out = []

    def emit(depth, name, vals, is_ledger=False, edit=None):
        o_dr, o_cr, dr, cr, (c_dr, c_cr) = vals
        if edit and name in edit:
            c_dr, c_cr = _closing(0, 0, edit[name], 0)
        row = {"name": " " * depth + name, "open_dr": o_dr, "open_cr": o_cr, "debit": dr, "credit": cr,
               "close_dr": c_dr, "close_cr": c_cr}
        out.append(row)

    order = []
    for g, sg, rs in tree:
        if g not in order:
            order.append(g)
    for g in order:
        grp_rows = [(sg, rs) for gg, sg, rs in tree if gg == g]
        flat = [r for _, rs in grp_rows for r in rs]
        emit(0, g, _sum(flat))
        for sg, rs in grp_rows:
            if sg:
                emit(4, sg, _sum(rs))
            for r in rs:
                is_cred = sg == "Sundry Creditors"
                depth = 0 if (is_cred and unindent_creditors) else (6 if sg else 4)
                emit(depth, r[0], _sum([r]), True, edit_closing)
    # grand total from top-level groups
    tops = [r for r in out if r["name"] in order]
    totals = {k: sum(r[k] for r in tops) for k in ("open_dr", "open_cr", "debit", "credit", "close_dr", "close_cr")}

    wb = Workbook(); ws = wb.active; ws.title = "TRAIL"
    r0 = 2 if not company_header else 5
    if company_header:
        ws["A1"] = "SAMPLE TRADERS PRIVATE LIMITED"; ws["A2"] = "12 Test Road"; ws["A3"] = "Trial Balance"; ws["A4"] = "1-Apr-25 to 31-Mar-26"
    for j, k in enumerate(cols):
        ws.cell(r0, j + 1, titles[k]).font = Font(bold=True)
    rr = r0 + 1
    for row in out:
        for j, k in enumerate(cols):
            ws.cell(rr, j + 1, row[k] if k == "name" else float(row[k]))
        rr += 1
    if stray:
        ws.cell(r0 + 2, len(cols) + 1, 12345.5)  # stray value in an unmapped column
    ws.cell(rr + 1, 1, "Total").font = Font(bold=True)
    for j, k in enumerate(cols):
        if k != "name":
            ws.cell(rr + 1, j + 1, float(totals[k]))
    wb.save(path)
    return path


def make_closing(path, group_mismatch=False, stray_ledger=True):
    """2-column closing export: bold groups, alignment indent, Rent at the wrong indent, group-only debtors."""
    wb = Workbook(); ws = wb.active; ws.title = "Trial"
    ws["A1"] = "SAMPLE SERVICES PRIVATE LIMITED"; ws["A2"] = "Test Address"; ws["A3"] = "Noida - 201301"
    ws["A4"] = "E-Mail : test@example.com"; ws["A5"] = "Trial Balance"; ws["A6"] = "1-Apr-25 to 31-Mar-26"
    ws["A8"] = "Particulars"; ws["B8"] = "1-Apr-25 to 31-Mar-26"; ws["B9"] = "Closing Balance"
    ws["B10"] = "Debit"; ws["C10"] = "Credit"
    bump = 500 if group_mismatch else 0
    extra = 100 if stray_ledger else 0
    rows = [  # (name, bold, indent, dr, cr)
        ("Capital Account", True, 0, None, 100000),
        ("Owner One", False, 2, None, 100000),
        ("Current Liabilities", True, 0, None, 7000 + bump),
        ("Duties & Taxes", False, 2, None, 5000),
        ("Salary Payable", False, 2, None, 2000),
        ("Fixed Assets", True, 0, 30000, None),
        ("Laptop", False, 2, 30000, None),
        ("Current Assets", True, 0, 90000, None),
        ("Sundry Debtors", False, 2, 40000, None),
        ("Bank Accounts", False, 2, 50000, None),
        ("Test Bank", False, 3, 50000, None),
        ("Indirect Expenses", True, 0, 8000 + extra, None),
        ("Salary Exp", False, 2, 5000, None),
        ("Rent", False, 1, 2000, None),          # inconsistent indent
        ("Office Exp", False, 2, 1000, None),     # must stay under Indirect Expenses
        ("Sales Accounts", True, 0, None, 21000 + extra),
        ("Commission Income", False, 2, None, 21000 + extra),
    ]
    # make it balance: Dr = 30000+90000+8000 = 128000 ; Cr = 100000+7000(+bump)+21000 = 128000
    r = 11
    for name, bold, indent, dr, cr in rows:
        c = ws.cell(r, 1, name); c.font = Font(bold=bold); c.alignment = Alignment(indent=indent)
        if dr is not None: ws.cell(r, 2, dr).font = Font(bold=bold)
        if cr is not None: ws.cell(r, 3, cr).font = Font(bold=bold)
        r += 1
    if stray_ledger:
        ws["E24"] = "Interest on TDS"; ws["F24"] = 100   # row 24 is the 'Rent' row
    ws.cell(r, 1, "Grand Total").font = Font(bold=True)
    ws.cell(r, 2, 128000 + extra).font = Font(bold=True)
    ws.cell(r, 3, 128000 + bump + extra).font = Font(bold=True)
    wb.save(path)
    return path


def make_not_a_trial_balance(path):
    wb = Workbook(); ws = wb.active; ws.title = "Notes"
    ws["A1"] = "Note 3 Share capital"; ws["A2"] = "Authorised"; ws["B2"] = 100000
    ws2 = wb.create_sheet("List"); ws2["A1"] = "Name"; ws2["B1"] = "Amount"; ws2["A2"] = "X"; ws2["B2"] = 5
    wb.save(path)
    return path


def make_csv(path):
    rows = [
        ["Account/Group Name", "Opening Bal(Dr)", "Opening Bal(Cr)", "Debit", "Credit", "Closing Bal(Dr)", "Closing Bal(Cr)"],
        ["Capital Account", 0, 1000, 0, 0, 0, 1000],
        ["    Owner", 0, 1000, 0, 0, 0, 1000],
        ["Current Assets", 1000, 0, 0, 0, 1000, 0],
        ["    Bank Accounts", 1000, 0, 0, 0, 1000, 0],
        ["      Test Bank", 1000, 0, 0, 0, 1000, 0],
        ["Total", 1000, 1000, 0, 0, 1000, 1000],
    ]
    with open(path, "w", newline="") as fh:
        csv.writer(fh).writerows(rows)
    return path
