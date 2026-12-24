"""Compare the hold-time model with measured time on a throwaway Postgres (needs Docker).

    python -m bench.validate [--rows 500000 2000000] [--reps 5] [--image postgres:16.11]

For each size, each case runs `--reps` times on a freshly built synthetic table; the statement runs
inside a DO block so the timer covers exactly the time the lock is held (not the wait). Writes
bench/results/validate_<warm|cold>.json/.md (synthetic data only). The README quotes
only that generated markdown. CONCURRENTLY statements cannot run inside DO and are excluded.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from pg_blast_radius import analyze
from pg_blast_radius.holdtime import Assumptions, Estimate, estimate_operation
from pg_blast_radius.snapshot import Index, Table

RESULTS = Path(__file__).parent / "results"
IMAGE = "postgres:16.11"
# (name, untimed setup, timed statement)
CASES = [
    ("set_not_null", "", "ALTER TABLE bench_t ALTER COLUMN b SET NOT NULL"),
    ("add_check", "", "ALTER TABLE bench_t ADD CONSTRAINT ck CHECK (b >= 0)"),
    (
        "validate_constraint",
        "ALTER TABLE bench_t ADD CONSTRAINT ck CHECK (b >= 0) NOT VALID",
        "ALTER TABLE bench_t VALIDATE CONSTRAINT ck",
    ),
    ("create_index", "", "CREATE INDEX bench_idx ON bench_t (b)"),
    ("add_unique", "", "ALTER TABLE bench_t ADD CONSTRAINT uq UNIQUE (b)"),
    (
        "add_column_volatile",
        "",
        "ALTER TABLE bench_t ADD COLUMN c double precision DEFAULT random()",
    ),
    ("alter_type_bigint", "", "ALTER TABLE bench_t ALTER COLUMN b TYPE bigint"),
    ("drop_column", "", "ALTER TABLE bench_t DROP COLUMN pad"),
]
MODES = {
    "warm": "table in cache (just built and vacuumed)",
    "cold": "Postgres restarted and VM page cache dropped first (host cache not controlled)",
}
_NOTICE = re.compile(r"HOLD_SECONDS=([0-9.]+)")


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
    """'below' means the measurement is under the model's low (model too slow)."""
    if measured < est.low:
        return "below"
    return "above" if measured > est.high else "inside"


def summarize(times: list[float]) -> dict[str, float]:
    return {"median": statistics.median(times), "min": min(times), "max": max(times)}


def fresh_table_sql(rows: int, setup: str) -> str:
    return (
        "DROP TABLE IF EXISTS bench_t; CREATE TABLE bench_t AS SELECT g AS a, g AS b, "
        f"repeat('x', 64) AS pad FROM generate_series(1, {rows}) g; "
        f"ALTER TABLE bench_t ADD PRIMARY KEY (a); {setup}; VACUUM ANALYZE bench_t;"
    )


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def psql(name: str, sql: str, flags: tuple[str, ...] = ()) -> str:
    """Run SQL through psql's stdin; returns stdout+stderr (NOTICEs are on stderr)."""
    r = subprocess.run(
        ["docker", "exec", "-i", name, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", *flags],
        input=sql,
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout + r.stderr


def start(image: str) -> str:
    name = f"pgbr-validate-{int(time.time())}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=x", image],
        check=True,
        capture_output=True,
    )
    try:
        wait_ready(name)
    except RuntimeError:
        stop(name)
        raise
    return name


def wait_ready(name: str) -> None:
    for _ in range(90):
        r = subprocess.run(
            ["docker", "exec", name, "psql", "-U", "postgres", "-c", "select 1"],
            capture_output=True,
        )
        if r.returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("postgres did not start")


def go_cold(name: str, image: str) -> None:
    """Checkpoint, restart Postgres (empties shared_buffers), drop the VM page cache.

    The host's own cache is not controlled, so 'cold' means cold for the VM only.
    """
    psql(name, "CHECKPOINT;")
    subprocess.run(["docker", "restart", name], check=True, capture_output=True)
    wait_ready(name)
    subprocess.run(  # throwaway privileged container; only writes the VM's drop_caches knob
        ["docker", "run", "--rm", "--privileged", "--name", "pgbr-dropcache", "--entrypoint", "sh"]
        + [image, "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"],
        check=True,
        capture_output=True,
    )


