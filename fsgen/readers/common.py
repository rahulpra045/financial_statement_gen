"""Helpers shared by all readers: number parsing, header matching, metadata, hierarchy."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

from ..model import ZERO

_TWO_PLACES = Decimal("0.01")


def norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower()) if s is not None else ""


def to_decimal(v) -> Optional[Decimal]:
    """Number from a cell; None if the cell is empty or not a number."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return Decimal(str(round(float(v), 6)))
    s = str(v).strip()
    if not s:
        return None
    if s in ("-", "--"):
        return ZERO
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    s = re.sub(r"(?i)\s*(dr|cr)\.?$", "", s)
    s = s.replace(",", "").replace("\u20b9", "").replace("Rs.", "").strip()
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


# Tally's standard groups (normalised). Used to recognise groups that have no ledgers listed.
KNOWN_GROUPS = {
    norm(x)
    for x in [
        "Branch / Divisions", "Capital Account", "Reserves & Surplus", "Current Assets",
        "Bank Accounts", "Cash-in-hand", "Deposits (Asset)", "Loans & Advances (Asset)",
        "Securities & Deposits (Asset)", "Stock-in-hand", "Sundry Debtors", "Current Liabilities",
        "Duties & Taxes", "Provisions", "Sundry Creditors", "Direct Expenses", "Direct Incomes",
        "Expenses (Direct)", "Expenses (Indirect)", "Income (Direct)", "Income (Indirect)",
        "Fixed Assets", "Indirect Expenses", "Indirect Incomes", "Investments", "Loans (Liability)",
        "Bank OD A/c", "Secured Loans", "Unsecured Loans", "Misc. Expenses (ASSET)",
        "Profit & Loss A/c", "Purchase Accounts", "Sales Accounts", "Suspense A/c", "Suspense Account",
        "Revenue Accounts", "Opening Stock", "Reserve & Surplus", "Income (Direct/Opr.)",
        "Expenses (Direct/Mfg.)", "Expenses (Indirect/Admn.)",
    ]
}

HDR = {
    "open_dr": r"^open(ing)?(bal(ance)?)?(dr|debit)$",
    "open_cr": r"^open(ing)?(bal(ance)?)?(cr|credit)$",
    "debit": r"^(debit|debits|dr|debittransactions|transactiondebit)$",
    "credit": r"^(credit|credits|cr|credittransactions|transactioncredit)$",
    "close_dr": r"^clos(e|ing)?(bal(ance)?)?(dr|debit)$",
    "close_cr": r"^clos(e|ing)?(bal(ance)?)?(cr|credit)$",
}
NAME_HDR = r"^(accountgroupname|accountname|ledgername|particulars|accountgroup|name|account)$"


def match_headers(grid, r: int) -> dict:
    """Map header keys (open_dr, debit, ...) to column indexes for row r."""
    found = {}
    if r >= grid.nrows:
        return found
    for c in range(len(grid.rows[r])):
        n = norm(grid.cell(r, c).value)
        if not n:
            continue
        for key, pat in HDR.items():
            if key not in found and re.match(pat, n):
                found[key] = c
                break
    return found


def find_name_col(grid, header_row: int, lookback: int = 4) -> int:
    for r in range(max(0, header_row - lookback), header_row + 1):
        for c in range(len(grid.rows[r])):
            if re.match(NAME_HDR, norm(grid.cell(r, c).value)):
                return c
    return 0


def is_total_label(text: str) -> bool:
    return norm(text) in ("total", "grandtotal", "totals")


def find_total_row(grid, start: int, name_col: int = 0) -> Optional[int]:
    for r in range(start, grid.nrows):
        if is_total_label(grid.text(r, name_col)):
            return r
    return None


_DATE_FORMATS = ("%d-%b-%y", "%d-%b-%Y", "%d %b %y", "%d %b %Y", "%d-%B-%Y")
_PERIOD_RE = re.compile(
    r"(\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4})\s*(?:to|-)\s*(\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4})"
)


def _parse_date(s: str):
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(s.strip(), f).date()
        except ValueError:
            continue
    return None


def find_period(grid, upto_row: int):
    for r in range(0, min(grid.nrows, upto_row + 3)):
        for c in range(len(grid.rows[r])):
            v = grid.cell(r, c).value
            if isinstance(v, str):
                m = _PERIOD_RE.search(v)
                if m:
                    a, b = _parse_date(m.group(1)), _parse_date(m.group(2))
                    if a and b:
                        return a, b
    return None


