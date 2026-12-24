# Spec

Status: milestones 1 (classification), 2 (snapshot, hold-time model, CLI) and 3 (traffic snapshot, blast radius). Later milestones are listed at the end and are not implemented.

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

Sources: the PostgreSQL manual, "Explicit Locking" and the ALTER TABLE notes. The table was checked for 38 statements on postgres 16.11 (bench/results/locks.md) and on the `postgres:14`, `postgres:15` and `postgres:17` images (bench/results/locks_pg14.md, _pg15.md, _pg17.md; D18);
other majors (11-13, 18) and unlisted statements remain unit-test-only.

## Non-goals for milestone 1 (superseded in part by milestone 2 below)
Hold-time estimates, traffic/blast-radius, CLI, snapshot format, rewrite suggestions.

## Later milestones
2. Table-size snapshot format and the hold-time model with documented assumptions.
3. Traffic snapshot, blocked-query report including lock-queue pile-up (done, below).
4. A measured validation against a real Postgres (done, see Validation below and D17-D19).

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
**These are estimates. The fast/likely throughputs were calibrated on one small VM in milestone 4
(D17); the slow ends and the metadata high are still unmeasured guesses.** `estimate_operation(op, table, assumptions)` returns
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
| scan | 4000 / 1700 / 50 | sequential read plus per-row check |
| rewrite | 250 / 150 / 10 | heap copy under ACCESS EXCLUSIVE |
| index_build | 800 / 350 / 6 | heap bytes processed per second in a build |
| index_rebuild | 300 / 150 / 5 | existing index bytes rebuilt after a rewrite |
| metadata | 0.1 ms / 5 ms / 50 ms | catalog-only change, once the lock is granted |
| concurrent_factor | 2.0 | CONCURRENTLY operations take this multiple (extra passes) |

The fast/likely defaults come from measurements on one 2-CPU, 2 GB Docker VM with a warm or
VM-cold cache (D17); the slow defaults are unmeasured guesses. Real disks, larger tables and busy servers can be much slower. Known gaps: time waiting to acquire the lock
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

### Validation
`bench/validate.py` (hold time, warm and `--cold`), `bench/validate_locks.py` (lock rule table) and
`bench/pileup.py` (queueing) run on a throwaway `postgres:16.11` in Docker and write generated
results to `bench/results/`. Method, numbers and limits: README "Validation" and D17-D19.

## Milestone 3: traffic snapshot and blast radius

### Traffic snapshot (version 1, synthetic or user-exported)
```json
{"version": 1, "tables": [
  {"name": "public.users", "reads_qps": 200, "writes_qps": 20,
   "classes": [{"name": "by_id", "kind": "read", "qps": 150, "duration_ms": 3}]}]}
```
`classes` (each with `name`, `kind` of `read` or `write`, `qps`, optional typical `duration_ms`) is
optional. Strict like the table snapshot (`SnapshotError`): unknown keys, wrong types, bools,
negative, NaN or infinite numbers, duplicate tables or classes, and class qps of a kind summing to
more than the table's `reads_qps`/`writes_qps` are errors. Table names are normalised the same way.

### Blast-radius model (`pg_blast_radius.blast`)
**Ranges from assumptions and your traffic numbers; not measured on a real server beyond one qualitative pile-up run (D13, D19).**
`blast_for_lock(lock, hold, table_traffic, assumptions)` returns, for one lock on one table, ranges
(`low`, `likely`, `high`, each non-negative and ordered) for lock wait, blocked window, queries
queued (reads, writes, per class) and optional pool-exhaustion and lock-timeout flags.
`blast_radius(estimates, traffic, assumptions)` applies it to every lock an operation takes (the
main table plus `extra_locks`, e.g. an FK's referenced table). Operations with no lock give no
entry; a missing hold estimate or a table absent from the traffic file gives an entry with no
numbers and a note.

Model, per lock:
1. Blocked classes come from the conflict matrix: reads if the mode conflicts with ACCESS SHARE,
   writes if it conflicts with ROW EXCLUSIVE. A mode that blocks neither (e.g. the SHARE UPDATE
   EXCLUSIVE taken by CONCURRENTLY operations) queues nothing.
2. Pile-up: the lock request first waits for conflicting queries already running. A waiting
   request makes later conflicting queries queue behind it, so they pile up during the wait too.
   Wait: low 0; likely the longest typical `duration_ms` among the blocked classes
   (`default_query_s`=0.05 s if none is given); high that times `long_txn_multiplier`=10, or the
   user's `long_txn_s` if larger. `lock_timeout_s` (user) caps the wait; `may_time_out` is set when
   the uncapped high wait exceeds it. The high case assumes the lock is acquired just before the
   timeout, so the hold is still counted (an upper bound).
3. Blocked window = wait + hold time (from the hold-time estimate, same low/likely/high).
4. Queued queries = qps x blocked window, per blocked class and in total. This ignores that
   arrivals are random, retries, client timeouts and the queue draining afterwards.
5. Pool: each queued query is assumed to hold one connection. `max_connections` (user) gives a
   low/likely/high flag when queued >= that limit; connections already in use are not counted, so
   this is a lower-bound style signal.

Assumptions (defaults are guesses): `default_query_s` 0.05, `long_txn_multiplier` 10. User input:
`long_txn_s`, `lock_timeout_s`, `max_connections`. Not modelled: each statement is treated as its
own transaction (a migration run in one transaction keeps earlier locks until commit); lock
escalation across statements; fast-path locks; autovacuum; replicas; statements that wait for old
snapshots (CONCURRENTLY builds). Tested properties: ranges ordered; non-decreasing in qps and in
hold time; no queries counted for a class the lock mode does not conflict with; read-only traffic
is unaffected by modes that do not block reads.

### Suggestions
`suggestions(op)` returns text only where the classifier already knows a rewrite, each prefixed
"Suggestion (not verified)": CREATE/DROP INDEX and REINDEX CONCURRENTLY, REFRESH MATERIALIZED VIEW
CONCURRENTLY, ADD CHECK/FOREIGN KEY as NOT VALID then VALIDATE CONSTRAINT (only when the original
scans the table), and `SET lock_timeout` for any lock that blocks reads or writes. Nothing is
checked against a database, and the blast radius of the rewrite is not recomputed.

### CLI
`analyze ... --traffic traffic.json [--max-connections N] [--lock-timeout SECONDS] [--long-txn SECONDS]`.
The last three require `--traffic` (exit 2 otherwise). Without `--traffic` the output is unchanged.
With it, text output gains a "Blast radius" section and JSON gains `blast_radius_disclaimer`,
`blast_radius_assumptions` and `blast_radius`: a list of entries with `statement`, `table`, `lock`,
`notes`, `suggestions`, `queued_queries` (null when not computable) and, when computable,
`blocks_reads`, `blocks_writes`, `lock_wait_s`, `blocked_s`, `reads_blocked`, `writes_blocked`,
`classes`, `may_exceed_lock_timeout`, `pool_exhaustion_risk`.
