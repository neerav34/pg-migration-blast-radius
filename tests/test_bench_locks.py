from bench import validate_locks as vl

from pg_blast_radius import LockMode, analyze


def test_mode_of_and_strongest():
    assert vl.mode_of("AccessExclusiveLock") == LockMode.ACCESS_EXCLUSIVE
    assert vl.mode_of("ShareUpdateExclusiveLock") == LockMode.SHARE_UPDATE_EXCLUSIVE
    assert vl.strongest(["RowExclusiveLock", "ShareLock"]) == LockMode.SHARE
    assert vl.strongest([]) is None


def test_parse_txn():
    out = "T|AccessShareLock\nT|ShareLock\nR|RowShareLock\nFN|5|5\n"
    assert vl.parse_txn(out) == (["AccessShareLock", "ShareLock"], ["RowShareLock"], False)
    assert vl.parse_txn("FN|6|5\n")[2] is True
    assert vl.parse_txn("FN|gone|5\n")[2] is None


def test_compare():
    (op,) = analyze("ALTER TABLE t ADD COLUMN x int;")
    assert vl.compare(op, LockMode.ACCESS_EXCLUSIVE, False) == []
    assert len(vl.compare(op, LockMode.SHARE, True)) == 2
    assert vl.compare(op, LockMode.ACCESS_EXCLUSIVE, True, check_rewrite=False) == []
    (unk,) = analyze("ALTER TABLE t ALTER COLUMN b TYPE bigint;")
    assert vl.compare(unk, LockMode.ACCESS_EXCLUSIVE, True) == []  # unknown rewrite is not a diff


def test_every_case_is_classified():
    for case, _, stmt, _ in vl.CASES:
        assert analyze(stmt + ";")[0].kind != "UNKNOWN", case


def test_render():
    res = {
        "image": "i",
        "rows": [
            {
                "case": "c",
                "predicted_lock": "A",
                "actual_lock": "B",
                "relfilenode_changed": None,
                "match": False,
                "diffs": ["x"],
            }
        ],
    }
    md = vl.render_markdown(res)
    assert "1 mismatched" in md and "MISMATCH: x" in md and "n/a" in md
