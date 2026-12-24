import pytest
from hypothesis import given
from hypothesis import strategies as st

from pg_blast_radius import analyze
from pg_blast_radius.holdtime import Assumptions, Rate, estimate_all, estimate_operation
from pg_blast_radius.snapshot import Index, Snapshot, Table

A = Assumptions()


def tbl(nbytes, idx=0):
    return Table("public.t", 1, nbytes, (Index("i", idx),) if idx else ())


def est(sql, table, pg=16):
    (op,) = analyze(sql, pg)
    return estimate_operation(op, table, A)


def test_metadata_only_is_milliseconds():
    e = est("ALTER TABLE t DROP COLUMN x;", tbl(10**12)).estimate
    assert e and e.basis == "metadata" and e.high < 0.1


@pytest.mark.parametrize(
    "sql,basis",
    [
        ("ALTER TABLE t ALTER COLUMN a SET NOT NULL;", "scan"),
        ("CREATE INDEX i ON t (a);", "index_build"),
        ("CREATE INDEX CONCURRENTLY i ON t (a);", "index_build"),
        ("ALTER TABLE t ADD COLUMN a serial;", "rewrite"),
        ("ALTER TABLE t ALTER COLUMN a TYPE bigint;", "rewrite"),
        ("VACUUM FULL t;", "rewrite"),
    ],
)
def test_basis(sql, basis):
    r = est(sql, tbl(10**9))
    assert r.estimate and r.estimate.basis == basis and r.estimate.likely > 0.1


def test_known_value():
    # 1 GB scan at 1700 MB/s likely (calibrated default, D17) + 5 ms metadata
    r = est("ALTER TABLE t ALTER COLUMN a SET NOT NULL;", tbl(10**9)).estimate
    assert r and r.likely == pytest.approx(1000 / 1700 + 0.005)


def test_rewrite_counts_indexes():
    assert est("VACUUM FULL t;", tbl(10**9, 10**9)).estimate.likely > (
        est("VACUUM FULL t;", tbl(10**9)).estimate.likely
    )


def test_concurrent_factor_and_note():
    c = est("CREATE INDEX CONCURRENTLY i ON t (a);", tbl(10**9))
    n = est("CREATE INDEX i ON t (a);", tbl(10**9))
    assert c.estimate.likely > 1.9 * n.estimate.likely and c.notes


def test_missing_table_and_no_lock():
    assert est("ALTER TABLE t ALTER COLUMN a SET NOT NULL;", None).estimate is None
    assert est("ALTER TABLE t DROP COLUMN a;", None).estimate is not None
    assert est("CREATE TABLE t (a int);", None).estimate is None


def test_unknown_rewrite_costed_as_rewrite():
    r = est("ALTER TABLE t ALTER COLUMN a TYPE bigint;", tbl(10**9))
    assert r.estimate.basis == "rewrite" and any("unknown" in n for n in r.notes)


def test_estimate_all_uses_snapshot():
    s = Snapshot({"public.users": Table("public.users", 1, 10**9)})
    out = estimate_all(analyze("ALTER TABLE users ADD COLUMN a serial;"), s)
    assert out[0].estimate and out[0].estimate.likely > 1


def test_bad_assumptions():
    with pytest.raises(ValueError):
        Rate(1, 2, 3)
    with pytest.raises(ValueError):
        Assumptions(concurrent_factor=0.5)
    with pytest.raises(ValueError):
        Assumptions(metadata=(0.1, 0.01, 0.2))
    with pytest.raises(ValueError):
        Assumptions(metadata=(0.001, 0.1, 0.01))


SQLS = [
    "ALTER TABLE t ALTER COLUMN a SET NOT NULL;",
    "CREATE INDEX i ON t (a);",
    "ALTER TABLE t ADD COLUMN a serial;",
    "CREATE INDEX CONCURRENTLY i ON t (a);",
    "ALTER TABLE t DROP COLUMN a;",
]
sizes = st.integers(0, 10**13)
rate = st.tuples(*[st.floats(0.1, 5000)] * 3).map(lambda x: Rate(*sorted(x, reverse=True)))


@given(st.sampled_from(SQLS), sizes, sizes, sizes, sizes)
def test_monotonic_and_ordered(sql, b1, b2, i1, i2):
    (op,) = analyze(sql)
    t1, t2 = tbl(min(b1, b2), min(i1, i2)), tbl(max(b1, b2), max(i1, i2))
    e1 = estimate_operation(op, t1, A).estimate
    e2 = estimate_operation(op, t2, A).estimate
    assert e1 and e2
    for e in (e1, e2):
        assert 0 <= e.low <= e.likely <= e.high
    assert e1.low <= e2.low and e1.likely <= e2.likely and e1.high <= e2.high


@given(st.sampled_from(SQLS), sizes, rate, rate, rate, rate)
def test_ordered_for_any_rates(sql, b, r1, r2, r3, r4):
    (op,) = analyze(sql)
    a = Assumptions(scan=r1, rewrite=r2, index_build=r3, index_rebuild=r4)
    e = estimate_operation(op, tbl(b, b), a).estimate
    assert e and e.low <= e.likely <= e.high
