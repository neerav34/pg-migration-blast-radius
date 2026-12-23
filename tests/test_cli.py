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


TRAFFIC = {"version": 1, "tables": [{"name": "users", "reads_qps": 100, "writes_qps": 10}]}


@pytest.fixture
def traffic(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps(TRAFFIC))
    return str(p)


def test_output_unchanged_without_traffic(files, capsys):
    assert main(["analyze", files[0], "--snapshot", files[1], "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert set(d) == {"disclaimer", "pg_version", "operations"}
    assert main(["analyze", files[0], "--snapshot", files[1]]) == 0
    assert "blast radius" not in capsys.readouterr().out.lower()


def test_blast_json(files, traffic, capsys):
    argv = ["analyze", files[0], "--snapshot", files[1], "--traffic", traffic, "--format", "json"]
    assert main([*argv, "--max-connections", "50", "--lock-timeout", "0.1"]) == 0
    d = json.loads(capsys.readouterr().out)
    b, nope = d["blast_radius"]
    assert nope["queued_queries"] is None and "no hold estimate" in nope["notes"]
    assert b["table"] == "public.users" and b["lock"] == "ACCESS_EXCLUSIVE"
    q = b["queued_queries"]
    assert q["low"] <= q["likely"] <= q["high"] and q["high"] > 0
    assert b["pool_exhaustion_risk"]["high"] is True and b["may_exceed_lock_timeout"] is True
    assert any("Suggestion (not verified)" in s for s in b["suggestions"])
    assert d["blast_radius_assumptions"]["lock_timeout_s"] == 0.1


def test_blast_text(files, traffic, capsys):
    assert main(["analyze", files[0], "--snapshot", files[1], "--traffic", traffic]) == 0
    out = capsys.readouterr().out
    assert "Blast radius" in out and "queued" in out and "not measured" in out
    assert "Suggestion (not verified)" in out


def test_blast_option_errors(files, traffic, tmp_path, capsys):
    assert main(["analyze", files[0], "--snapshot", files[1], "--max-connections", "5"]) == 2
    base = ["analyze", files[0], "--snapshot", files[1], "--traffic", traffic]
    assert main([*base, "--lock-timeout", "0"]) == 2
    assert main([*base, "--max-connections", "0"]) == 2
    assert main(["analyze", files[0], "--snapshot", files[1], "--traffic", files[0]]) == 2
    assert "error:" in capsys.readouterr().err
