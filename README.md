# pg-migration-blast-radius

Estimate what a Postgres migration locks, and for roughly how long, from a table-size snapshot.
**Early work: milestones 1 to 3.** The hold times are *estimates from assumed throughputs*, not
measurements, and the model has **not yet been validated** against a real Postgres.

The original goal was "Measure how long a Postgres migration really locks production, and verify a
safer rewrite". That is not accurate yet: nothing here measures a real server or verifies rewrites,
so the tagline is reworded (see D10 and D12 in [docs/DECISIONS.md](docs/DECISIONS.md)).
`bench/validate.py` is the planned measurement; it needs Docker and has not been run.

This is not the first tool to look at table size: pgfence already scales risk by size and has a
trace mode that measures on a real database, and others map statements to locks (pgfence, Squawk,
strong_migrations). What this adds is small: an offline seconds range (low/likely/high) from
user-tunable, documented throughput assumptions. Milestone 3 adds a blast-radius range (queries queued behind the lock, including lock-queue pile-up) from a traffic file you supply; it is built on the same unvalidated assumptions.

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
  from the PostgreSQL manual and tested against that encoding, not yet against a live server.
