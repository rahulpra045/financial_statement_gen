from __future__ import annotations

from dataclasses import dataclass, field

from ..grid import Grid
from ..model import TrialBalance


@dataclass
class Score:
    value: float
    reasons: list = field(default_factory=list)


class Reader:
    """One subclass per trial-balance layout.

    score(grid)  -> how confident this reader is that the sheet is its layout (0..1)
    read(grid)   -> convert the sheet into the standard TrialBalance model
    """

    name = ""
    label = ""

    def score(self, grid: Grid) -> Score:  # pragma: no cover - interface
        raise NotImplementedError

    def read(self, grid: Grid) -> TrialBalance:  # pragma: no cover - interface
        raise NotImplementedError
