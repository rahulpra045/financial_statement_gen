"""Chooses the right reader (and sheet) for a file by scoring every reader on every sheet."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .grid import Grid, load_grids
from .model import TrialBalance
from .readers import READERS, get_reader
from .readers.base import Reader, Score
from .readers.common import norm

MIN_SCORE = 0.6


class NoReaderMatched(Exception):
    def __init__(self, message, candidates):
        super().__init__(message)
        self.candidates = candidates


@dataclass
class Candidate:
    reader: Reader
    grid: Grid
    score: Score


@dataclass
class Detection:
    candidates: list = field(default_factory=list)  # best first
    best: Optional[Candidate] = None
    ambiguous: bool = False
    sheet_names: list = field(default_factory=list)  # workbook order


def detect(path, min_score: float = MIN_SCORE, sheet: Optional[str] = None,
           reader: Optional[str] = None) -> Detection:
    grids = load_grids(path)
    if sheet:
        grids = [g for g in grids if g.name == sheet]
    readers = [get_reader(reader)] if reader else READERS
    cands = []
    for g in grids:
        for rd in readers:
            sc = rd.score(g)
            if sc.value > 0 and any(k in norm(g.name) for k in ("trial", "trail", "tb")):
                sc = Score(min(sc.value + 0.02, 1.0), sc.reasons + ["sheet name looks like a trial balance"])
            cands.append(Candidate(rd, g, sc))
    cands.sort(key=lambda c: (c.score.value, c.grid.nrows), reverse=True)
    det = Detection(candidates=cands, sheet_names=[g.name for g in grids])
    if cands and cands[0].score.value >= min_score:
        det.best = cands[0]
        rivals = [c for c in cands[1:] if c.score.value >= min_score
                  and (c.grid is not cands[0].grid) and cands[0].score.value - c.score.value < 0.05]
        det.ambiguous = bool(rivals)
    return det


def read_trial_balance(path, sheet: Optional[str] = None, reader: Optional[str] = None,
                       min_score: float = MIN_SCORE) -> TrialBalance:
    det = detect(path, min_score, sheet, reader)
    if not det.best:
        raise NoReaderMatched("No trial balance layout was recognised in this file.", det.candidates)
    c = det.best
    tb = c.reader.read(c.grid)
    tb.meta.source_file = Path(path).name
    return tb
