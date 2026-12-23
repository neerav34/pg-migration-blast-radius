from hypothesis import given
from hypothesis import strategies as st

from pg_blast_radius.splitter import mask, split_statements


def test_basic_split():
    assert split_statements("SELECT 1; SELECT 2;") == ["SELECT 1", "SELECT 2"]


def test_no_trailing_semicolon_and_blank():
    assert split_statements("SELECT 1;;  ;\n SELECT 2") == ["SELECT 1", "SELECT 2"]


def test_semicolon_in_string():
    assert split_statements("INSERT INTO t VALUES ('a;b'); SELECT 1") == [
        "INSERT INTO t VALUES ('a;b')",
        "SELECT 1",
    ]


def test_escaped_quote():
    assert len(split_statements("SELECT 'it''s; ok'; SELECT 2")) == 2


def test_quoted_identifier():
    assert len(split_statements('ALTER TABLE "a;b" ADD COLUMN x int; SELECT 1')) == 2


def test_dollar_quote():
    sql = "CREATE FUNCTION f() RETURNS int AS $$ SELECT 1; SELECT 2; $$ LANGUAGE sql; SELECT 3"
    assert len(split_statements(sql)) == 2
    sql = "DO $body$ BEGIN PERFORM 1; END $body$; SELECT 3"
    assert len(split_statements(sql)) == 2


def test_comments():
    sql = "-- a; b\nSELECT 1; /* x; /* nested; */ y; */ SELECT 2"
    assert split_statements(sql) == ["SELECT 1", "SELECT 2"]


def test_mask_removes_comments_and_literals():
    m = mask("SELECT 'a;b' -- hi\n/* c */ FROM \"T x\"")
    assert "a;b" not in m and "hi" not in m and "c" not in m.replace("SELECT", "").lower()
    assert '"T x"' in m


def test_mask_keeps_length_of_structure():
    assert mask("DEFAULT 'abc'") == "DEFAULT '_'"


@given(st.lists(st.from_regex(r"[A-Za-z0-9 _,()]{1,20}", fullmatch=True), max_size=6))
def test_join_split_roundtrip(parts):
    stmts = [p.strip() for p in parts if p.strip()]
    assert split_statements(";".join(parts)) == stmts


@given(st.text(max_size=200))
def test_never_raises(s):
    split_statements(s)
    mask(s)
