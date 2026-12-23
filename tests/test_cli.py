import json

import pytest

from pg_blast_radius.cli import main

SNAP = {"version": 1, "tables": [{"name": "users", "rows": 1, "bytes": 1_000_000_000}]}
SQL = "ALTER TABLE users ALTER COLUMN a SET NOT NULL;\nALTER TABLE nope ADD COLUMN b serial;\n"


@pytest.fixture
def files(tmp_path):
    (tmp_path / "m.sql").write_text(SQL)
    (tmp_path / "s.json").write_text(json.dumps(SNAP))
    return str(tmp_path / "m.sql"), str(tmp_path / "s.json")


def test_json(files, capsys):
    assert main(["analyze", files[0], "--snapshot", files[1], "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert "not measured" in d["disclaimer"] and d["pg_version"] == 16
    a, b = d["operations"]
    assert a["lock"] == "ACCESS_EXCLUSIVE" and a["estimate"]["basis"] == "scan"
    assert a["estimate"]["low"] <= a["estimate"]["likely"] <= a["estimate"]["high"]
    assert b["estimate"] is None


def test_text(files, capsys):
    assert main(["analyze", files[0], "--snapshot", files[1]]) == 0
    out = capsys.readouterr().out
    assert "not measured" in out and "low/likely/high" in out and "no estimate" in out


def test_bad_inputs(files, tmp_path, capsys):
    assert main(["analyze", "missing.sql", "--snapshot", files[1]]) == 2
    assert main(["analyze", files[0], "--snapshot", files[0]]) == 2  # SQL is not JSON
    assert main(["analyze", files[0], "--snapshot", files[1], "--pg-version", "9"]) == 2
    bad = tmp_path / "b.json"
    bad.write_text('{"version": 9, "tables": []}')
    assert main(["analyze", files[0], "--snapshot", str(bad)]) == 2
    assert "error:" in capsys.readouterr().err
