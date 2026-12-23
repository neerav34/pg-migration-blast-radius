# Spec

Status: milestones 1 (classification) and 2 (snapshot, hold-time model, CLI). Later milestones are listed at the end and are not implemented.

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

## Non-goals for milestone 1 (superseded in part by milestone 2 below)
Hold-time estimates, traffic/blast-radius, CLI, snapshot format, rewrite suggestions.

## Later milestones
2. Table-size snapshot format and the hold-time model with documented assumptions.
3. Traffic snapshot, blocked-query report including lock-queue pile-up.
4. CLI, JSON output, and a measured validation against a real Postgres.

## Milestone 2: snapshot, hold-time model, CLI

### Snapshot format (version 1, synthetic or user-exported)
```json
{"version": 1, "tables": [
  {"name": "public.users", "rows": 1000000, "bytes": 500000000,
   "indexes": [{"name": "users_pkey", "bytes": 30000000}], "partitions": ["users_2024"]}]}
```
`indexes` and `partitions` are optional. Validation is strict: unknown keys, wrong types, negative or
boolean numbers, duplicate tables and unsupported versions raise `SnapshotError`. Names are matched
after unquoting, lowercasing unquoted parts and defaulting the schema to `public`. `partitions` and
`rows` are validated but not used by the model yet.

### Hold-time model (`pg_blast_radius.holdtime`)
**These are estimates from assumed throughputs, not measurements. The model has not been validated
against a real Postgres (see DECISIONS D12).** `estimate_operation(op, table, assumptions)` returns
`Estimate(low, likely, high, basis)` in seconds, or `None` when no estimate is possible.

| Basis | When | Seconds (per assumption) |
|---|---|---|
| metadata | no rewrite, no scan | fixed 0.001 / 0.005 / 0.05 |
| scan | scans_table, not a rewrite, not an index build | metadata + table_bytes / scan rate |
| index_build | CREATE INDEX, REINDEX, ADD UNIQUE/PRIMARY KEY/EXCLUDE | metadata + table_bytes / index_build rate |
| rewrite | rewrites_table is True or unknown | metadata + table_bytes / rewrite rate + index_bytes / index_rebuild rate |

Assumptions (all user-configurable via `Assumptions`/`Rate`; MB = 10^6 bytes; low uses the fast
rate, high the slow rate):

| Name | fast / likely / slow (MB/s) | Meaning |
|---|---|---|
| scan | 400 / 150 / 50 | sequential read plus per-row check |
| rewrite | 100 / 40 / 10 | heap copy under ACCESS EXCLUSIVE |
| index_build | 60 / 25 / 6 | heap bytes processed per second in a build |
| index_rebuild | 40 / 15 / 5 | existing index bytes rebuilt after a rewrite |
| metadata | 1 ms / 5 ms / 50 ms | catalog-only change, once the lock is granted |
| concurrent_factor | 2.0 | CONCURRENTLY operations take this multiple (extra passes) |

The defaults are round-number guesses for a modest cloud SSD VM, chosen only so the ranges are wide
and monotonic. They were not derived from a benchmark. Known gaps: time waiting to acquire the lock
(lock queue, long-running transactions) is not included; caches, I/O contention, WAL, constraint
check cost, column width, TOAST, parallel index builds and hardware are not modelled; a missing
table gives no estimate; an unknown rewrite is costed as a rewrite; CONCURRENTLY durations are
elapsed time, not blocking time. Invariants (tested): `0 <= low <= likely <= high`, and every value
is non-decreasing in table bytes and index bytes.

### CLI
`pg-blast-radius analyze migration.sql --snapshot snap.json [--pg-version N] [--format text|json]`
Exit code 0 on success, 2 on bad input (missing file, bad snapshot, bad version). Text output labels
every figure "estimate (assumed throughput, not measured)". JSON output has `"disclaimer"`,
`"pg_version"` and an `"operations"` list with kind, table, lock, rewrites_table, scans_table,
notes and `estimate` (`low`, `likely`, `high`, `basis` or null).

### Validation plan
`bench/validate.py` creates a synthetic table in a throwaway Postgres container (Docker), runs a
migration, measures the time ACCESS EXCLUSIVE is held (via a blocked probe query), and prints it
next to the model range. Status: written, non-Docker parts tested, never run so far.
