"""Check the classifier's lock/rewrite predictions against a real Postgres (needs Docker).

    python -m bench.validate_locks [--image postgres:16.11]

Each statement runs in a transaction on a small committed table; the strongest lock this backend
holds on the table is read from pg_locks, and a changed pg_class.relfilenode means the table was
rewritten. CONCURRENTLY statements cannot run in a transaction: they run in a second process on a
deliberately slow index expression while pg_locks is polled. Writes bench/results/locks.json/.md.
Statements that cannot be observed this way (VACUUM, DROP INDEX CONCURRENTLY) are not validated.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from typing import Any

from bench import validate
from pg_blast_radius import LockMode, analyze

BASE = """DROP SCHEMA public CASCADE; CREATE SCHEMA public;
CREATE TABLE ref (id int PRIMARY KEY); INSERT INTO ref SELECT g FROM generate_series(1,1000) g;
CREATE TABLE t (a int NOT NULL, b int, c int NOT NULL DEFAULT 0, v varchar(10),
  pad text DEFAULT 'x');
INSERT INTO t (a, b) SELECT g, g FROM generate_series(1,1000) g;
CREATE INDEX t_a_idx ON t (a);"""
PART = (
    "CREATE TABLE pt (id int, k int) PARTITION BY RANGE (k);"
    " CREATE TABLE p1 PARTITION OF pt FOR VALUES FROM (0) TO (10);"
    " CREATE TABLE p2 (id int, k int);"
)
# (name, setup, statement, table whose lock is read)
CASES = [
    ("add_column_plain", "", "ALTER TABLE t ADD COLUMN x int", "t"),
    ("add_column_const_default", "", "ALTER TABLE t ADD COLUMN x int DEFAULT 0", "t"),
    ("add_column_volatile", "", "ALTER TABLE t ADD COLUMN x float DEFAULT random()", "t"),
    ("add_column_serial", "", "ALTER TABLE t ADD COLUMN x serial", "t"),
    ("add_column_identity", "", "ALTER TABLE t ADD COLUMN x int GENERATED ALWAYS AS IDENTITY", "t"),
    (
        "add_column_stored",
        "",
        "ALTER TABLE t ADD COLUMN x int GENERATED ALWAYS AS (a+1) STORED",
        "t",
    ),
    ("drop_column", "", "ALTER TABLE t DROP COLUMN pad", "t"),
    ("rename_column", "", "ALTER TABLE t RENAME COLUMN b TO bb", "t"),
    ("set_default", "", "ALTER TABLE t ALTER COLUMN b SET DEFAULT 1", "t"),
    ("drop_not_null", "", "ALTER TABLE t ALTER COLUMN c DROP NOT NULL", "t"),
    ("set_not_null", "", "ALTER TABLE t ALTER COLUMN b SET NOT NULL", "t"),
    ("alter_type_int_bigint", "", "ALTER TABLE t ALTER COLUMN b TYPE bigint", "t"),
    ("alter_type_varchar_widen", "", "ALTER TABLE t ALTER COLUMN v TYPE varchar(20)", "t"),
    ("add_check", "", "ALTER TABLE t ADD CONSTRAINT ck CHECK (b >= 0)", "t"),
    ("add_check_not_valid", "", "ALTER TABLE t ADD CONSTRAINT ck CHECK (b >= 0) NOT VALID", "t"),
    (
        "validate_constraint",
        "ALTER TABLE t ADD CONSTRAINT ck CHECK (b >= 0) NOT VALID;",
        "ALTER TABLE t VALIDATE CONSTRAINT ck",
        "t",
    ),
    (
        "drop_constraint",
        "ALTER TABLE t ADD CONSTRAINT ck CHECK (b >= 0);",
        "ALTER TABLE t DROP CONSTRAINT ck",
        "t",
    ),
    ("add_fk", "", "ALTER TABLE t ADD FOREIGN KEY (a) REFERENCES ref (id)", "t"),
    (
        "add_fk_not_valid",
        "",
        "ALTER TABLE t ADD FOREIGN KEY (a) REFERENCES ref (id) NOT VALID",
        "t",
    ),
    ("add_unique", "", "ALTER TABLE t ADD CONSTRAINT uq UNIQUE (b)", "t"),
    ("add_primary_key", "", "ALTER TABLE t ADD PRIMARY KEY (a)", "t"),
    (
        "add_unique_using_index",
        "CREATE UNIQUE INDEX u_b ON t (b);",
        "ALTER TABLE t ADD CONSTRAINT uq UNIQUE USING INDEX u_b",
        "t",
    ),
    ("create_index", "", "CREATE INDEX i_b ON t (b)", "t"),
    ("create_unique_index", "", "CREATE UNIQUE INDEX i_b ON t (b)", "t"),
    ("drop_index", "", "DROP INDEX t_a_idx", "t"),
    ("reindex_table", "", "REINDEX TABLE t", "t"),
    ("truncate", "", "TRUNCATE t", "t"),
    ("drop_table", "", "DROP TABLE t", "t"),
    ("create_trigger", "", "CREATE TRIGGER trg BEFORE INSERT ON t EXECUTE FUNCTION f()", "t"),
    (
        "enable_trigger",
        "CREATE TRIGGER trg BEFORE INSERT ON t EXECUTE FUNCTION f();",
        "ALTER TABLE t DISABLE TRIGGER trg",
        "t",
    ),
    ("set_storage_param", "", "ALTER TABLE t SET (fillfactor = 90)", "t"),
    ("set_statistics", "", "ALTER TABLE t ALTER COLUMN b SET STATISTICS 500", "t"),
    (
        "attach_partition",
        PART,
        "ALTER TABLE pt ATTACH PARTITION p2 FOR VALUES FROM (10) TO (20)",
        "pt",
    ),
    ("detach_partition", PART, "ALTER TABLE pt DETACH PARTITION p1", "pt"),
    ("cluster", "", "CLUSTER t USING t_a_idx", "t"),
    (
        "refresh_matview",
        "CREATE MATERIALIZED VIEW mv AS SELECT * FROM t;",
        "REFRESH MATERIALIZED VIEW mv",
        "mv",
    ),
]
# Cannot run in a transaction: observed by polling pg_locks. Slow index expression keeps it running.
SLOW = (
    "CREATE FUNCTION slow(i int) RETURNS int IMMUTABLE LANGUAGE plpgsql AS "
    "$$ BEGIN PERFORM pg_sleep(0.002); RETURN i; END $$;"
)
CONCURRENT = [
    ("create_index_concurrently", "", "CREATE INDEX CONCURRENTLY i_s ON t (slow(a))"),
    (
        "reindex_table_concurrently",
        "CREATE INDEX i_s ON t (slow(a));",
        "REINDEX TABLE CONCURRENTLY t",
    ),
]
_MODE = re.compile(r"([a-z])([A-Z])")


def mode_of(pg_name: str) -> LockMode:
    """'AccessExclusiveLock' -> LockMode.ACCESS_EXCLUSIVE."""
    return LockMode[_MODE.sub(r"\1_\2", pg_name.removesuffix("Lock")).upper()]


def strongest(pg_names: list[str]) -> LockMode | None:
    return max((mode_of(n) for n in pg_names), default=None)


def compare(
    pred: Any, actual: LockMode | None, rewrite_actual: bool | None, check_rewrite: bool = True
) -> list[str]:
    """Differences between an Operation's prediction and what Postgres did (empty = match)."""
    out = []
    if pred.lock != actual:
        out.append(
            f"lock predicted {pred.lock and pred.lock.name}, actual {actual and actual.name}"
        )
    if check_rewrite and rewrite_actual is not None and pred.rewrites_table is not None:
        if pred.rewrites_table != rewrite_actual:
            out.append(f"rewrite predicted {pred.rewrites_table}, actual {rewrite_actual}")
    return out