def stop(name: str) -> None:
    subprocess.run(["docker", "stop", name], capture_output=True)


def environment(name: str, image: str) -> dict[str, Any]:
    info = subprocess.run(
        ["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}} {{.Architecture}}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    digest = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", image],
        capture_output=True,
        text=True,
    ).stdout.strip()
    ver = psql(name, "SELECT version();", ("-At",)).strip()
    return {
        "image": image,
        "image_digest": digest,
        "server_version": ver,
        "vm_cpus": int(info[0]),
        "vm_mem_bytes": int(info[1]),
        "vm_arch": info[2],
        "note": "one small Docker VM (Colima, arm64 Mac); absolute seconds differ elsewhere",
    }


def run(rows_list: list[int], reps: int, image: str, cold: bool) -> dict[str, Any]:
    name = start(image)
    try:
        pg = int(image.split(":")[1].split(".")[0])
        out: dict[str, Any] = {
            "env": environment(name, image),
            "reps": reps,
            "mode": "cold" if cold else "warm",
            "cases": [],
        }
        for rows in rows_list:
            for case, setup, stmt in CASES:
                times: list[float] = []
                for _ in range(reps):
                    psql(name, fresh_table_sql(rows, setup))
                    if cold:
                        go_cold(name, image)
                    sizes = psql(
                        name,
                        "SELECT pg_table_size('bench_t'), pg_indexes_size('bench_t');",
                        ("-At", "-F", " "),
                    ).split()
                    got = parse_hold_seconds(psql(name, wrap_timed(stmt)))
                    if got is None:
                        raise RuntimeError(f"no timing for {case}")
                    times.append(got)
                tbytes, ibytes = int(sizes[0]), int(sizes[1])
                (op,) = analyze(stmt + ";", pg)
                table = Table("public.bench_t", rows, tbytes, (Index("pk", ibytes),))
                est = estimate_operation(op, table, Assumptions()).estimate
                assert est is not None
                s = summarize(times)
                out["cases"].append(
                    {
                        "case": case,
                        "statement": stmt,
                        "rows": rows,
                        "table_bytes": tbytes,
                        "index_bytes": ibytes,
                        "basis": est.basis,
                        "times": times,
                        **s,
                        "model": [est.low, est.likely, est.high],
                        "verdict": verdict(s["median"], est),
                        "median_over_likely": s["median"] / est.likely,
                    }
                )
                print(case, rows, f"median {s['median']:.3f}s", out["cases"][-1]["verdict"])
        return out
    finally:
        stop(name)  # container was started with --rm


def render_markdown(res: dict[str, Any]) -> str:
    e = res["env"]
    lines = [
        f"Measured on `{e['image']}` ({e['server_version'].split(' on ')[0]}), digest "
        f"`{e['image_digest']}`, in a Docker VM with {e['vm_cpus']} CPUs, "
        f"{e['vm_mem_bytes']} bytes RAM, {e['vm_arch']}. Each case: {res['reps']} repetitions on a "
        f"freshly built synthetic table, {MODES[res['mode']]}; seconds are the lock-held time "
        "of the statement. One small VM: absolute seconds will differ elsewhere.",
        "",
        "| case | rows | table bytes | measured median (min-max) s | model low/likely/high s | "
        "median vs model |",
        "|---|---|---|---|---|---|",
    ]
    for c in res["cases"]:
        lo, mid, hi = c["model"]
        lines.append(
            f"| {c['case']} | {c['rows']} | {c['table_bytes']} | {c['median']:.4f} "
            f"({c['min']:.4f}-{c['max']:.4f}) | {lo:.3f}/{mid:.3f}/{hi:.3f} | {c['verdict']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--rows", type=int, nargs="+", default=[500_000, 2_000_000])
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--image", default=IMAGE)
    p.add_argument("--cold", action="store_true", help="restart Postgres and drop caches per rep")
    args = p.parse_args(argv)
    if not docker_available():
        print("Docker is not available: nothing was run. The model is NOT validated.")
        return 3
    res = run(args.rows, args.reps, args.image, args.cold)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"validate_{res['mode']}.json").write_text(json.dumps(res, indent=1) + "\n")
    (RESULTS / f"validate_{res['mode']}.md").write_text(render_markdown(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
