"""Detailed Tally export: Opening Dr/Cr, Debit, Credit, Closing Dr/Cr, hierarchy shown by indentation."""
from __future__ import annotations

from ..grid import Grid
from ..model import ZERO, Issue, TBMeta, TBRow, Totals, TrialBalance
from .base import Reader, Score
from .common import (assign_hierarchy, extract_meta, find_name_col, find_total_row,
                     is_total_label, match_headers, to_decimal)


def col_letter(c: int) -> str:
    s, c = "", c + 1
    while c:
        c, rem = divmod(c - 1, 26)
        s = chr(65 + rem) + s
    return s


class DetailedMovementReader(Reader):
    name = "detailed_movement"
    label = "Detailed export (opening, debit, credit, closing)"

    def _locate(self, grid: Grid):
        for r in range(min(grid.nrows, 40)):
            cols = match_headers(grid, r)
            if ("debit" in cols and "credit" in cols
                    and ("close_dr" in cols or "close_cr" in cols)
                    and ("open_dr" in cols or "open_cr" in cols)):
                return r, cols
        return None

    def score(self, grid: Grid) -> Score:
        loc = self._locate(grid)
        if not loc:
            return Score(0.0, ["no header row with opening, debit, credit and closing columns"])
        r, cols = loc
        name_col = find_name_col(grid, r)
        v = 0.5 + 0.05 * len(cols)
        reasons = [f"header on row {r + 1} with {len(cols)} of 6 amount columns"]
        total = find_total_row(grid, r + 1, name_col)
        if total is not None:
            v += 0.1
            reasons.append(f"total row found on row {total + 1}")
        data = [rr for rr in range(r + 1, grid.nrows) if grid.text(rr, name_col)]
        if len(data) >= 3:
            v += 0.05
        if any(grid.cell(rr, name_col).depth > 0 for rr in data):
            v += 0.05
            reasons.append("hierarchy shown by indentation")
        return Score(min(v, 1.0), reasons)

    def read(self, grid: Grid) -> TrialBalance:
        r0, cols = self._locate(grid)
        name_col = find_name_col(grid, r0)
        mapped = set(cols.values()) | {name_col}
        rows, warnings, totals = [], [], None

        def amt(r, key):
            c = cols.get(key)
            if c is None:
                return ZERO
            raw = grid.cell(r, c).value
            d = to_decimal(raw)
            if d is None:
                if raw not in (None, ""):
                    warnings.append(Issue("warning", "NON_NUMERIC",
                                          f"Row {r + 1}: '{raw}' in column {col_letter(c)} is not a number; treated as 0", r + 1))
                return ZERO
            return d

        for r in range(r0 + 1, grid.nrows):
            name = grid.text(r, name_col)
            if not name:
                continue
            if is_total_label(name):
                totals = Totals(**{k: (to_decimal(grid.cell(r, c).value)) for k, c in cols.items()})
                break
            for c in range(len(grid.rows[r])):
                if c not in mapped and to_decimal(grid.cell(r, c).value) is not None:
                    warnings.append(Issue("warning", "STRAY_VALUE",
                                          f"Row {r + 1} ('{name}'): unexpected value {grid.cell(r, c).value} in column {col_letter(c)}; ignored", r + 1))
            cell = grid.cell(r, name_col)
            rows.append(TBRow(
                index=len(rows), source_row=r + 1, name=name, depth=cell.depth, bold=cell.bold,
                open_dr=amt(r, "open_dr"), open_cr=amt(r, "open_cr"),
                debit=amt(r, "debit"), credit=amt(r, "credit"),
                close_dr=amt(r, "close_dr"), close_cr=amt(r, "close_cr"),
            ))

        repaired = assign_hierarchy(rows, indent_reliable=True)
        by_parent = {}
        for i in repaired:
            by_parent.setdefault(rows[i].parent, []).append(rows[i])
        for parent, rs in by_parent.items():
            where = f"'{rows[parent].name}'" if parent is not None else "the top level"
            warnings.append(Issue("info", "INDENT_INFERRED",
                                  f"{len(rs)} rows with no indentation (from row {rs[0].source_row}, '{rs[0].name}') "
                                  f"were placed under {where}.", rs[0].source_row))
        meta = TBMeta(source_format=self.name, sheet_name=grid.name, has_opening=True, has_movement=True)
        extract_meta(grid, r0, meta)
        if not meta.period_end:
            warnings.append(Issue("info", "PERIOD_MISSING",
                                  "The file does not state the period; the financial year must be entered."))
        return TrialBalance(rows, meta, totals, warnings).finalize()
