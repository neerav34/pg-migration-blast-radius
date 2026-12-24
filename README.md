# pg-migration-blast-radius

Estimate what a Postgres migration locks, and for roughly how long, from a table-size snapshot.
**Early work: milestones 1 to 4.** Hold-time throughputs were calibrated, and the lock rules checked,
on `postgres:16.11` in one small Docker VM (see Validation below). They are estimates, not
guarantees for your server.

The original goal was "Measure how long a Postgres migration really locks production, and verify a
safer rewrite". The tool does not measure your server and does not verify rewrites, so the tagline
is reworded (D10, D12 in [docs/DECISIONS.md](docs/DECISIONS.md)). `bench/validate.py` measures
synthetic tables on a throwaway Postgres in Docker.

This is not the first tool to look at table size: pgfence already scales risk by size and has a
trace mode that measures on a real database, and others map statements to locks (pgfence, Squawk,
strong_migrations). What this adds is small: an offline seconds range (low/likely/high) from
user-tunable, documented throughput assumptions. Milestone 3 adds a blast-radius range (queries queued behind the lock, including lock-queue pile-up) from a traffic file you supply; its waits and multipliers are assumptions, checked only by one qualitative pile-up run.

```console
$ pg-blast-radius analyze migration.sql --snapshot snap.json [--pg-version 16] [--format json]
    [--traffic traffic.json [--max-connections N] [--lock-timeout SECONDS] [--long-txn SECONDS]]
```
Snapshot and traffic formats and every model assumption: [docs/SPEC.md](docs/SPEC.md).

```python
from pg_blast_radius import analyze

for op in analyze(
    """
    CREATE INDEX idx_users_email ON users (email);
    ALTER TABLE users ADD COLUMN token uuid DEFAULT gen_random_uuid();
""",
    pg_version=16,
):
    print(op.kind, op.lock.name, "rewrite=", op.rewrites_table, "blocks_writes=", op.blocks_writes)
# CREATE_INDEX SHARE rewrite= False blocks_writes= True
# ADD_COLUMN ACCESS_EXCLUSIVE rewrite= True blocks_writes= True
```

- Install from a clone: `pip install -e ".[dev]"`. Python 3.10+, no runtime dependencies.
- Rule table and API: [docs/SPEC.md](docs/SPEC.md).
- Limits: the blast radius is a range from guessed defaults (wait times, 10x long-transaction multiplier) and your own qps figures; retries, timeouts and already-busy connections are not modelled. Rewrite suggestions are text only and not verified. A hand-written classifier, not a full SQL parser. Unrecognised statements are reported as
  `UNKNOWN`; unrecognised ALTER TABLE actions are assumed ACCESS EXCLUSIVE. The rules are encoded
  from the PostgreSQL manual; 38 statements were checked against postgres 14, 15, 16.11 and 17 (see Validation); other majors are not checked.

## Validation

Reproduce with Docker: `python -m bench.validate`, `python -m bench.validate --cold`,
`python -m bench.validate_locks`, `python -m bench.pileup`. Synthetic data only. The text between
the markers below is the generated content of `bench/results/*.md` (checked by
`tests/test_readme_claims.py`); nothing else in this README quotes a measurement. Limits: one small
VM, one Postgres version, two table sizes, narrow rows, no concurrent load, and the model's defaults
were fitted to these same runs (D17), so agreement with them is weak evidence. Details and every
caveat: [docs/DECISIONS.md](docs/DECISIONS.md) D17 to D19.

<!-- validation:start -->
Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 5 repetitions on a freshly built synthetic table, table in cache (just built and vacuumed); seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 500000 | 55099392 | 0.0189 (0.0179-0.0193) | 0.014/0.037/1.152 | inside |
| add_check | 500000 | 55099392 | 0.0186 (0.0184-0.0198) | 0.014/0.037/1.152 | inside |
| validate_constraint | 500000 | 55099392 | 0.0184 (0.0180-0.0193) | 0.014/0.037/1.152 | inside |
| create_index | 500000 | 55099392 | 0.0757 (0.0705-0.0960) | 0.069/0.162/9.233 | inside |
| add_unique | 500000 | 55099392 | 0.0719 (0.0683-0.0872) | 0.069/0.162/9.233 | inside |
| add_column_volatile | 500000 | 55099392 | 0.3467 (0.3195-0.3925) | 0.258/0.447/7.811 | inside |
| alter_type_bigint | 500000 | 55099392 | 0.2813 (0.2695-0.2878) | 0.258/0.447/7.811 | inside |
| drop_column | 500000 | 55099392 | 0.0004 (0.0003-0.0004) | 0.000/0.005/0.050 | inside |
| set_not_null | 2000000 | 218718208 | 0.0744 (0.0721-0.0819) | 0.055/0.134/4.424 | inside |
| add_check | 2000000 | 218718208 | 0.0815 (0.0777-0.1061) | 0.055/0.134/4.424 | inside |
| validate_constraint | 2000000 | 218718208 | 0.0886 (0.0827-0.0983) | 0.055/0.134/4.424 | inside |
| create_index | 2000000 | 218718208 | 0.4273 (0.3893-1.5297) | 0.273/0.630/36.503 | inside |
| add_unique | 2000000 | 218718208 | 0.4082 (0.3794-999.7131) | 0.273/0.630/36.503 | inside |
| add_column_volatile | 2000000 | 218718208 | 2.2992 (1.6890-2.9135) | 1.025/1.763/30.912 | inside |
| alter_type_bigint | 2000000 | 218718208 | 1.8831 (1.7628-2.5202) | 1.025/1.763/30.912 | inside |
| drop_column | 2000000 | 218718208 | 0.0007 (0.0005-0.0011) | 0.000/0.005/0.050 | inside |

