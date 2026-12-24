"""Hold-time model: assumption-driven estimates, NOT measurements (see docs/SPEC.md)."""

from __future__ import annotations

from dataclasses import dataclass

from .classify import Operation
from .snapshot import Snapshot, Table

MB = 1_000_000


@dataclass(frozen=True)
class Rate:
    """Throughput in MB/s: `fast` gives the low time, `slow` the high time."""

    fast: float
    likely: float
    slow: float

    def __post_init__(self) -> None:
        if not 0 < self.slow <= self.likely <= self.fast:
            raise ValueError("rate needs 0 < slow <= likely <= fast")


@dataclass(frozen=True)
class Assumptions:
    """fast/likely calibrated on one small VM (D17); slow is still an unmeasured guess."""

    scan: Rate = Rate(4000, 1700, 50)  # sequential read + per-row check
    rewrite: Rate = Rate(250, 150, 10)  # heap copy under ACCESS EXCLUSIVE
    index_build: Rate = Rate(800, 350, 6)  # heap bytes read per second during a build
    index_rebuild: Rate = Rate(300, 150, 5)  # existing index bytes rebuilt after a rewrite
    metadata: tuple[float, float, float] = (0.0001, 0.005, 0.05)  # seconds
    concurrent_factor: float = 2.0  # CONCURRENTLY does extra passes

    def __post_init__(self) -> None:
        if self.concurrent_factor < 1 or not 0 <= self.metadata[0] <= self.metadata[1]:
            raise ValueError("bad assumptions")
        if self.metadata[1] > self.metadata[2]:
            raise ValueError("bad assumptions")


@dataclass(frozen=True)
class Estimate:
    low: float
    likely: float
    high: float
    basis: str  # metadata | scan | index_build | rewrite


@dataclass(frozen=True)
class OperationEstimate:
    operation: Operation
    estimate: Estimate | None  # None: no estimate possible
    notes: tuple[str, ...] = ()


def _secs(nbytes: int, rate: Rate) -> tuple[float, float, float]:
    return nbytes / MB / rate.fast, nbytes / MB / rate.likely, nbytes / MB / rate.slow


def _add(*xs: tuple[float, float, float]) -> tuple[float, float, float]:
    return (sum(x[0] for x in xs), sum(x[1] for x in xs), sum(x[2] for x in xs))


_INDEX_BUILDS = {
    "CREATE_INDEX",
    "CREATE_INDEX_CONCURRENTLY",
    "REINDEX",
    "REINDEX_CONCURRENTLY",
    "ADD_UNIQUE",
    "ADD_PRIMARY_KEY",
    "ADD_EXCLUDE",
}


def _index_bytes(t: Table) -> int:
    return sum(i.bytes for i in t.indexes)


def estimate_operation(op: Operation, table: Table | None, a: Assumptions) -> OperationEstimate:
    """Estimated seconds the operation's lock is held. Monotonic in table size."""
    if op.lock is None:
        return OperationEstimate(op, None, ("takes no table lock",))
    notes: list[str] = []
    heavy = op.rewrites_table is not False or op.scans_table
    # Unknown rewrite (None) is costed as a rewrite (pessimistic, D4).
    if op.rewrites_table is None:
        notes.append("rewrite unknown from SQL; costed as a rewrite")
    if not heavy:
        lo, mid, hi = a.metadata
        return OperationEstimate(op, Estimate(lo, mid, hi, "metadata"), tuple(notes))
    if table is None:
        return OperationEstimate(op, None, (*notes, "table not in snapshot; no estimate"))
    if op.rewrites_table is not False:
        basis = "rewrite"
        r = _add(_secs(table.bytes, a.rewrite), _secs(_index_bytes(table), a.index_rebuild))
    elif op.kind in _INDEX_BUILDS:
        basis = "index_build"
        r = _secs(table.bytes, a.index_build)
    else:
        basis = "scan"
        r = _secs(table.bytes, a.scan)
    if op.kind.endswith("CONCURRENTLY"):
        r = (r[0] * a.concurrent_factor, r[1] * a.concurrent_factor, r[2] * a.concurrent_factor)
        notes.append("CONCURRENTLY: does not block writes; duration is elapsed time")
    lo, mid, hi = a.metadata
    return OperationEstimate(op, Estimate(lo + r[0], mid + r[1], hi + r[2], basis), tuple(notes))


def estimate_all(
    ops: list[Operation], snapshot: Snapshot, assumptions: Assumptions | None = None
) -> list[OperationEstimate]:
    a = assumptions or Assumptions()
    return [estimate_operation(op, snapshot.get(op.table), a) for op in ops]
