"""Observe lock-queue pile-up on a real Postgres (needs Docker): one experiment, not a benchmark.

    python -m bench.pileup [--image postgres:16.11] [--hold 5]

A holds ACCESS SHARE in a long transaction (t=0 .. hold); B runs ALTER TABLE ADD COLUMN (ACCESS
EXCLUSIVE, milliseconds of work) at t=1; C fires a SELECT every 0.25 s from t=0.5, each in its own
process. Writes bench/results/pileup.json/.md.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
from typing import Any

from bench import validate

PSQL = ["docker", "exec", "-i"]


def phase_stats(
    probes: list[tuple[float, float]], b_start: float, a_end: float
) -> dict[str, dict[str, float]]:
    """Group (start, latency) probes by when they were issued relative to B and A's end."""
    groups: dict[str, list[float]] = {"before_B": [], "queued_behind_B": [], "after_A_ends": []}
    for start, lat in probes:
        key = (
            "before_B"
            if start < b_start
            else "queued_behind_B"
            if start < a_end
            else "after_A_ends"
        )
        groups[key].append(lat)
    return {
        k: {"n": len(v), "median_s": statistics.median(v), "max_s": max(v)}
        for k, v in groups.items()
        if v
    }


def run(image: str, hold: int) -> dict[str, Any]:
    name = validate.start(image)
    try:
        validate.psql(name, "CREATE TABLE t AS SELECT g AS a FROM generate_series(1,1000) g;")

        def spawn(sql: str) -> subprocess.Popen[bytes]:
            cmd = [*PSQL, name, "psql", "-U", "postgres", "-c", sql]
            return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        t0 = time.monotonic()
        a = spawn(f"BEGIN; SELECT count(*) FROM t; SELECT pg_sleep({hold}); COMMIT;")
        time.sleep(1 - (time.monotonic() - t0))
        b_start = time.monotonic() - t0
        b = spawn("ALTER TABLE t ADD COLUMN x int")
        probes: list[tuple[float, float]] = []
        threads = []

        def probe(issued: float) -> None:
            s = time.monotonic()
            spawn("SELECT count(*) FROM t").wait()
            probes.append((issued, time.monotonic() - s))

        n = int((hold + 3) / 0.25)
        for i in range(n):
            issued = time.monotonic() - t0
            th = threading.Thread(target=probe, args=(issued,))
            th.start()
            threads.append(th)
            time.sleep(max(0, 0.5 + 0.25 * i - (time.monotonic() - t0)))
        for th in threads:
            th.join()
        a.wait()
        b.wait()
        a_end = float(hold)
        # baseline: process start overhead with no contention, measured after the table is free
        s = time.monotonic()
        spawn("SELECT count(*) FROM t").wait()
        return {
            "image": image,
            "hold_s": hold,
            "b_start_s": b_start,
            "idle_probe_s": time.monotonic() - s,
            "phases": phase_stats(sorted(probes), b_start, a_end),
        }
    finally:
        validate.stop(name)


def render_markdown(res: dict[str, Any]) -> str:
    lines = [
        f"Pile-up experiment on `{res['image']}`: a transaction holds ACCESS SHARE for "
        f"{res['hold_s']} s; an ALTER TABLE ADD COLUMN is issued at t=1 s; a SELECT is issued "
        f"every 0.25 s. An uncontended SELECT process took {res['idle_probe_s']:.3f} s end to end.",
        "",
        "| probes issued | n | median latency s | max latency s |",
        "|---|---|---|---|",
    ]
    for k, v in res["phases"].items():
        lines.append(f"| {k} | {v['n']} | {v['median_s']:.3f} | {v['max_s']:.3f} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--image", default=validate.IMAGE)
    p.add_argument("--hold", type=int, default=5)
    args = p.parse_args(argv)
    if not validate.docker_available():
        print("Docker is not available: nothing was run.")
        return 3
    res = run(args.image, args.hold)
    (validate.RESULTS / "pileup.json").write_text(json.dumps(res, indent=1) + "\n")
    (validate.RESULTS / "pileup.md").write_text(render_markdown(res))
    print(render_markdown(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
