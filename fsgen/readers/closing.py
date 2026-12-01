"""Closing-balance export: Particulars | Debit | Credit, groups in bold, ledgers indented."""
from __future__ import annotations

from ..grid import Grid
from ..model import ZERO, Issue, TBMeta, TBRow, Totals, TrialBalance
from .base import Reader, Score
from .common import (assign_hierarchy, extract_meta, find_period, find_total_row, has_opening_label, is_total_label,
                     match_headers, norm, to_decimal)
from .detailed import col_letter


class ClosingBalanceReader(Reader):
    name = "closing_balance"
    label = "Closing-balance export (particulars, debit, credit)"

    def _locate(self, grid: Grid):
        for r in range(min(grid.nrows, 40)):
            cols = match_headers(grid, r)
            if "debit" in cols and "credit" in cols and not any(
                    k in cols for k in ("open_dr", "open_cr", "close_dr", "close_cr")):
                if has_opening_label(grid, r):  # Opening/Closing groups over Debit/Credit: another layout
                    continue
                return r, cols
        return None

    def _name_col(self, grid: Grid, r: int) -> int:
        for rr in range(max(0, r - 4), r + 1):
            for c in range(len(grid.rows[rr])):
                if norm(grid.cell(rr, c).value) == "particulars":
                    return c
        return 0

    def score(self, grid: Grid) -> Score:
        loc = self._locate(grid)
        if not loc:
            return Score(0.0, ["no header row with Debit and Credit columns only"])
        r, cols = loc
        nc = self._name_col(grid, r)
        v, reasons = 0.5, [f"Debit/Credit header on row {r + 1}"]
        if any("closingbalance" in norm(grid.cell(rr, c).value)
               for rr in range(max(0, r - 4), r + 1) for c in range(len(grid.rows[rr]))):
            v += 0.15
            reasons.append("'Closing Balance' heading found")
        if any(norm(grid.cell(rr, c).value) == "particulars"
               for rr in range(max(0, r - 4), r + 1) for c in range(len(grid.rows[rr]))):
            v += 0.1
        if find_period(grid, r):
            v += 0.1
            reasons.append("period found in the title")
        if find_total_row(grid, r + 1, nc) is not None:
            v += 0.1
            reasons.append("grand total row found")
        if any(grid.cell(rr, nc).bold for rr in range(r + 1, grid.nrows) if grid.text(rr, nc)):
            v += 0.05
            reasons.append("groups shown in bold")
        return Score(min(v, 1.0), reasons)

    def read(self, grid: Grid) -> TrialBalance:
        r0, cols = self._locate(grid)
        nc = self._name_col(grid, r0)
        mapped = set(cols.values()) | {nc}
        rows, warnings, totals = [], [], None
        dr_c, cr_c = cols["debit"], cols["credit"]

        for r in range(r0 + 1, grid.nrows):
            name = grid.text(r, nc)
            if not name:
                continue
            dr = to_decimal(grid.cell(r, dr_c).value) or ZERO
            cr = to_decimal(grid.cell(r, cr_c).value) or ZERO
            if is_total_label(name):
                totals = Totals(close_dr=dr, close_cr=cr)
                break
            cell = grid.cell(r, nc)
            rows.append(TBRow(index=len(rows), source_row=r + 1, name=name, depth=cell.depth,
                              bold=cell.bold, close_dr=dr, close_cr=cr))
            # A second ledger typed into the spare columns of the same row (name, amount).
            row_cells = grid.rows[r]
            for c in range(len(row_cells)):
                if c in mapped:
                    continue
                label = grid.cell(r, c).value
                amount = to_decimal(grid.cell(r, c + 1).value)
                if isinstance(label, str) and amount is not None and to_decimal(label) is None:
                    side_dr = dr if dr or not cr else ZERO
                    side = "debit" if (dr or not cr) else "credit"
                    rows.append(TBRow(index=len(rows), source_row=r + 1, name=str(label).strip(),
                                      depth=cell.depth, bold=False,
                                      close_dr=amount if side == "debit" else ZERO,
                                      close_cr=amount if side == "credit" else ZERO))
                    warnings.append(Issue(
                        "warning", "STRAY_LEDGER",
                        f"Row {r + 1}: '{str(label).strip()}' ({amount:,.2f}) was typed beside '{name}' in column {col_letter(c)}; "
                        f"read as a separate {side} ledger in the same group. Please confirm.", r + 1))

        assign_hierarchy(rows, indent_reliable=False)
        meta = TBMeta(source_format=self.name, sheet_name=grid.name, has_opening=False, has_movement=False)
        extract_meta(grid, r0, meta)
        warnings.append(Issue("info", "NO_OPENING_OR_MOVEMENT",
                              "This format has closing balances only: cash flow and opening-based figures need prior-year inputs."))
        if not meta.period_end:
            warnings.append(Issue("info", "PERIOD_MISSING", "The file does not state the period; the financial year must be entered."))
        return TrialBalance(rows, meta, totals, warnings).finalize()
