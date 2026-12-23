import json

import pytest

from pg_blast_radius.snapshot import SnapshotError, load_snapshot, normalize_name, parse_snapshot

GOOD = {
    "version": 1,
    "tables": [
        {
            "name": "Users",
            "rows": 10,
            "bytes": 8192,
            "indexes": [{"name": "users_pkey", "bytes": 100}],
            "partitions": ["users_p1"],
        },
        {"name": "app.events", "rows": 0, "bytes": 0},
    ],
}


def test_parse_good():
    s = parse_snapshot(GOOD)
    t = s.get("users")
    assert t is not None and t.bytes == 8192 and t.indexes[0].bytes == 100
    assert t.partitions == ("users_p1",)
    assert s.get('"app"."events"') is not None
    assert s.get("nope") is None and s.get(None) is None


@pytest.mark.parametrize(
    "raw,want",
    [("users", "public.users"), ('Public."MyT"', "public.MyT"), ("S.T", "s.t")],
)
def test_normalize(raw, want):
    assert normalize_name(raw) == want


def _mut(f):
    d = json.loads(json.dumps(GOOD))
    f(d)
    return d


BAD = [
    "x",
    {"version": 2, "tables": []},
    {"version": True, "tables": []},
    {"version": 1},
    {"version": 1, "tables": {}},
    {"version": 1, "tables": [], "extra": 1},
    _mut(lambda d: d["tables"][0].update(rows=-1)),
    _mut(lambda d: d["tables"][0].update(rows=1.5)),
    _mut(lambda d: d["tables"][0].update(rows=True)),
    _mut(lambda d: d["tables"][0].update(name="")),
    _mut(lambda d: d["tables"][0].update(bogus=1)),
    _mut(lambda d: d["tables"][0].pop("bytes")),
    _mut(lambda d: d["tables"][0].update(indexes={})),
    _mut(lambda d: d["tables"][0]["indexes"][0].update(bytes="1")),
    _mut(lambda d: d["tables"][0].update(partitions="a")),
    _mut(lambda d: d["tables"][0].update(partitions=[1])),
    _mut(lambda d: d["tables"].append(dict(d["tables"][0]))),
    {"version": 1, "tables": [3]},
]


@pytest.mark.parametrize("bad", BAD)
def test_rejects(bad):
    with pytest.raises(SnapshotError):
        parse_snapshot(bad)


def test_load(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(GOOD))
    assert len(load_snapshot(p).tables) == 2
    p.write_text("{nope")
    with pytest.raises(SnapshotError, match="invalid JSON"):
        load_snapshot(p)
