import pytest
from bench import validate

from pg_blast_radius.holdtime import Estimate


def test_helpers():
    assert "''" in validate.wrap_timed("SELECT 'x'") and "HOLD_SECONDS" in validate.wrap_timed("x")
    assert validate.parse_hold_seconds("NOTICE:  HOLD_SECONDS=1.25\nDO") == 1.25
    assert validate.parse_hold_seconds("nothing") is None
    assert validate.summarize([3, 1, 2]) == {"median": 2, "min": 1, "max": 3}
    assert "generate_series(1, 7)" in validate.fresh_table_sql(7, "SELECT 1")


@pytest.mark.parametrize("m,want", [(0.5, "below"), (2.0, "inside"), (9, "above")])
def test_verdict(m, want):
    assert validate.verdict(m, Estimate(1, 2, 3, "scan")) == want


def test_cases_classify_to_one_op():
    from pg_blast_radius import analyze

    for _, _, stmt in validate.CASES:
        assert len(analyze(stmt + ";", 16)) == 1


def test_render_markdown():
    res = {
        "reps": 5,
        "mode": "cold",
        "env": {
            "image": "postgres:16.11",
            "server_version": "PostgreSQL 16.11 on x",
            "image_digest": "d",
            "vm_cpus": 2,
            "vm_mem_bytes": 3,
            "vm_arch": "aarch64",
        },
        "cases": [
            {
                "case": "c",
                "rows": 9,
                "table_bytes": 8,
                "median": 1.0,
                "min": 0.5,
                "max": 1.5,
                "model": [1, 2, 3],
                "verdict": "inside",
            }
        ],
    }
    md = validate.render_markdown(res)
    assert "cold" not in md or "restarted" in md
    assert "| c | 9 | 8 | 1.0000 (0.5000-1.5000) | 1.000/2.000/3.000 | inside |" in md


def test_no_docker(monkeypatch, capsys):
    monkeypatch.setattr(validate, "docker_available", lambda: False)
    assert validate.main([]) == 3
    assert "NOT validated" in capsys.readouterr().out
