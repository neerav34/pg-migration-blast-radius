"""Compare the hold-time model with measured time on a throwaway Postgres (needs Docker).

    python -m bench.validate [--mb 200] [--pg 16]

Creates synthetic table `bench_t`, runs each migration below inside a DO block (so the lock is held
exactly for the statement), and prints measured seconds next to the model's low/likely/high.
CONCURRENTLY statements are excluded (they cannot run inside DO). Results are printed, never
stored: only numbers you ran yourself belong in the README.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time

from pg_blast_radius import analyze
from pg_blast_radius.holdtime import Assumptions, Estimate, estimate_operation
from pg_blast_radius.snapshot import Index, Table

ROW_BYTES = 100  # rough: ~64 byte payload + tuple header; only used to size the table
MIGRATIONS = [
    "ALTER TABLE bench_t ALTER COLUMN a SET NOT NULL",
    "CREATE INDEX bench_idx ON bench_t (b)",
    "ALTER TABLE bench_t ADD COLUMN c double precision DEFAULT random()",
    "ALTER TABLE bench_t DROP COLUMN c",
]
_NOTICE = re.compile(r"HOLD_SECONDS=([0-9.]+)")


def rows_for_mb(mb: int) -> int:
    return max(1, mb * 1_000_000 // ROW_BYTES)


def wrap_timed(stmt: str) -> str:
    """DO block that prints how long `stmt` ran inside Postgres."""
    q = stmt.replace("'", "''")
    return (
        "DO $$ DECLARE t0 timestamptz := clock_timestamp(); BEGIN "
        f"EXECUTE '{q}'; "
        "RAISE NOTICE 'HOLD_SECONDS=%', extract(epoch FROM clock_timestamp() - t0); END $$;"
    )


def parse_hold_seconds(output: str) -> float | None:
    m = _NOTICE.search(output)
    return float(m.group(1)) if m else None


def verdict(measured: float, est: Estimate) -> str:
    if measured < est.low:
        return "BELOW model range (model too slow)"
    if measured > est.high:
        return "ABOVE model range (model too fast)"
    return "inside model range"


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def _psql(name: str, sql: str) -> str:
    r = subprocess.run(
        ["docker", "exec", name, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-c", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout + r.stderr


def run(mb: int, pg: int) -> int:
    name = f"pgbr-validate-{int(time.time())}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=x"]
        + [f"postgres:{pg}"],
        check=True,
        capture_output=True,
    )
    try:
        for _ in range(60):
            if (
                subprocess.run(
                    ["docker", "exec", name, "pg_isready"], capture_output=True
                ).returncode
                == 0
            ):
                break
            time.sleep(1)
        time.sleep(2)
        n = rows_for_mb(mb)
        _psql(
            name,
            "CREATE TABLE bench_t AS SELECT g AS a, g AS b, repeat('x', 64) AS pad "
            f"FROM generate_series(1, {n}) g; VACUUM ANALYZE bench_t;",
        )
        size = int(_psql(name, "SELECT pg_table_size('bench_t')").split()[2])
        print(f"synthetic table: {n} rows, {size} bytes. Model is NOT validated; compare below.")
        table = Table("public.bench_t", n, size, (Index("none", 0),))
        for stmt in MIGRATIONS:
            (op,) = analyze(stmt + ";", pg)
            est = estimate_operation(op, table, Assumptions()).estimate
            got = parse_hold_seconds(_psql(name, wrap_timed(stmt)))
            if est is None or got is None:
                print(f"{stmt}: no comparison")
                continue
            print(
                f"{stmt}\n  measured {got:.3f}s | model {est.low:.3f}/{est.likely:.3f}/"
                f"{est.high:.3f}s | {verdict(got, est)}"
            )
        return 0
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--mb", type=int, default=200)
    p.add_argument("--pg", type=int, default=16)
    args = p.parse_args(argv)
    if not docker_available():
        print("Docker is not available: nothing was run. The model is NOT validated.")
        return 3
    return run(args.mb, args.pg)


if __name__ == "__main__":
    sys.exit(main())
