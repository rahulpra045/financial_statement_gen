"""Checks run on every imported trial balance, before anything is generated."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from .model import ZERO, Issue, TrialBalance

TOL = Decimal("0.01")


def fmt(x: Decimal) -> str:
    return f"{x:,.2f}"


def side(x: Decimal) -> str:
    """Debit-positive number as '1,234.00 Dr' / '1,234.00 Cr'."""
    return f"{fmt(abs(x))} {'Dr' if x >= 0 else 'Cr'}"


def normalize_party(name: str) -> str:
    """Key used to spot the same party typed two ways (M/S X Pvt. Ltd. vs X Private Limited)."""
    s = name.lower()
    s = re.sub(r"\bm\s*/\s*s\.?\b", " ", s)
    s = re.sub(r"\bprivate\b", "pvt", s)
    s = re.sub(r"\blimited\b", "ltd", s)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def validate(tb: TrialBalance) -> list:
    issues = list(tb.warnings)
    leaves = tb.leaves()

    # 1. The file's own grand total is the reference. Without one, use the main groups.
    st = tb.stated_totals
    if st and st.close_dr is not None and st.close_cr is not None:
        ref_dr, ref_cr, ref_name = st.close_dr, st.close_cr, "grand total"
    else:
        tops = tb.top_groups()
        ref_dr = sum((r.close_dr for r in tops), ZERO)
        ref_cr = sum((r.close_cr for r in tops), ZERO)
        ref_name = "main group figures"
        issues.append(Issue("warning", "NO_GRAND_TOTAL", "No grand total row was found, so the file's totals could not be checked."))
    if st:
        if tb.meta.has_opening and st.open_dr is not None and st.open_cr is not None and abs(st.open_dr - st.open_cr) > TOL:
            issues.append(Issue("error", "OPENING_NOT_BALANCED", f"Opening debit {fmt(st.open_dr)} and credit {fmt(st.open_cr)} differ."))
        if tb.meta.has_movement and st.debit is not None and st.credit is not None and abs(st.debit - st.credit) > TOL:
            issues.append(Issue("error", "MOVEMENT_NOT_BALANCED", f"Period debit {fmt(st.debit)} and credit {fmt(st.credit)} differ."))

    balanced = abs(ref_dr - ref_cr) <= TOL
    if not balanced:
        issues.append(Issue("error", "NOT_BALANCED",
                            f"The {ref_name} does not balance: debits {fmt(ref_dr)}, credits {fmt(ref_cr)} "
                            f"(difference {fmt(abs(ref_dr - ref_cr))})."))

    # 2. The ledger lines should add up to that reference.
    dr = sum((r.close_dr for r in leaves), ZERO)
    cr = sum((r.close_cr for r in leaves), ZERO)
    if abs(dr - ref_dr) > TOL or abs(cr - ref_cr) > TOL:
        if balanced:
            msg = (f"The trial balance balances (debits and credits both {fmt(ref_dr)}), but the ledger lines listed add up to "
                   f"debit {fmt(dr)} and credit {fmt(cr)}. Some ledger lines are missing or were changed; "
                   f"see the group and ledger checks for where.")
        else:
            msg = (f"The ledger lines listed add up to debit {fmt(dr)} and credit {fmt(cr)}, which differs from the "
                   f"{ref_name} (debit {fmt(ref_dr)}, credit {fmt(ref_cr)}).")
        issues.append(Issue("warning", "LEDGER_DETAIL_GAP", msg))

    if tb.meta.has_opening and st and st.open_dr is not None and st.open_cr is not None:
        odr = sum((r.open_dr for r in leaves), ZERO)
        ocr = sum((r.open_cr for r in leaves), ZERO)
        if abs(odr - st.open_dr) > TOL or abs(ocr - st.open_cr) > TOL:
            issues.append(Issue("warning", "OPENING_DETAIL_GAP",
                                f"The ledger lines' opening balances add up to debit {fmt(odr)} and credit {fmt(ocr)}, "
                                f"but the file's opening total is debit {fmt(st.open_dr)} and credit {fmt(st.open_cr)}."))

    # 3. Each group's figure against the rows beneath it.
    for g in tb.rows:
        if not g.children:
            continue
        kids = tb.children_of(g)
        kid_net = sum((k.net_close for k in kids), ZERO)
        diff = g.net_close - kid_net
        if abs(diff) > TOL:
            issues.append(Issue("warning", "GROUP_MISMATCH",
                                f"'{g.name}' shows {side(g.net_close)} but the rows under it add up to {side(kid_net)} "
                                f"(difference {fmt(abs(diff))}).", g.source_row))
        if tb.meta.has_opening:
            kid_open = sum((k.net_open for k in kids), ZERO)
            odiff = g.net_open - kid_open
            if abs(odiff) > TOL:
                issues.append(Issue("warning", "GROUP_MISMATCH_OPENING",
                                    f"'{g.name}' opens at {side(g.net_open)} but the rows under it open at {side(kid_open)} "
                                    f"(difference {fmt(abs(odiff))}).", g.source_row))

    # 3b. Each ledger's closing balance must equal opening + debits - credits.
    if tb.meta.has_opening and tb.meta.has_movement:
        for r in tb.ledgers():
            expected = r.net_open + r.debit - r.credit
            if abs(expected - r.net_close) > TOL:
                issues.append(Issue("warning", "LEDGER_ROLL_FORWARD",
                                    f"'{r.name}': opening {side(r.net_open)} + debit {fmt(r.debit)} - credit {fmt(r.credit)} "
                                    f"= {side(expected)}, but the closing balance is {side(r.net_close)} "
                                    f"(difference {fmt(abs(r.net_close - expected))}). Closing balance differs from opening + movement; an adjustment may have been typed over the exported figure.",
                                    r.source_row))

    # 4. A ledger with both closing debit and credit.
    for r in tb.ledgers():
        if r.close_dr and r.close_cr:
            issues.append(Issue("warning", "BOTH_SIDES", f"'{r.name}' has both a closing debit and a closing credit.", r.source_row))

    # 5. The same party under two names.
    by_parent = defaultdict(lambda: defaultdict(list))
    for r in tb.ledgers():
        by_parent[r.parent][normalize_party(r.name)].append(r)
    for parent, groups in by_parent.items():
        for key, rs in groups.items():
            if key and len(rs) > 1:
                names = "; ".join(f"'{x.name}' (row {x.source_row})" for x in rs)
                issues.append(Issue("info", "POSSIBLE_DUPLICATE", f"Possibly the same party: {names}.", rs[0].source_row))

    # 6. Party detail available?
    for name, has in tb.party_detail().items():
        if not has:
            issues.append(Issue("info", "NO_PARTY_DETAIL",
                                f"'{name}' is only a group total in this file; party-wise annexures need a separate party list."))
    return issues
