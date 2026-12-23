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