def extract_meta(grid, header_row: int, meta) -> None:
    """Company name, address and period from the lines above the header row."""
    lines = []
    for r in range(0, header_row):
        t = grid.text(r, 0)
        if t:
            lines.append(t)
    if lines and norm(lines[0]) != "trialbalance":
        meta.company = lines[0]
        addr = []
        for t in lines[1:]:
            if norm(t) == "trialbalance" or _PERIOD_RE.search(t):
                break
            if re.match(r"(?i)^(e-?mail|phone|ph|mobile|contact|gstin|pan)\b", t):
                continue
            addr.append(t)
        meta.address = [a.strip().rstrip(",").strip() for a in addr if a.strip().rstrip(",").strip()]
    p = find_period(grid, header_row)
    if p:
        meta.period_start, meta.period_end = p


def assign_hierarchy(rows: list, indent_reliable: bool) -> list:
    """Sets is_group, parent, level and path on every row. Returns the rows whose indentation
    had to be inferred (see below), so the caller can tell the user.

    Top-level (primary) groups are the bold rows if the file has bold rows, otherwise the
    least-indented rows that are a known Tally group or have rows nested under them.
    For the rest:
      * indent_reliable=True  -> a row followed by deeper rows is a group.
      * indent_reliable=False -> indentation can be sloppy, so a row is a group only if it is
        a known Tally group name, or the deeper rows after it add up to its own amount.
    Unindented rows that are not a recognised main group (e.g. creditor lists pasted without
    indentation) are treated as children of the group above them.
    """
    n = len(rows)
    if n == 0:
        return []
    any_bold = any(r.bold for r in rows)
    min_depth = min(r.depth for r in rows)
    repaired = []

    if any_bold:
        top = [r.bold for r in rows]
    else:
        top = [False] * n
        for i, r in enumerate(rows):
            if r.depth != min_depth:
                continue
            known = norm(r.name) in KNOWN_GROUPS
            block = []
            j = i + 1
            while j < n and rows[j].depth > r.depth:
                block.append(j)
                j += 1
            if known:
                top[i] = True
            elif block:
                # Unknown name with rows nested below: a real custom group only if they add up to it.
                md = min(rows[k].depth for k in block)
                direct = sum((rows[k].net_close for k in block if rows[k].depth == md), ZERO)
                top[i] = (abs(direct - r.net_close) <= _TWO_PLACES) or not indent_reliable
        if indent_reliable:
            # Runs of 3+ unindented, unrecognised rows are lists that lost their indentation
            # (e.g. a pasted creditor list): move them under the group above. A lone one is
            # treated as a custom main group.
            i = 0
            while i < n:
                if rows[i].depth == min_depth and not top[i]:
                    j = i
                    while j < n and rows[j].depth == min_depth and not top[j]:
                        j += 1
                    if j - i >= 3 and i > 0:
                        for k in range(i, j):
                            prev = rows[k - 1]
                            prev_is_group = top[k - 1] or norm(prev.name) in KNOWN_GROUPS
                            rows[k].depth = prev.depth + 2 if prev_is_group else prev.depth
                            repaired.append(k)
                    else:
                        for k in range(i, j):
                            top[k] = True
                    i = j
                else:
                    i += 1
        else:
            for i, r in enumerate(rows):
                if r.depth == min_depth:
                    top[i] = True

    is_group = [False] * n
    for i, r in enumerate(rows):
        if top[i]:
            is_group[i] = True
            continue
        block = []
        j = i + 1
        while j < n and not top[j] and rows[j].depth > r.depth:
            block.append(j)
            j += 1
        known = norm(r.name) in KNOWN_GROUPS
        if indent_reliable:
            is_group[i] = bool(block) or known
        else:
            ok = False
            if block:
                md = min(rows[k].depth for k in block)
                direct = sum((rows[k].net_close for k in block if rows[k].depth == md), ZERO)
                ok = abs(direct - r.net_close) <= _TWO_PLACES
            is_group[i] = known or ok

    stack = []
    for i, r in enumerate(rows):
        if top[i]:
            stack = [i]
            r.parent, r.level = None, 0
        else:
            while len(stack) > 1 and rows[stack[-1]].depth >= r.depth:
                stack.pop()
            if stack:
                p = stack[-1]
                r.parent, r.level = p, rows[p].level + 1
            else:
                r.parent, r.level = None, 0
            if is_group[i]:
                stack.append(i)
        r.is_group = is_group[i]
        r.path = (rows[r.parent].path if r.parent is not None else ()) + (r.name,)
    return repaired


