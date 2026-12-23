import pytest
from bench import validate

from pg_blast_radius.holdtime import Estimate


def test_helpers():
    assert validate.rows_for_mb(1) == 10_000 and validate.rows_for_mb(0) == 1
    assert "''" in validate.wrap_timed("SELECT 'x'") and "HOLD_SECONDS" in validate.wrap_timed("x")
    assert validate.parse_hold_seconds("NOTICE:  HOLD_SECONDS=1.25\nDO") == 1.25
    assert validate.parse_hold_seconds("nothing") is None


@pytest.mark.parametrize("m,want", [(0.5, "BELOW"), (2.0, "inside"), (9, "ABOVE")])
def test_verdict(m, want):
    assert want in validate.verdict(m, Estimate(1, 2, 3, "scan"))


def test_no_docker(monkeypatch, capsys):
    monkeypatch.setattr(validate, "docker_available", lambda: False)
    assert validate.main([]) == 3
    assert "NOT validated" in capsys.readouterr().out
