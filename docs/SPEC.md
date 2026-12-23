# Spec

Status: milestone 1 (classification). Milestones 2+ are listed at the end and are not implemented.

## Goal
Given a Postgres migration (SQL text), report for each operation: the table-level lock it takes, what
that lock blocks, and whether it rewrites or scans the table. Free, offline, stdlib-only.

## API
```python
from pg_blast_radius import analyze, LockMode

ops = analyze("ALTER TABLE users ADD COLUMN x int DEFAULT 0;", pg_version=16)
ops[0].lock  # LockMode.ACCESS_EXCLUSIVE
ops[0].rewrites_table  # False
ops[0].blocks_reads  # True
```
`split_statements(sql) -> list[str]` and `LockMode.conflicts_with(other)` are also public.

`Operation` fields: `statement` (index), `kind` (str), `table` (str or None, as written, unquoted
schema kept), `lock` (LockMode or None), `rewrites_table` (bool or None), `scans_table` (bool),
`extra_locks` (tuple of (table, LockMode)), `notes` (tuple of str).

## Lock modes
The eight Postgres table-level modes and the documented conflict matrix.
`blocks_reads` = conflicts with ACCESS SHARE (plain SELECT). `blocks_writes` = conflicts with ROW
EXCLUSIVE (INSERT/UPDATE/DELETE).

## Rule table (PG 16 unless noted)
| Statement | Lock | Rewrite | Scan |
|---|---|---|---|
| ADD COLUMN, no default / non-volatile default (PG>=11) | ACCESS EXCLUSIVE | no | no |
| ADD COLUMN, volatile default, serial, identity, STORED generated; any default on PG<11 | ACCESS EXCLUSIVE | yes | yes |
| DROP COLUMN, RENAME, SET/DROP DEFAULT, DROP NOT NULL, DROP CONSTRAINT | ACCESS EXCLUSIVE | no | no |
| ALTER COLUMN TYPE | ACCESS EXCLUSIVE | unknown | yes |
| SET NOT NULL | ACCESS EXCLUSIVE | no | yes |
| ADD CHECK | ACCESS EXCLUSIVE | no | yes |
| ADD CHECK ... NOT VALID | ACCESS EXCLUSIVE | no | no |
| ADD FOREIGN KEY | SHARE ROW EXCLUSIVE (+ same on referenced table) | no | yes |
| ADD FOREIGN KEY ... NOT VALID | SHARE ROW EXCLUSIVE (+ referenced) | no | no |
| VALIDATE CONSTRAINT | SHARE UPDATE EXCLUSIVE | no | yes |
| ADD UNIQUE / PRIMARY KEY / EXCLUDE | ACCESS EXCLUSIVE | no | yes (index build) |
| ADD UNIQUE/PRIMARY KEY USING INDEX | ACCESS EXCLUSIVE | no | no |
| CREATE [UNIQUE] INDEX | SHARE | no | yes |
| CREATE INDEX CONCURRENTLY | SHARE UPDATE EXCLUSIVE | no | yes |
| DROP INDEX | ACCESS EXCLUSIVE | no | no |
| DROP INDEX CONCURRENTLY | SHARE UPDATE EXCLUSIVE | no | no |
| REINDEX (PG>=12 CONCURRENTLY) | SHARE / SHARE UPDATE EXCLUSIVE | no | yes |
| DROP TABLE, TRUNCATE | ACCESS EXCLUSIVE | no | no |
| CREATE TRIGGER, ENABLE/DISABLE TRIGGER | SHARE ROW EXCLUSIVE | no | no |
| ALTER TABLE SET (storage param), SET STATISTICS | SHARE UPDATE EXCLUSIVE | no | no |
| ATTACH PARTITION | SHARE UPDATE EXCLUSIVE (PG>=12), else ACCESS EXCLUSIVE | no | yes |
| DETACH PARTITION | ACCESS EXCLUSIVE; CONCURRENTLY (PG>=14): SHARE UPDATE EXCLUSIVE | no | no |
| VACUUM (no FULL) | SHARE UPDATE EXCLUSIVE | no | no |
| VACUUM FULL, CLUSTER | ACCESS EXCLUSIVE | yes | yes |
| REFRESH MATERIALIZED VIEW | ACCESS EXCLUSIVE; CONCURRENTLY: EXCLUSIVE | yes | yes |
| CREATE TABLE | none | no | no |
| unrecognised ALTER TABLE action | ACCESS EXCLUSIVE (worst case) | unknown | no |
| anything else | none, kind UNKNOWN | no | no |

Sources: the PostgreSQL manual, "Explicit Locking" and the ALTER TABLE notes. The table is verified
only by unit tests that encode it; it has not yet been checked against a live server (milestone 2).

## Non-goals for milestone 1
Hold-time estimates, traffic/blast-radius, CLI, snapshot format, rewrite suggestions.

## Later milestones
2. Table-size snapshot format and the hold-time model with documented assumptions.
3. Traffic snapshot, blocked-query report including lock-queue pile-up.
4. CLI, JSON output, and a measured validation against a real Postgres.
