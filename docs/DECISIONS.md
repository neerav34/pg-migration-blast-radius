# Decisions

Where the spec was ambiguous or a judgement call was needed, the choice made and why.
All data is synthetic.

## D0. Prior art, and what is (and is not) new

Researched by web search in this session; claims about other tools are their own descriptions and
were not independently verified. strong_migrations, pg-osc and pgroll returned no useful search
results, so the notes on them below are from general knowledge and should be re-checked.

- **pgfence** (npm, MIT): reads migration SQL with libpg_query (Postgres's own parser), maps each
  statement to a lock mode, assigns a risk level that scales with table size when sizes are given,
  suggests safer rewrites, and has a "trace" mode that runs migrations on a real Postgres in Docker
  to verify its lock predictions. It already covers statement-to-lock mapping well.
- **Squawk** (Rust): linter with rules such as require-concurrent-index-creation and
  constraint-missing-not-valid. It flags unsafe patterns; it does not estimate duration.
- **strong_migrations** (Ruby/Rails): checks and blocks unsafe operations at migration time, with
  advice. Rails-only.
- **pg-osc / pgroll**: tools that *execute* low-lock schema changes (shadow table swap / expand and
  contract). They are an alternative way to run a change, not an estimator.
- **pglockanalyze** (Rust) and similar: execute the migration against a real database to observe
  locks.

Consequence: "statement X takes lock Y" is **not new**. Milestone 1 of this project is a small,
dependency-free reimplementation of that table, useful as the foundation and as a Python-native
option. What is intended to be new (milestones 2+), and is NOT built yet:

1. An **estimated lock hold time** (seconds) from a table-size snapshot, per statement, with the
   model and its error bars documented. Existing tools I found express size as a coarse risk level,
   not a duration. (I could not rule out that one exists; this is a gap in what I found.)
2. A **blast radius** from a traffic snapshot: which queries/tables get blocked, and for how long,
   including lock-queue pile-up behind a waiting ACCESS EXCLUSIVE.
3. Offline operation from a snapshot file, without a live database or Docker.

No accuracy claim will be made without a measured comparison against a real Postgres.

## D1. Hand-written classifier, no SQL parser dependency
The core is stdlib only. A full parser (libpg_query via pglast) is more exact but is a C extension
and a runtime dependency. Migration DDL uses a small, regular subset, so a statement splitter plus
anchored regexes over comment- and literal-masked text is enough for milestone 1. Cost: exotic
syntax is not recognised. Rule: anything unrecognised is reported as `UNKNOWN` (statement level) or
as worst case ACCESS EXCLUSIVE (unrecognised ALTER TABLE action), never silently safe.
Revisit if the mis-classification rate on real migration corpora is not small.

## D2. Supported Postgres versions
`pg_version` is an integer major, 11 to 18, default 16. Versions below 11 are rejected (ADD COLUMN
DEFAULT behaviour differs and they are out of support). Version-dependent rules:
- ADD COLUMN with a non-volatile DEFAULT: table rewrite before 11, metadata-only from 11.
- ATTACH PARTITION: ACCESS EXCLUSIVE on the parent before 12, SHARE UPDATE EXCLUSIVE from 12.
- DETACH PARTITION CONCURRENTLY: exists from 14; before that it is rejected as unsupported syntax
  and reported with ACCESS EXCLUSIVE.
- REINDEX CONCURRENTLY: from 12; before that the statement is reported as ACCESS EXCLUSIVE.
- SET NOT NULL scan skipping with a validated CHECK (col IS NOT NULL) exists from 12, but whether
  such a constraint exists cannot be seen from one statement. Reported as a scan, with a note.

## D3. Lock level is per ALTER TABLE action, statement level is the strongest
`ALTER TABLE t ADD COLUMN a int, ALTER COLUMN b SET NOT NULL` yields two operations. Postgres takes
the strongest lock needed by any action; consumers should use the max.

## D4. Tri-state `rewrites_table`
`True` / `False` / `None` (cannot tell from SQL). Examples of `None`: ALTER COLUMN TYPE (depends on
the old type, which is not in the statement) and ADD COLUMN DEFAULT with an unrecognised function.
Later milestones treat `None` pessimistically.

## D5. Volatility of DEFAULT expressions
A small allow-list of known-volatile functions (random, gen_random_uuid, uuid_generate_v4, nextval,
clock_timestamp, timeofday, ...) gives `True`; a list of known-stable ones (now, current_*, ...)
gives `False`; any other function call gives `None`. `serial` types, identity columns and
`GENERATED ... STORED` always rewrite.

## D6. Statements that take no lock worth modelling
CREATE TABLE and DML/transaction control are reported as kind `CREATE_TABLE` (lock `None`) or
`UNKNOWN` (lock `None`). DML locks (ROW EXCLUSIVE) matter for backfills; deferred to milestone 2+.

## D7. DROP INDEX table
`DROP INDEX` names an index, not a table, and the index-to-table mapping is not in the SQL. The
operation has `table=None`; the snapshot (milestone 2) must resolve it.

## D8. Extra locks on a second table
ADD FOREIGN KEY also takes SHARE ROW EXCLUSIVE on the referenced table. This is reported in
`extra_locks`, not as a separate operation.

## D9. Statement splitting
Splits on `;` outside single quotes, double quotes, dollar quotes, `--` and `/* */` comments.
Nested block comments are supported. `E'...'` backslash escapes and psql meta commands are not
handled (logged limitation).

## D10. Prior-art re-check for hold-time estimation (milestone 2)
Re-searched the web (WebSearch, three queries, 2026-12) for any tool that ESTIMATES lock hold time or
migration duration from table size. Descriptions below are the tools' or third parties' own; I did
not install or run any of them.

- **pgfence**: takes a table-stats snapshot (`extract-stats`, from `pg_stat_user_tables`: rows,
  sizes) and raises or lowers a *risk level* by table size. Its newer "trace" mode runs the
  migration on a real Postgres in Docker, and one source says it reports a per-statement duration.
  That is a *measured* duration on a database you give it, not an offline model. I did not find a
  size-to-seconds formula. pgfence is the closest tool; it already does the size-aware part in
  tiers and the measured-trace part.
- **safe-migrate** (Rust crate): reads `pg_class.reltuples` and uses row-count thresholds for risk
  tiers. Tiers, not time.
- **Squawk, Atlas lint, strong_migrations**: rule/lint based; Atlas flags operations that rebuild
  the table. No duration estimates found.
- **Bytebase**: docs show "Expected duration" as a hand-written comment, not computed.
- **Supabase community**: a proposal to estimate lock time from row count; not a shipped feature.
- **pglockanalyze, pgroll, pg-osc, Xata**: not surfaced by search for this; Xata has a blog post on
  the lock queue but no estimator that I saw. Unchecked, not ruled out.

Conclusion: I found no shipped offline tool that converts a size snapshot into a seconds estimate
with a range, but absence from search results is weak evidence, and pgfence overlaps heavily (size
tiers plus measured traces). Positioning change: this project does NOT claim to be first or unique.
Its narrower offering is an explicit, user-tunable, documented throughput model giving a
low/likely/high seconds range offline. That range is an assumption-driven estimate until validated
(see D12).

## D11. Snapshot and model shape
Snapshot JSON v1: `{"version": 1, "tables": [{"name", "rows", "bytes", "indexes": [{"name",
"bytes"}], "partitions"?}]}`. Strict: unknown keys, wrong types, negative numbers, bools-as-ints
and duplicate names are errors. `partitions` (optional list of child names) is validated and
carried but not yet used by the model. Names are normalised (unquoted lowercase, `public.` default).
The model uses table bytes (not rows) for time; rows are carried for later use. Unrecognised or
missing tables give no estimate rather than a guess. Unknown rewrite (D4) is costed as a rewrite.

## D12. Validation status
No Docker in the development environment, so `bench/validate.py` is written but NOT run. The model
is NOT validated; every default throughput is a labelled assumption, not a measurement. The README
quotes no measured numbers.

## D13. Blast-radius model is assumption-driven, in ranges
Blocked traffic is derived from the lock conflict matrix and the hold-time estimate, so it inherits
D12: nothing here is measured or validated. Every output is a low/likely/high range. Queued queries
= qps x blocked seconds, with the stated simplifications (no retries, no client timeouts, no
randomness). I did not search for prior art for this milestone beyond D10; I make no uniqueness claim.

## D14. Lock-queue pile-up
A queued strong-lock request blocks later queries whose mode conflicts with it, so the blocked
window is wait + hold, not hold alone. Wait is low 0, likely the longest typical blocked query, high
a multiple of it or the user's known long transaction. The multiplier (10) and default query time
(50 ms) are guesses. `lock_timeout` caps the wait; the high case still counts the hold (upper
bound). Modes that block neither reads nor writes queue nothing, which is why CONCURRENTLY
operations show zero queued queries (they can still delay DDL and VACUUM; not modelled).

## D15. Traffic snapshot shape and pool flag
Traffic JSON v1 mirrors the table snapshot's strictness. Per-class rows are optional detail: they
supply durations and per-class counts, and may not exceed the table totals. The pool flag assumes
one connection per queued query and ignores connections already busy, so it can under-report; the
user supplies the limit and I do not guess one.

## D16. Suggestions are text, not verified
Only rewrites the classifier already encodes are suggested (CONCURRENTLY variants, NOT VALID then
VALIDATE, lock_timeout). They are labelled "not verified", have caveats noted (transaction block,
unique index), and are not re-run through the model. SET NOT NULL via a CHECK is a known pattern
but is not encoded in the classifier, so it is not suggested.

## D17. Calibration of default throughputs (milestone 4)
Measured on `postgres:16.11`, Docker VM with 2 CPUs and 2 GB RAM (Colima, arm64), tables of 500k
and 2M rows (55 MB and 219 MB), 5 repetitions per case, warm cache and VM-cold cache (Postgres
restarted and VM page cache dropped; the host's cache was not controlled). Pre-calibration results
are kept in `bench/results/*_v0.*`. With the original guesses the model was wrong in the slow
direction: 0 of 16 warm and 2 of 16 cold median results fell inside the low-high range (the two
were drop_column); the median was 0.035x to 0.20x of the model's likely value (the model was 5x
to 29x too slow).

Old to new (MB/s, fast/likely/slow): scan 400/150/50 to 4000/1700/50; index_build 60/25/6 to
800/350/6; rewrite 100/40/10 to 250/150/10; index_rebuild 40/15/5 to 300/150/5; metadata low
1 ms to 0.1 ms. Slow ends and the metadata high are unchanged because nothing here measured a slow
disk, a busy server or a large cold table. Likely was set near the VM-cold measurements and fast
near the warm ones.

Caveats, stated plainly: this is calibration on one small VM, so weak evidence. After calibration
all 32 median results are inside the range, but that is partly circular (the numbers were fitted to
this data), and the high end is 13x to 128x above the measured medians, so "inside" is a weak
statement. The calibrated likely is within 0.44x to 2.04x of the measured median (excluding
drop_column). A production disk, a table larger than RAM, concurrent load or a different CPU will
differ; the tool is more likely to under-estimate there than before. Rewrite cases measured
ALTER TYPE and volatile ADD COLUMN only, with one primary-key index. Scan cases measured SET NOT
NULL, ADD CHECK, VALIDATE CONSTRAINT; no FK validation, no wide or TOASTed rows. One warm repetition
(add_unique, 2M rows) reports 999.7 s, which is impossible for that run; I believe a VM clock jump.
It is kept in the results file rather than removed; the median is unaffected.

## D18. Lock rule table validated on PG 14, 15, 16 and 17
`bench/validate_locks.py` ran 38 statements on postgres:16.11, reading pg_locks for the strongest
mode this backend holds on the table (and on the referenced table for foreign keys) and
pg_class.relfilenode before and after for rewrites. Result: 38 of 38 matched; no classifier change
was needed. Two statements (CREATE INDEX CONCURRENTLY, REINDEX TABLE CONCURRENTLY) cannot run in a
transaction and were observed by polling pg_locks from a second session while a slow index
expression kept them running. TRUNCATE changes relfilenode but copies no data, so the rewrite
comparison is skipped for it (relfilenode_changed is still reported as true).
Not validated: VACUUM, VACUUM FULL, DROP INDEX CONCURRENTLY, DETACH PARTITION CONCURRENTLY,
REFRESH MATERIALIZED VIEW CONCURRENTLY, and the scan flags (not observable through locks).
Postgres 11 to 13 and 18 rules are unchecked.
The same 38 statements were later run on the `postgres:14`, `postgres:15` and `postgres:17` images
(floating major tags, so whichever minor was current on 2026-12-25; no digest recorded): 38 of 38
matched on each, no rule change (bench/results/locks_pg14.md, locks_pg15.md, locks_pg17.md). The
table sizes and statement set are the same small ones as on 16.11, so this says nothing about wider
tables or larger row counts.
This supersedes the "not validated against a live server" statements for the listed cases only.

## D19. Pile-up experiment
`bench/pileup.py`: one transaction holds ACCESS SHARE for 5 s, an ALTER TABLE ADD COLUMN (milliseconds of
work) is issued at 1 s, and a SELECT is issued every 0.25 s. Probes issued after the ALTER waited
a median 1.9 s (max 4.2 s) until the holder committed, although the ALTER itself needs only
milliseconds; probes after the holder committed took 0.08 s. This matches the model's qualitative
claim (blocked window is wait plus hold, not hold alone) but is one run on one VM and does not test
the wait or multiplier defaults (10x, 50 ms), the connection-pool flag, or lock_timeout. The script
starts its probes after issuing the ALTER, so there is no pre-ALTER probe group (a plain SELECT is
not blocked by ACCESS SHARE anyway). The blast-radius numbers remain assumption-driven.