def txn_script(setup: str, stmt: str, table: str) -> str:
    return (
        f"{BASE} CREATE FUNCTION f() RETURNS trigger LANGUAGE plpgsql AS "
        f"$$ BEGIN RETURN NEW; END $$; {setup}\n"
        f"SELECT '{table}'::regclass::oid AS toid, relfilenode AS fn0 FROM pg_class "
        f"WHERE oid = '{table}'::regclass \\gset\n"
        "SELECT 'ref'::regclass::oid AS roid \\gset\n"
        f"BEGIN;\n{stmt};\n"
        "SELECT 'T', mode FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'relation' "
        "AND granted AND relation = :toid;\n"
        "SELECT 'R', mode FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'relation' "
        "AND granted AND relation = :roid;\n"
        "SELECT 'FN', coalesce((SELECT relfilenode::text FROM pg_class WHERE oid = :toid), "
        "'gone'), :fn0;\nROLLBACK;\n"
    )


def parse_txn(out: str) -> tuple[list[str], list[str], bool | None]:
    t, r, rewritten = [], [], None
    for line in out.splitlines():
        f = line.split("|")
        if f[0] == "T":
            t.append(f[1])
        elif f[0] == "R":
            r.append(f[1])
        elif f[0] == "FN" and f[1] != "gone":
            rewritten = f[1] != f[2]
    return t, r, rewritten


