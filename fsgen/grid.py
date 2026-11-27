"""Loads a spreadsheet/CSV into a plain grid of cells (value + bold + indent), so readers
do not care which file type they came from."""
from __future__ import annotations

import csv
import warnings
from dataclasses import dataclass, field
from pathlib import Path


class UnsupportedFile(Exception):
    pass


@dataclass(frozen=True)
class Cell:
    value: object = None
    bold: bool = False
    depth: int = 0  # leading spaces + 2 * alignment indent


@dataclass
class Grid:
    name: str
    rows: list = field(default_factory=list)  # list[list[Cell]], row 0 = source row 1

    @property
    def nrows(self):
        return len(self.rows)

    def cell(self, r: int, c: int) -> Cell:
        if 0 <= r < len(self.rows) and 0 <= c < len(self.rows[r]):
            return self.rows[r][c]
        return Cell()

    def text(self, r: int, c: int) -> str:
        v = self.cell(r, c).value
        return "" if v is None else str(v).strip()


def _mk_cell(value, bold=False, indent=0):
    lead = 0
    if isinstance(value, str):
        lead = len(value) - len(value.lstrip(" "))
        value = value.strip()
        if value == "":
            value = None
    return Cell(value=value, bold=bool(bold), depth=lead + 2 * int(indent or 0))


def load_xlsx(path: Path) -> list:
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # openpyxl complains about unusual headers/footers
        wb = openpyxl.load_workbook(path, data_only=True)
    grids = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        rows = []
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=ws.max_column):
            cells = []
            for c in row:
                bold = bool(c.font and c.font.b)
                indent = c.alignment.indent if c.alignment else 0
                cells.append(_mk_cell(c.value, bold, indent))
            rows.append(cells)
        grids.append(Grid(ws.title, rows))
    return grids


def load_csv(path: Path) -> list:
    rows = []
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        for rec in csv.reader(fh):
            rows.append([_mk_cell(v) for v in rec])
    return [Grid(path.stem, rows)]


def load_grids(path) -> list:
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        return load_xlsx(path)
    if ext == ".csv":
        return load_csv(path)
    if ext == ".xls":
        raise UnsupportedFile("Legacy .xls is not supported yet. Re-save the file as .xlsx and try again.")
    raise UnsupportedFile(f"Unsupported file type: {ext or 'no extension'}")
