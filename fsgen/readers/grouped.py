"""Two-row headers: group labels (Opening Balance, optionally Transactions, Closing Balance) above Debit / Credit.
Indentation in these exports is not reliable, so groups are worked out from the amounts."""
from __future__ import annotations

import re

from ..grid import Grid
from ..model import ZERO, Issue, TBMeta, TBRow, Totals, TrialBalance
from .base import Reader, Score
from .common import (assign_hierarchy_by_sums, extract_meta, find_period, find_total_row, is_total_label, norm,
                     to_decimal)

_KINDS = (
    ("open", re.compile(r"^opening(bal(ance)?)?$")),
    ("move", re.compile(r"^(transactions?|periodtransactions|movement|duringtheperiod)$")),
    ("close", re.compile(r"^closing(bal(ance)?)?$")),
)
_KEY = {("open", "dr"): "open_dr", ("open", "cr"): "open_cr", ("close", "dr"): "close_dr", ("close", "cr"): "close_cr",
        ("move", "dr"): "debit", ("move", "cr"): "credit"}


def _kind(value):
    n = norm(value)
    for name, pat in _KINDS:
        if pat.match(n):
            return name
    return None


class GroupedHeaderReader(Reader):
    name = "grouped_headers"
    label = "Opening and closing balances under two-row headers"

    def _locate(self, grid: Grid):
        """(sub-header row, {column key: column}, label row) or None."""
        for r in range(min(grid.nrows, 40)):
            labels = {c: k for c in range(len(grid.rows[r])) if (k := _kind(grid.cell(r, c).value))}
            if not {"open", "close"} <= set(labels.values()):
                continue
            for rr in range(r + 1, min(r + 4, grid.nrows)):
                subs = [(c, norm(grid.cell(rr, c).value)) for c in range(len(grid.rows[rr]))
                        if norm(grid.cell(rr, c).value) in ("debit", "dr", "credit", "cr")]
                if len(subs) < 4:
                    continue
                mapping = {}
                for c, txt in subs:
                    left = max((lc for lc in labels if lc <= c), default=None)  # a merged label sits in its left cell
                    if left is not None:
                        mapping.setdefault(_KEY[(labels[left], "dr" if txt in ("debit", "dr") else "cr")], c)
                if {"open_dr", "open_cr", "close_dr", "close_cr"} <= set(mapping):
                    return rr, mapping, r
        return None

    def _name_col(self, grid: Grid, label_row: int, sub_row: int) -> int:
        for rr in range(max(0, label_row - 3), sub_row + 1):
            for c in range(len(grid.rows[rr])):
                if norm(grid.cell(rr, c).value) == "particulars":
                    return c
        return 0

    def score(self, grid: Grid) -> Score:
        loc = self._locate(grid)
        if not loc:
            return Score(0.0, ["no Opening / Closing Balance headings over Debit and Credit columns"])
        sub, cols, lab = loc
        nc = self._name_col(grid, lab, sub)
        v = 0.5 + 0.08 * len(cols)
        reasons = [f"Opening and Closing Balance headings on row {lab + 1}, Debit/Credit on row {sub + 1}"]
        if find_total_row(grid, sub + 1, nc) is not None:
            v += 0.1
            reasons.append("grand total row found")
        if find_period(grid, lab):
            v += 0.05
            reasons.append("period found in the title")
        if any(grid.cell(rr, nc).bold for rr in range(sub + 1, grid.nrows) if grid.text(rr, nc)):
            v += 0.03
            reasons.append("main groups shown in bold")
        return Score(min(v, 1.0), reasons)

    def read(self, grid: Grid) -> TrialBalance:
        sub, cols, lab = self._locate(grid)
        nc = self._name_col(grid, lab, sub)
        rows, warnings, totals = [], [], None

        def amount(r, key):
            c = cols.get(key)
            if c is None:
                return ZERO
            raw = grid.cell(r, c).value
            d = to_decimal(raw)
            if d is None and raw not in (None, ""):
                warnings.append(Issue("warning", "NON_NUMERIC", f"Row {r + 1}: '{raw}' is not a number; treated as 0", r + 1))
            return d or ZERO

        for r in range(sub + 1, grid.nrows):
            name = grid.text(r, nc)
            if not name:
                continue
            if is_total_label(name):
                totals = Totals(**{k: to_decimal(grid.cell(r, c).value) for k, c in cols.items()})
                break
            cell = grid.cell(r, nc)
            rows.append(TBRow(index=len(rows), source_row=r + 1, name=name, depth=cell.depth, bold=cell.bold,
                              **{k: amount(r, k) for k in cols}))

        assign_hierarchy_by_sums(rows)
        has_move = "debit" in cols and "credit" in cols
        meta = TBMeta(source_format=self.name, sheet_name=grid.name, has_opening=True, has_movement=has_move)
        extract_meta(grid, lab, meta)
        if not has_move:
            warnings.append(Issue("info", "MOVEMENT_FROM_BALANCES",
                                  "This file has opening and closing balances but no period debit/credit totals; "
                                  "each ledger's movement is worked out as closing minus opening."))
        if not meta.period_end:
            warnings.append(Issue("info", "PERIOD_MISSING", "The file does not state the period; the financial year must be entered."))
        if any(r.parent is None and not r.is_group and not r.bold for r in rows):
            lone = [r.name for r in rows if r.parent is None and not r.is_group and not r.bold]
            warnings.append(Issue("info", "STANDALONE_LINES",
                                  "Lines outside every group: " + ", ".join(lone) + ". They are kept as top-level lines."))
        return TrialBalance(rows, meta, totals, warnings).finalize()
