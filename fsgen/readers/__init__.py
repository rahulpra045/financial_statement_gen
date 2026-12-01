from .base import Reader, Score
from .closing import ClosingBalanceReader
from .detailed import DetailedMovementReader
from .grouped import GroupedHeaderReader

# Add new format readers here. Order does not matter: the best score wins.
READERS = [DetailedMovementReader(), GroupedHeaderReader(), ClosingBalanceReader()]


def get_reader(name: str) -> Reader:
    for r in READERS:
        if r.name == name:
            return r
    raise KeyError(f"Unknown reader: {name}. Available: {[r.name for r in READERS]}")
