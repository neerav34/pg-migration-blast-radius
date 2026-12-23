import itertools

from hypothesis import given
from hypothesis import strategies as st

from pg_blast_radius import LockMode

L = LockMode


def test_eight_modes():
    assert len(list(L)) == 8


def test_access_exclusive_conflicts_with_everything():
    assert all(L.ACCESS_EXCLUSIVE.conflicts_with(m) for m in L)


def test_access_share_only_conflicts_with_access_exclusive():
    assert [m for m in L if L.ACCESS_SHARE.conflicts_with(m)] == [L.ACCESS_EXCLUSIVE]


def test_documented_pairs():
    assert L.SHARE.conflicts_with(L.ROW_EXCLUSIVE)
    assert not L.SHARE.conflicts_with(L.SHARE)
    assert not L.SHARE_UPDATE_EXCLUSIVE.conflicts_with(L.ROW_EXCLUSIVE)
    assert L.SHARE_UPDATE_EXCLUSIVE.conflicts_with(L.SHARE_UPDATE_EXCLUSIVE)
    assert L.SHARE_ROW_EXCLUSIVE.conflicts_with(L.SHARE_ROW_EXCLUSIVE)
    assert not L.ROW_EXCLUSIVE.conflicts_with(L.ROW_EXCLUSIVE)
    assert not L.ROW_SHARE.conflicts_with(L.SHARE)
    assert L.ROW_SHARE.conflicts_with(L.EXCLUSIVE)


def test_blocks_reads_and_writes():
    assert L.ACCESS_EXCLUSIVE.blocks_reads and L.ACCESS_EXCLUSIVE.blocks_writes
    assert not L.EXCLUSIVE.blocks_reads and L.EXCLUSIVE.blocks_writes
    assert not L.SHARE.blocks_reads and L.SHARE.blocks_writes
    assert not L.SHARE_UPDATE_EXCLUSIVE.blocks_reads
    assert not L.SHARE_UPDATE_EXCLUSIVE.blocks_writes


def test_matrix_symmetric():
    for a, b in itertools.product(L, L):
        assert a.conflicts_with(b) == b.conflicts_with(a)


@given(st.sampled_from(list(L)), st.sampled_from(list(L)))
def test_stronger_conflicts_superset(a, b):
    # a higher-numbered mode never conflicts with fewer modes than a lower one
    if a < b:
        assert {m for m in L if a.conflicts_with(m)} <= {m for m in L if b.conflicts_with(m)}