def run_txn(name: str, case: str, setup: str, stmt: str, table: str, pg: int) -> dict[str, Any]:
    out = validate.psql(name, txn_script(setup, stmt, table), ("-At",))
    t, r, rewritten = parse_txn(out)
    (pred, *_) = analyze(stmt + ";", pg)
    skip_rw = pred.kind in ("TRUNCATE", "DROP_TABLE")  # TRUNCATE swaps relfilenode without a copy
    actual = strongest(t)
    diffs = compare(pred, actual, rewritten, not skip_rw)
    for ref, pmode in pred.extra_locks:
        if (strongest(r) or None) != pmode:
            diffs.append(f"{ref} lock predicted {pmode.name}, actual {strongest(r)}")
    return _row(case, stmt, pred, actual, rewritten, diffs)


def _row(
    case: str, stmt: str, pred: Any, actual: Any, rewritten: Any, diffs: list[str]
) -> dict[str, Any]:
    return {
        "case": case,
        "statement": stmt,
        "predicted_lock": pred.lock and pred.lock.name,
        "actual_lock": actual and actual.name,
        "predicted_rewrite": pred.rewrites_table,
        "relfilenode_changed": rewritten,
        "match": not diffs,
        "diffs": diffs,
    }


def run_concurrent(name: str, case: str, setup: str, stmt: str, pg: int) -> dict[str, Any]:
    validate.psql(name, f"{BASE} {SLOW} {setup}")
    proc = subprocess.Popen(
        ["docker", "exec", "-i", name, "psql", "-U", "postgres", "-c", stmt],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    seen: list[str] = []
    while proc.poll() is None:
        q = (
            "SELECT mode FROM pg_locks WHERE locktype = 'relation' AND granted AND "
            "relation = 't'::regclass AND pid <> pg_backend_pid();"
        )
        seen += validate.psql(name, q, ("-At",)).split()
        time.sleep(0.2)
    (pred, *_) = analyze(stmt + ";", pg)
    actual = strongest(seen)
    return _row(case, stmt, pred, actual, None, compare(pred, actual, None, False))


def render_markdown(res: dict[str, Any]) -> str:
    rows = res["rows"]
    bad = [r for r in rows if not r["match"]]
    lines = [
        f"Lock rule check on `{res['image']}`: {len(rows)} statements, "
        f"{len(rows) - len(bad)} matched, {len(bad)} mismatched.",
        "",
        "| case | predicted lock | actual lock | table rewritten (relfilenode) | result |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        res_txt = "match" if r["match"] else "MISMATCH: " + "; ".join(r["diffs"])
        rw = "n/a" if r["relfilenode_changed"] is None else str(r["relfilenode_changed"]).lower()
        lines.append(
            f"| {r['case']} | {r['predicted_lock']} | {r['actual_lock']} | {rw} | {res_txt} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--image", default=validate.IMAGE)
    args = p.parse_args(argv)
    if not validate.docker_available():
        print("Docker is not available: nothing was run. The lock rules are NOT validated.")
        return 3
    pg = int(args.image.split(":")[1].split(".")[0])
    name = validate.start(args.image)
    try:
        rows = [run_txn(name, c, s, st, t, pg) for c, s, st, t in CASES]
        rows += [run_concurrent(name, c, s, st, pg) for c, s, st in CONCURRENT]
    finally:
        validate.stop(name)
    res = {"image": args.image, "rows": rows}
    validate.RESULTS.mkdir(exist_ok=True)
    (validate.RESULTS / "locks.json").write_text(json.dumps(res, indent=1) + "\n")
    (validate.RESULTS / "locks.md").write_text(render_markdown(res))
    print(render_markdown(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
