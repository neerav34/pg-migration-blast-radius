import json

import pytest

from pg_blast_radius.snapshot import SnapshotError
from pg_blast_radius.traffic import load_traffic, parse_traffic

GOOD = {
    "version": 1,
    "tables": [
        {
            "name": "Users",
            "reads_qps": 100,
            "writes_qps": 10.5,
            "classes": [
                {"name": "by_id", "kind": "read", "qps": 80, "duration_ms": 2},
                {"name": "bulk", "kind": "write", "qps": 0.5, "duration_ms": 900},
            ],
        },
        {"name": "audit", "reads_qps": 0, "writes_qps": 3},
    ],
}


def test_parse_and_normalise():
    t = parse_traffic(GOOD)
    u = t.get("USERS")
    assert u and u.reads_qps == 100 and u.writes_qps == 10.5
    assert u.classes[1].kind == "write" and u.classes[1].duration_ms == 900
    assert t.get("audit") and t.get("audit").classes == ()  # type: ignore[union-attr]
    assert t.get("nope") is None and t.get(None) is None


def mut(f):
    d = json.loads(json.dumps(GOOD))
    f(d)
    return d


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"version": 2, "tables": []},
        {"version": True, "tables": []},
        {"version": 1},
        {"version": 1, "tables": {}},
        {"version": 1, "tables": [], "x": 1},
        mut(lambda d: d["tables"][0].update(extra=1)),
        mut(lambda d: d["tables"][0].pop("reads_qps")),
        mut(lambda d: d["tables"][0].update(reads_qps=-1)),
        mut(lambda d: d["tables"][0].update(reads_qps=True)),
        mut(lambda d: d["tables"][0].update(reads_qps="5")),
        mut(lambda d: d["tables"][0].update(reads_qps=float("inf"))),
        mut(lambda d: d["tables"][0].update(reads_qps=float("nan"))),
        mut(lambda d: d["tables"][1].update(name="users")),  # duplicate
        mut(lambda d: d["tables"][0].update(name="")),
        mut(lambda d: d["tables"][0].update(classes={})),
        mut(lambda d: d["tables"][0]["classes"][0].update(kind="both")),
        mut(lambda d: d["tables"][0]["classes"][0].update(duration_ms=-1)),
        mut(lambda d: d["tables"][0]["classes"][0].pop("qps")),
        mut(lambda d: d["tables"][0]["classes"][0].update(junk=1)),
        mut(lambda d: d["tables"][0]["classes"][0].update(qps=101)),  # exceeds reads_qps
        mut(lambda d: d["tables"][0]["classes"].append(dict(GOOD["tables"][0]["classes"][0]))),
    ],
)
def test_rejects(bad):
    with pytest.raises(SnapshotError):
        parse_traffic(bad)


def test_load(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps(GOOD))
    assert load_traffic(p).get("users")
    p.write_text("{nope")
    with pytest.raises(SnapshotError, match="invalid JSON"):
        load_traffic(p)