_OPENING_LABEL = re.compile(r"^opening(bal(ance)?)?$")


def has_opening_label(grid, header_row: int, lookback: int = 4) -> bool:
    """True if a column heading such as 'Opening Balance' sits just above a Debit/Credit row."""
    for r in range(max(0, header_row - lookback), header_row + 1):
        for c in range(len(grid.rows[r])):
            if _OPENING_LABEL.match(norm(grid.cell(r, c).value)):
                return True
    return False


# ---- hierarchy from the amounts themselves (for files whose indentation cannot be trusted) -------------------
AMOUNT_COLS = ("open_dr", "open_cr", "debit", "credit", "close_dr", "close_cr")


def _amt(r) -> tuple:
    return tuple(getattr(r, c) for c in AMOUNT_COLS)


def _is_zero(t: tuple) -> bool:
    return all(abs(x) <= _TWO_PLACES for x in t)


def _same(a: tuple, b: tuple) -> bool:
    return all(abs(x - y) <= _TWO_PLACES for x, y in zip(a, b))


def _plus(a: tuple, b: tuple) -> tuple:
    return tuple(x + y for x, y in zip(a, b))


def _after_zero_rows(rows, i: int, end: int, parent_depth: int) -> int:
    """Index after any zero-balance rows from i on that are indented deeper than the parent."""
    while i < end and not rows[i].bold and _is_zero(_amt(rows[i])) and rows[i].depth > parent_depth:
        i += 1
    return i


def _subgroup_end(rows, i: int, end: int):
    """If rows[i] is a sub-group (its amounts equal the sum of the rows right after it), the index after its rows."""
    r = rows[i]
    target = _amt(r)
    if _is_zero(target):
        return None
    if norm(r.name) not in KNOWN_GROUPS and not (i + 1 < end and rows[i + 1].depth > r.depth):
        return None  # an unknown name only counts as a sub-group if the next line is indented under it
    run = tuple(ZERO for _ in AMOUNT_COLS)
    for j in range(i + 1, end):
        run = _plus(run, _amt(rows[j]))
        if _same(run, target):
            return _after_zero_rows(rows, j + 1, end, r.depth)
    return None


def assign_hierarchy_by_sums(rows: list) -> None:
    """Sets is_group, parent, level and path using the figures instead of the indentation.

    Bold rows are the main groups. A main group owns the lines after it until their amounts add up to its own;
    inside it, a line whose amounts equal the lines right after it is a sub-group (Sundry Debtors, Duties & Taxes, ...).
    Lines left over (for example 'Profit & Loss A/c') are stand-alone top-level lines. If a group's lines never add
    up to it, every line up to the next main group is kept under it and the import checks report the gap."""
    n = len(rows)
    for r in rows:
        r.parent, r.level, r.is_group, r.path = None, 0, False, (r.name,)
    zero = tuple(ZERO for _ in AMOUNT_COLS)
    i = 0
    while i < n:
        p = rows[i]
        if not p.bold:
            i += 1
            continue
        p.is_group = True
        end = i + 1
        while end < n and not rows[end].bold:
            end += 1
        target, run, k = _amt(p), zero, i + 1
        matched = _is_zero(target)
        while k < end and not matched:
            sub_end = _subgroup_end(rows, k, end)
            rows[k].parent = i
            if sub_end:
                rows[k].is_group = True
                for m in range(k + 1, sub_end):
                    rows[m].parent = k
                run, k = _plus(run, _amt(rows[k])), sub_end
            else:
                run, k = _plus(run, _amt(rows[k])), k + 1
            matched = _same(run, target)
        if matched:
            while k < end and _is_zero(_amt(rows[k])) and rows[k].depth > p.depth:
                rows[k].parent = i
                k += 1
            i = k  # anything between here and the next main group stays a stand-alone line
        else:
            i = end
    for r in rows:
        if r.parent is not None:
            r.level = rows[r.parent].level + 1
            r.path = rows[r.parent].path + (r.name,)
