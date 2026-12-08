"""Decides which note line each trial balance ledger belongs to.

Precedence: your choice for this client  >  a choice you made earlier for a ledger with the same name  >  the
default rules in fsgen/rules/schedule3.json. A ledger can go to one line when its balance is a debit and another
when it is a credit (debtors with a credit balance become advances from customers); this is decided for each
year separately."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .model import ZERO, TBRow, TrialBalance
from .readers.common import norm

RULES_FILE = Path(__file__).parent / "rules" / "schedule3.json"


@lru_cache(maxsize=1)
def load_rules() -> dict:
    return json.loads(RULES_FILE.read_text(encoding="utf-8"))


def leaf_key(row: TBRow) -> str:
    return " / ".join(row.path)


@dataclass
class MapEntry:
    row: TBRow
    key: str
    debit: Optional[str]    # line used when the balance is a debit
    credit: Optional[str]   # line used when the balance is a credit
    source: str             # "client" | "memory" | "rule" | "none"
    rule: Optional[int] = None

    @property
    def has_balance(self) -> bool:
        return abs(self.row.net_close) > 0.005 or abs(self.row.net_open) > 0.005


def _t(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def _matches(match: dict, path: tuple, name: str, group_line: bool) -> bool:
    ancestors = [_t(p) for p in (path[:-1] + ((path[-1],) if group_line else ()))]
    for kind, pattern in match.items():
        if kind == "top":
            ok = re.search(pattern, _t(path[0]))
        elif kind == "group":
            ok = any(re.search(pattern, a) for a in ancestors)
        elif kind == "name":
            ok = re.search(pattern, _t(name))
        else:
            ok = False
        if not ok:
            return False
    return True


def _valid(choice: Optional[dict], targets: dict) -> Optional[dict]:
    if not isinstance(choice, dict):
        return None
    d, c = choice.get("debit"), choice.get("credit")
    if (d is not None and d not in targets) or (c is not None and c not in targets):
        return None
    return {"debit": d, "credit": c}


def resolve(tb: TrialBalance, overrides: Optional[dict] = None, memory: Optional[dict] = None) -> list:
    rules = load_rules()
    targets = rules["targets"]
    overrides, memory = overrides or {}, memory or {}
    out = []
    for row in tb.leaves():
        key = leaf_key(row)
        choice = _valid(overrides.get(key), targets)
        if choice:
            out.append(MapEntry(row, key, choice["debit"], choice["credit"], "client"))
            continue
        choice = _valid(memory.get(norm(row.name)), targets)
        if choice:
            out.append(MapEntry(row, key, choice["debit"], choice["credit"], "memory"))
            continue
        group_line = row.is_group and not row.children
        for i, r in enumerate(rules["rules"]):
            if _matches(r["match"], row.path, row.name, group_line):
                out.append(MapEntry(row, key, r["debit"], r["credit"], "rule", i))
                break
        else:
            out.append(MapEntry(row, key, None, None, "none"))
    return out
