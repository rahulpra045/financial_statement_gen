"""Standard data model. Every reader converts its source file into these classes,
so the rest of the app never depends on the original Tally export layout."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

ZERO = Decimal("0")


@dataclass
class Issue:
    severity: str  # "error" | "warning" | "info"
    code: str
    message: str
    source_row: Optional[int] = None


@dataclass
class Totals:
    open_dr: Optional[Decimal] = None
    open_cr: Optional[Decimal] = None
    debit: Optional[Decimal] = None
    credit: Optional[Decimal] = None
    close_dr: Optional[Decimal] = None
    close_cr: Optional[Decimal] = None


@dataclass
class TBRow:
    index: int
    source_row: int  # 1-based row number in the source sheet
    name: str
    depth: int = 0  # indent units seen in the source (spaces + 2 * alignment indent)
    bold: bool = False
    level: int = 0  # 0 = primary group
    is_group: bool = False
    parent: Optional[int] = None
    path: tuple = ()
    open_dr: Decimal = ZERO
    open_cr: Decimal = ZERO
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    close_dr: Decimal = ZERO
    close_cr: Decimal = ZERO
    children: list = field(default_factory=list)

    @property
    def net_close(self) -> Decimal:
        """Closing balance, debit positive."""
        return self.close_dr - self.close_cr

    @property
    def net_open(self) -> Decimal:
        return self.open_dr - self.open_cr

    @property
    def net_change(self) -> Decimal:
        """Closing minus opening (debit positive): the year's net movement, even if the file has no movement columns."""
        return self.net_close - self.net_open


@dataclass
class TBMeta:
    company: Optional[str] = None
    address: list = field(default_factory=list)
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    source_format: str = ""
    source_file: str = ""
    sheet_name: str = ""
    has_opening: bool = False  # opening balances present
    has_movement: bool = False  # period debit/credit present


@dataclass
class TrialBalance:
    rows: list
    meta: TBMeta
    stated_totals: Optional[Totals] = None
    warnings: list = field(default_factory=list)

    def finalize(self) -> "TrialBalance":
        for r in self.rows:
            r.children = []
        for r in self.rows:
            if r.parent is not None:
                self.rows[r.parent].children.append(r.index)
        return self

    def leaves(self) -> list:
        """Postable units: rows without children (ledgers, plus groups shown without ledgers)."""
        return [r for r in self.rows if not r.children]

    def ledgers(self) -> list:
        return [r for r in self.rows if not r.is_group]

    def top_groups(self) -> list:
        return [r for r in self.rows if r.level == 0]

    def children_of(self, row: TBRow) -> list:
        return [self.rows[i] for i in row.children]

    def party_detail(self) -> dict:
        """Does the file list individual debtors / creditors, or only the group total?"""
        out = {}
        for r in self.rows:
            key = "".join(ch for ch in r.name.lower() if ch.isalnum())
            if key in ("sundrydebtors", "sundrycreditors"):
                out[r.name.strip()] = bool(r.children)
        return out

    def to_dict(self) -> dict:
        def f(x):
            return float(x) if x is not None else None

        return {
            "meta": {
                "company": self.meta.company,
                "address": self.meta.address,
                "period_start": str(self.meta.period_start) if self.meta.period_start else None,
                "period_end": str(self.meta.period_end) if self.meta.period_end else None,
                "source_format": self.meta.source_format,
                "sheet_name": self.meta.sheet_name,
                "has_opening": self.meta.has_opening,
                "has_movement": self.meta.has_movement,
                "party_detail": self.party_detail(),
            },
            "rows": [
                {
                    "source_row": r.source_row,
                    "name": r.name,
                    "level": r.level,
                    "is_group": r.is_group,
                    "path": list(r.path),
                    "open_dr": f(r.open_dr), "open_cr": f(r.open_cr),
                    "debit": f(r.debit), "credit": f(r.credit),
                    "close_dr": f(r.close_dr), "close_cr": f(r.close_cr),
                }
                for r in self.rows
            ],
        }
