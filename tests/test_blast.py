import pytest
from hypothesis import given
from hypothesis import strategies as st

from pg_blast_radius import LockMode, analyze
from pg_blast_radius.blast import (
    BlastAssumptions,
    blast_for_lock,
    blast_radius,
    suggestions,
)
from pg_blast_radius.holdtime import Estimate, estimate_all
from pg_blast_radius.snapshot import Snapshot, Table
from pg_blast_radius.traffic import QueryClass, TableTraffic, Traffic

A = BlastAssumptions()
M = LockMode


def tt(r=100.0, w=10.0, classes=()):
    return TableTraffic("public.t", r, w, tuple(classes))


def test_access_exclusive_blocks_both_and_counts_queue():
    b = blast_for_lock(M.ACCESS_EXCLUSIVE, Estimate(1, 2, 4, "scan"), tt(), A)
    assert b.blocks_reads and b.blocks_writes
    # no classes: likely wait = default query (0.05s); low wait 0; high = 10x
    assert b.wait.low == 0 and b.wait.likely == pytest.approx(0.05)
    assert b.wait.high == pytest.approx(0.5)
    assert b.blocked_seconds.likely == pytest.approx(2.05)
    assert b.reads_blocked.likely == pytest.approx(100 * 2.05)
    assert b.writes_blocked.high == pytest.approx(10 * 4.5)


def test_share_blocks_writes_only():
    b = blast_for_lock(M.SHARE, Estimate(1, 2, 4, "index_build"), tt(), A)
    assert not b.blocks_reads and b.blocks_writes
    assert b.reads_blocked.high == 0 and b.writes_blocked.likely > 0


def test_non_blocking_lock_blocks_nothing():
    b = blast_for_lock(M.SHARE_UPDATE_EXCLUSIVE, Estimate(100, 200, 400, "index_build"), tt(), A)
    assert b.blocked_seconds.high == 0 and b.queued.high == 0 and b.wait.high == 0


def test_wait_uses_longest_blocked_class_and_long_txn():
    cl = [QueryClass("fast", "read", 50, 5), QueryClass("slow", "write", 1, 2000)]
    e = Estimate(1, 1, 1, "scan")
    both = blast_for_lock(M.ACCESS_EXCLUSIVE, e, tt(classes=cl), A)
    assert both.wait.likely == pytest.approx(2.0) and both.wait.high == pytest.approx(20.0)
    # SHARE conflicts with writes only, so the slow write class is the one waited on; reads ignored
    reads_only = blast_for_lock(M.ACCESS_SHARE, e, tt(classes=cl), A)  # blocks nothing
    assert reads_only.wait.high == 0
    lt = BlastAssumptions(long_txn_s=60)
    assert blast_for_lock(M.ACCESS_EXCLUSIVE, e, tt(classes=cl), lt).wait.high == 60


def test_per_class_queue_counts():
    cl = [QueryClass("a", "read", 40, 10), QueryClass("b", "write", 5, 10)]
    b = blast_for_lock(M.SHARE, Estimate(2, 2, 2, "scan"), tt(classes=cl), A)
    assert [c.name for c in b.classes] == ["b"]  # reads not blocked by SHARE
    assert b.classes[0].queries.high == pytest.approx(5 * b.blocked_seconds.high)


def test_lock_timeout_caps_wait_and_flags():
    e = Estimate(1, 1, 1, "scan")
    b = blast_for_lock(M.ACCESS_EXCLUSIVE, e, tt(), BlastAssumptions(lock_timeout_s=0.1))
    assert b.wait.high == pytest.approx(0.1) and b.may_time_out
    assert not blast_for_lock(
        M.ACCESS_EXCLUSIVE, e, tt(), BlastAssumptions(lock_timeout_s=5)
    ).may_time_out


def test_pool_risk():
    e = Estimate(0.1, 1, 10, "scan")
    assert blast_for_lock(M.ACCESS_EXCLUSIVE, e, tt(), A).pool_risk is None
    b = blast_for_lock(M.ACCESS_EXCLUSIVE, e, tt(), BlastAssumptions(max_connections=200))
    # queued ~ 110 * blocked seconds: low 11 < 200, likely ~ 115 < 200, high ~ 1155 >= 200
    assert b.pool_risk == (False, False, True)


def test_invalid_assumptions():
    for kw in ({"lock_timeout_s": 0}, {"max_connections": 0}, {"long_txn_multiplier": 0.5}):
        with pytest.raises(ValueError):
            BlastAssumptions(**kw)


