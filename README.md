# pg-migration-blast-radius

Offline, dependency-free estimate of what a Postgres migration locks. **Early work: milestone 1
only.** It tells you the table-level lock each statement takes and whether it rewrites or scans the
table. It does not yet estimate how long a lock is held or which queries get blocked.

Mapping a statement to a lock is already done well by other tools (pgfence, Squawk,
strong_migrations); see [docs/DECISIONS.md](docs/DECISIONS.md) for an honest comparison. The goal
of this project is the next layer: hold-time estimates from a table-size snapshot, and blocked
queries from a traffic snapshot. Neither exists here yet.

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
- Limits: a hand-written classifier, not a full SQL parser. Unrecognised statements are reported as
  `UNKNOWN`; unrecognised ALTER TABLE actions are assumed ACCESS EXCLUSIVE. The rules are encoded
  from the PostgreSQL manual and tested against that encoding, not yet against a live server.