Measured on `postgres:16.11` (PostgreSQL 16.11 (Debian 16.11-1.pgdg13+1)), digest `postgres@sha256:468e1f126ca5af849799cda06ac9b03d8090aae9fa5163408b3e8da44fad0702`, in a Docker VM with 2 CPUs, 2053644288 bytes RAM, aarch64. Each case: 5 repetitions on a freshly built synthetic table, Postgres restarted and VM page cache dropped first (host cache not controlled); seconds are the lock-held time of the statement. One small VM: absolute seconds will differ elsewhere.

| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | median vs model |
|---|---|---|---|---|---|
| set_not_null | 500000 | 55099392 | 0.0340 (0.0314-0.0400) | 0.014/0.037/1.152 | inside |
| add_check | 500000 | 55099392 | 0.0358 (0.0337-0.0376) | 0.014/0.037/1.152 | inside |
| validate_constraint | 500000 | 55099392 | 0.0320 (0.0310-0.0482) | 0.014/0.037/1.152 | inside |
| create_index | 500000 | 55099392 | 0.0938 (0.0890-0.1138) | 0.069/0.162/9.233 | inside |
| add_unique | 500000 | 55099392 | 0.0889 (0.0867-0.0924) | 0.069/0.162/9.233 | inside |
| add_column_volatile | 500000 | 55099392 | 0.3197 (0.3108-0.3393) | 0.258/0.447/7.811 | inside |
| alter_type_bigint | 500000 | 55099392 | 0.3001 (0.2949-0.3040) | 0.258/0.447/7.811 | inside |
| drop_column | 500000 | 55099392 | 0.0031 (0.0027-0.0068) | 0.000/0.005/0.050 | inside |
| set_not_null | 2000000 | 218718208 | 0.1862 (0.1707-0.3393) | 0.055/0.134/4.424 | inside |
| add_check | 2000000 | 218718208 | 0.2726 (0.2454-1.0166) | 0.055/0.134/4.424 | inside |
| validate_constraint | 2000000 | 218718208 | 0.2365 (0.1303-0.2708) | 0.055/0.134/4.424 | inside |
| create_index | 2000000 | 218718208 | 0.5484 (0.4876-0.7016) | 0.273/0.630/36.503 | inside |
| add_unique | 2000000 | 218718208 | 0.4594 (0.4036-0.5180) | 0.273/0.630/36.503 | inside |
| add_column_volatile | 2000000 | 218718208 | 2.2197 (1.7344-2.8643) | 1.025/1.763/30.912 | inside |
| alter_type_bigint | 2000000 | 218718208 | 2.0009 (1.8693-2.1814) | 1.025/1.763/30.912 | inside |
| drop_column | 2000000 | 218718208 | 0.0110 (0.0095-0.0336) | 0.000/0.005/0.050 | inside |

Lock rule check on `postgres:16.11`: 38 statements, 38 matched, 0 mismatched.

| case | predicted lock | actual lock | table rewritten (relfilenode) | result |
|---|---|---|---|---|
| add_column_plain | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_column_const_default | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_column_volatile | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| add_column_serial | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| add_column_identity | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| add_column_stored | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| drop_column | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| rename_column | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| set_default | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| drop_not_null | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| set_not_null | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| alter_type_int_bigint | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| alter_type_varchar_widen | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_check | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_check_not_valid | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| validate_constraint | SHARE_UPDATE_EXCLUSIVE | SHARE_UPDATE_EXCLUSIVE | false | match |
| drop_constraint | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_fk | SHARE_ROW_EXCLUSIVE | SHARE_ROW_EXCLUSIVE | false | match |
| add_fk_not_valid | SHARE_ROW_EXCLUSIVE | SHARE_ROW_EXCLUSIVE | false | match |
| add_unique | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_primary_key | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| add_unique_using_index | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| create_index | SHARE | SHARE | false | match |
| create_unique_index | SHARE | SHARE | false | match |
| drop_index | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| reindex_table | SHARE | SHARE | false | match |
| truncate | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| drop_table | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | n/a | match |
| create_trigger | SHARE_ROW_EXCLUSIVE | SHARE_ROW_EXCLUSIVE | false | match |
| enable_trigger | SHARE_ROW_EXCLUSIVE | SHARE_ROW_EXCLUSIVE | false | match |
| set_storage_param | SHARE_UPDATE_EXCLUSIVE | SHARE_UPDATE_EXCLUSIVE | false | match |
| set_statistics | SHARE_UPDATE_EXCLUSIVE | SHARE_UPDATE_EXCLUSIVE | false | match |
| attach_partition | SHARE_UPDATE_EXCLUSIVE | SHARE_UPDATE_EXCLUSIVE | false | match |
| detach_partition | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | false | match |
| cluster | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| refresh_matview | ACCESS_EXCLUSIVE | ACCESS_EXCLUSIVE | true | match |
| create_index_concurrently | SHARE_UPDATE_EXCLUSIVE | SHARE_UPDATE_EXCLUSIVE | n/a | match |
| reindex_table_concurrently | SHARE_UPDATE_EXCLUSIVE | SHARE_UPDATE_EXCLUSIVE | n/a | match |

Pile-up experiment on `postgres:16.11`: a transaction holds ACCESS SHARE for 5 s; an ALTER TABLE ADD COLUMN is issued at t=1 s; a SELECT is issued every 0.25 s. An uncontended SELECT process took 0.100 s end to end.

| probes issued | n | median latency s | max latency s |
|---|---|---|---|
| queued_behind_B | 19 | 1.907 | 4.153 |
| after_A_ends | 13 | 0.077 | 0.208 |
<!-- validation:end -->
