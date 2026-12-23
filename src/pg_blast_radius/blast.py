"""Blast-radius model: assumption-driven ranges, NOT measurements (see docs/SPEC.md)."""

from __future__ import annotations

from dataclasses import dataclass

from .classify import Operation
from .holdtime import Estimate, OperationEstimate
from .locks import LockMode
from .snapshot import normalize_name
from .traffic import TableTraffic, Traffic


@dataclass(frozen=True)
class BlastAssumptions:
    """Defaults are guesses; `long_txn_s`, `lock_timeout_s`, `max_connections` are user input."""

    default_query_s: float = 0.05  # typical query duration when the traffic file gives none
    long_txn_multiplier: float = 10.0  # high-case wait = this x the longest typical blocked query
    long_txn_s: float | None = None  # a known long-running transaction; raises the high-case wait
    lock_timeout_s: float | None = None  # caps the time spent waiting for the lock
    max_connections: int | None = None  # pool/server limit, for the exhaustion flag

    def __post_init__(self) -> None:
        if self.default_query_s < 0 or self.long_txn_multiplier < 1:
            raise ValueError("bad assumptions")
        if self.long_txn_s is not None and self.long_txn_s < 0:
            raise ValueError("long_txn_s must be >= 0")
        if self.lock_timeout_s is not None and self.lock_timeout_s <= 0:
            raise ValueError("lock_timeout_s must be > 0")
        if self.max_connections is not None and self.max_connections < 1:
            raise ValueError("max_connections must be >= 1")


@dataclass(frozen=True)
class Range:
    low: float
    likely: float
    high: float

    def scale(self, k: float) -> Range:
        return Range(self.low * k, self.likely * k, self.high * k)


_ZERO = Range(0, 0, 0)


@dataclass(frozen=True)
class ClassBlast:
    name: str
    kind: str
    queries: Range  # queries queued behind the lock


@dataclass(frozen=True)
class Blast:
    lock: LockMode
    blocks_reads: bool
    blocks_writes: bool
    wait: Range  # seconds the lock request waits behind running queries (pile-up phase)
    blocked_seconds: Range  # wait + hold: window in which conflicting queries queue
    reads_blocked: Range  # queries queued
    writes_blocked: Range
    queued: Range  # reads + writes, assumed to each hold one connection
    classes: tuple[ClassBlast, ...] = ()
    pool_risk: tuple[bool, bool, bool] | None = None  # low/likely/high queued >= max_connections
    may_time_out: bool = False  # high-case wait exceeds lock_timeout_s


@dataclass(frozen=True)
class OperationBlast:
    operation: Operation
    table: str  # normalised; the table whose lock this entry describes
    lock: LockMode
    blast: Blast | None
    notes: tuple[str, ...] = ()


def blast_for_lock(lock: LockMode, hold: Estimate, tr: TableTraffic, a: BlastAssumptions) -> Blast:
    """Queued-query ranges for one lock on one table. Monotonic in qps and hold time."""
    br, bw = lock.blocks_reads, lock.blocks_writes
    if not (br or bw):
        return Blast(lock, br, bw, _ZERO, _ZERO, _ZERO, _ZERO, _ZERO)
    # While the request waits, later queries that conflict with ITS mode queue behind it, so the
    # waiters are the classes the lock blocks, and the wait is the longest of those running.
    durs = [
        c.duration_ms / 1000
        for c in tr.classes
        if c.duration_ms is not None and (br if c.kind == "read" else bw)
    ]
    typical = max(durs, default=a.default_query_s)
    high_wait = max(typical * a.long_txn_multiplier, a.long_txn_s or 0.0)
    cap = a.lock_timeout_s
    wait = Range(0, typical, high_wait)
    if cap is not None:
        wait = Range(0, min(typical, cap), min(high_wait, cap))
    blocked = Range(wait.low + hold.low, wait.likely + hold.likely, wait.high + hold.high)
    rq, wq = (tr.reads_qps if br else 0.0), (tr.writes_qps if bw else 0.0)
    reads, writes = blocked.scale(rq), blocked.scale(wq)
    queued = Range(reads.low + writes.low, reads.likely + writes.likely, reads.high + writes.high)
    classes = tuple(
        ClassBlast(c.name, c.kind, blocked.scale(c.qps))
        for c in tr.classes
        if (br if c.kind == "read" else bw)
    )
    m = a.max_connections
    risk = None if m is None else (queued.low >= m, queued.likely >= m, queued.high >= m)
    timeout = cap is not None and high_wait > cap
    return Blast(lock, br, bw, wait, blocked, reads, writes, queued, classes, risk, timeout)


def blast_radius(
    estimates: list[OperationEstimate], traffic: Traffic, a: BlastAssumptions | None = None
) -> list[OperationBlast]:
    """One entry per lock taken (the main table, plus extra locks such as an FK's referenced table).

    Operations that take no lock produce no entry.
    """
    a = a or BlastAssumptions()
    out: list[OperationBlast] = []
    for e in estimates:
        op = e.operation
        if op.lock is None or op.table is None:
            continue
        for table, lock in ((op.table, op.lock), *op.extra_locks):
            name = normalize_name(table)
            tr = traffic.get(name)
            if e.estimate is None:
                out.append(OperationBlast(op, name, lock, None, ("no hold estimate",)))
            elif tr is None:
                out.append(OperationBlast(op, name, lock, None, ("table not in traffic snapshot",)))
            else:
                out.append(OperationBlast(op, name, lock, blast_for_lock(lock, e.estimate, tr, a)))
    return out


_LT = (
    "SET lock_timeout = '2s' before the statement and retry on failure, so it cannot queue traffic"
)


def suggestions(op: Operation) -> tuple[str, ...]:
    """Safer rewrites the classifier already knows. Suggestions only: not verified."""
    if op.lock is None or not (op.blocks_reads or op.blocks_writes):
        return ()
    k = op.kind
    out: list[str] = []
    if k == "CREATE_INDEX":
        out.append("CREATE INDEX CONCURRENTLY (cannot run inside a transaction block)")
    elif k == "DROP_INDEX":
        out.append("DROP INDEX CONCURRENTLY (cannot run inside a transaction block)")
    elif k == "REINDEX":
        out.append("REINDEX ... CONCURRENTLY (PG 12+; cannot run inside a transaction block)")
    elif k == "REFRESH_MATVIEW":
        out.append("REFRESH MATERIALIZED VIEW CONCURRENTLY (needs a unique index on the view)")
    elif k in ("ADD_CHECK", "ADD_FOREIGN_KEY") and op.scans_table:
        out.append("ADD CONSTRAINT ... NOT VALID, then ALTER TABLE ... VALIDATE CONSTRAINT later")
    out.append(_LT)
    return tuple(f"Suggestion (not verified): {s}" for s in out)