def test_blast_radius_end_to_end():
    ops = analyze(
        "ALTER TABLE t ALTER COLUMN a SET NOT NULL;\n"
        "CREATE INDEX CONCURRENTLY i ON t (a);\n"
        "ALTER TABLE other DROP COLUMN x;\n"
        "ALTER TABLE t ADD FOREIGN KEY (a) REFERENCES r (id);\n"
        "CREATE TABLE z (a int);\n"
    )
    snap = Snapshot({"public.t": Table("public.t", 1, 10**9)})
    traffic = Traffic({"public.t": tt(), "public.r": TableTraffic("public.r", 5, 1)})
    out = blast_radius(estimate_all(ops, snap), traffic)
    assert out[0].blast and out[0].blast.blocks_reads
    assert out[1].blast and out[1].blast.queued.high == 0
    assert out[2].blast is None and "not in traffic" in out[2].notes[0]
    assert out[3].blast and not out[3].blast.blocks_reads  # SHARE ROW EXCLUSIVE
    assert [o.table for o in out[3:5]] == ["public.t", "public.r"]  # referenced table too
    assert all(o.operation.kind != "CREATE_TABLE" for o in out)  # no lock: no entry


def test_no_hold_estimate_gives_no_blast():
    (op,) = analyze("ALTER TABLE t ALTER COLUMN a TYPE int;")
    (o,) = blast_radius(estimate_all([op], Snapshot({})), Traffic({"public.t": tt()}))
    assert o.blast is None and "no hold estimate" in o.notes[0]


@pytest.mark.parametrize(
    "sql,needle",
    [
        ("CREATE INDEX i ON t (a);", "CREATE INDEX CONCURRENTLY"),
        ("DROP INDEX i;", "DROP INDEX CONCURRENTLY"),
        ("REINDEX TABLE t;", "REINDEX"),
        ("ALTER TABLE t ADD CHECK (a > 0);", "NOT VALID"),
        ("ALTER TABLE t ADD FOREIGN KEY (a) REFERENCES r (id);", "VALIDATE CONSTRAINT"),
        ("ALTER TABLE t DROP COLUMN a;", "lock_timeout"),
    ],
)
def test_suggestions(sql, needle):
    (op,) = analyze(sql)
    s = suggestions(op)
    assert any(needle in x for x in s) and all("suggestion" in x.lower() for x in s)


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE t ADD CHECK (a > 0) NOT VALID;",  # lock only, instant: still lock_timeout
        "CREATE INDEX CONCURRENTLY i ON t (a);",
        "CREATE TABLE z (a int);",
    ],
)
def test_no_redundant_suggestions(sql):
    (op,) = analyze(sql)
    assert not any("CONCURRENTLY" in x or "NOT VALID" in x for x in suggestions(op))
    if op.lock is None or not (op.blocks_reads or op.blocks_writes):
        assert suggestions(op) == ()


lock_st = st.sampled_from(list(LockMode))
q_st = st.floats(0, 1e5)


def est_st():
    return st.tuples(*[st.floats(0, 1e5)] * 3).map(lambda t: Estimate(*sorted(t), "scan"))


@given(lock_st, est_st(), q_st, q_st)
def test_range_ordering(lock, e, r, w):
    b = blast_for_lock(lock, e, tt(r, w), A)
    for rng in (b.wait, b.blocked_seconds, b.reads_blocked, b.writes_blocked, b.queued):
        assert 0 <= rng.low <= rng.likely <= rng.high


@given(lock_st, est_st(), q_st, q_st, st.floats(0, 1e3))
def test_monotonic_in_qps(lock, e, r, w, extra):
    a, b = blast_for_lock(lock, e, tt(r, w), A), blast_for_lock(lock, e, tt(r + extra, w), A)
    assert b.reads_blocked.high >= a.reads_blocked.high
    assert b.reads_blocked.likely >= a.reads_blocked.likely
    assert b.writes_blocked.high >= a.writes_blocked.high


@given(lock_st, est_st(), q_st, q_st, st.floats(0, 1e4))
def test_monotonic_in_hold_time(lock, e, r, w, extra):
    e2 = Estimate(e.low + extra, e.likely + extra, e.high + extra, "scan")
    a, b = blast_for_lock(lock, e, tt(r, w), A), blast_for_lock(lock, e2, tt(r, w), A)
    assert b.queued.low >= a.queued.low and b.queued.high >= a.queued.high
    assert b.blocked_seconds.likely >= a.blocked_seconds.likely


@given(lock_st, est_st(), q_st, q_st)
def test_blocked_only_where_lock_conflicts(lock, e, r, w):
    b = blast_for_lock(lock, e, tt(r, w), A)
    if not lock.blocks_reads:
        assert b.reads_blocked.high == 0
    if not lock.blocks_writes:
        assert b.writes_blocked.high == 0


@given(lock_st, est_st(), q_st)
def test_read_only_traffic_unblocked_by_write_only_locks(lock, e, r):
    b = blast_for_lock(lock, e, tt(r, 0), A)
    if not lock.blocks_reads:
        assert b.queued.high == 0
