"""Command line: pg-blast-radius analyze migration.sql --snapshot snap.json."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence

from .blast import BlastAssumptions, OperationBlast, Range, blast_radius, suggestions
from .classify import analyze
from .holdtime import OperationEstimate, estimate_all
from .snapshot import SnapshotError, load_snapshot
from .traffic import load_traffic

DISCLAIMER = (
    "estimate from throughputs calibrated on one small VM (docs/SPEC.md, D17); "
    "not measured on your database"
)


def _row(e: OperationEstimate) -> dict[str, object]:
    op, est = e.operation, e.estimate
    return {
        "statement": op.statement,
        "kind": op.kind,
        "table": op.table,
        "lock": op.lock.name if op.lock else None,
        "rewrites_table": op.rewrites_table,
        "scans_table": op.scans_table,
        "notes": [*op.notes, *e.notes],
        "estimate": None
        if est is None
        else {"low": est.low, "likely": est.likely, "high": est.high, "basis": est.basis},
    }


def _fmt(s: float) -> str:
    return f"{s * 1000:.0f}ms" if s < 1 else f"{s:.1f}s" if s < 120 else f"{s / 60:.1f}min"


def _trip(d: object, f: Callable[[float], str]) -> str:
    assert isinstance(d, dict)
    return " / ".join(f(d[k]) for k in ("low", "likely", "high"))


def _text(rows: list[dict[str, object]]) -> str:
    out = [f"NOTE: {DISCLAIMER}"]
    for r in rows:
        est = r["estimate"]
        if isinstance(est, dict):
            held = (
                f"{_fmt(est['low'])} / {_fmt(est['likely'])} / {_fmt(est['high'])} ({est['basis']})"
            )
        else:
            held = "no estimate"
        out.append(f"#{r['statement']} {r['kind']} {r['table'] or '-'}: lock={r['lock'] or '-'}")
        out.append(f"    held low/likely/high: {held}")
        out.extend(f"    - {n}" for n in r["notes"])  # type: ignore[attr-defined]
    return "\n".join(out)


BLAST_DISCLAIMER = (
    "blast radius is a range from assumed waits and your traffic numbers; not measured on "
    "your database (pile-up checked once, qualitatively); "
    "queued queries assume no timeouts or retries"
)


def _rng(r: Range) -> dict[str, float]:
    return {"low": r.low, "likely": r.likely, "high": r.high}


def _blast_row(o: OperationBlast) -> dict[str, object]:
    b = o.blast
    row: dict[str, object] = {
        "statement": o.operation.statement,
        "table": o.table,
        "lock": o.lock.name,
        "notes": list(o.notes),
        "suggestions": list(suggestions(o.operation)),
        "queued_queries": None,
    }
    if b is not None:
        row.update(
            blocks_reads=b.blocks_reads,
            blocks_writes=b.blocks_writes,
            lock_wait_s=_rng(b.wait),
            blocked_s=_rng(b.blocked_seconds),
            reads_blocked=_rng(b.reads_blocked),
            writes_blocked=_rng(b.writes_blocked),
            queued_queries=_rng(b.queued),
            classes=[{"name": c.name, "kind": c.kind, **_rng(c.queries)} for c in b.classes],
            may_exceed_lock_timeout=b.may_time_out,
            pool_exhaustion_risk=None
            if b.pool_risk is None
            else dict(zip(("low", "likely", "high"), b.pool_risk, strict=True)),
        )
    return row


def _blast_text(rows: list[dict[str, object]]) -> str:
    out = [f"\nBlast radius (NOTE: {BLAST_DISCLAIMER})"]
    for r in rows:
        out.append(f"#{r['statement']} {r['table']}: lock={r['lock']}")
        q = r["queued_queries"]
        if isinstance(q, dict):
            out.append(f"    blocks reads={r['blocks_reads']} writes={r['blocks_writes']}")
            out.append(f"    lock wait low/likely/high: {_trip(r['lock_wait_s'], _fmt)}")
            out.append(f"    blocked window: {_trip(r['blocked_s'], _fmt)}")
            out.append(f"    queued queries: {_trip(q, lambda v: f'{v:.0f}')}")
            if r["may_exceed_lock_timeout"]:
                out.append("    - high-case wait exceeds lock_timeout: statement may fail")
            if isinstance(r["pool_exhaustion_risk"], dict):
                hit = [k for k, v in r["pool_exhaustion_risk"].items() if v]
                if hit:
                    out.append(f"    - connection pool exhaustion risk in: {', '.join(hit)} case")
        out.extend(f"    - {n}" for n in r["notes"])  # type: ignore[attr-defined]
        out.extend(f"    - {s}" for s in r["suggestions"])  # type: ignore[attr-defined]
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pg-blast-radius")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="estimate lock hold time per statement")
    a.add_argument("migration")
    a.add_argument("--snapshot", required=True)
    a.add_argument("--pg-version", type=int, default=16)
    a.add_argument("--format", choices=["text", "json"], default="text")
    a.add_argument("--traffic", help="traffic snapshot JSON; adds a blast-radius section")
    a.add_argument("--max-connections", type=int, help="pool/server limit (needs --traffic)")
    a.add_argument("--lock-timeout", type=float, help="seconds, as SET lock_timeout (--traffic)")
    a.add_argument("--long-txn", type=float, help="seconds of a known long transaction (--traffic)")
    args = p.parse_args(argv)
    if not args.traffic and (args.max_connections or args.lock_timeout or args.long_txn):
        print("error: --max-connections/--lock-timeout/--long-txn need --traffic", file=sys.stderr)
        return 2
    blast: list[dict[str, object]] | None = None
    try:
        with open(args.migration, encoding="utf-8") as f:
            sql = f.read()
        snap = load_snapshot(args.snapshot)
        ests = estimate_all(analyze(sql, args.pg_version), snap)
        rows = [_row(e) for e in ests]
        if args.traffic:
            ba = BlastAssumptions(
                long_txn_s=args.long_txn,
                lock_timeout_s=args.lock_timeout,
                max_connections=args.max_connections,
            )
            blast = [_blast_row(o) for o in blast_radius(ests, load_traffic(args.traffic), ba)]
    except (OSError, SnapshotError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.format == "json":
        doc = {"disclaimer": DISCLAIMER, "pg_version": args.pg_version, "operations": rows}
        if blast is not None:
            doc["blast_radius_disclaimer"] = BLAST_DISCLAIMER
            doc["blast_radius_assumptions"] = {
                "default_query_s": ba.default_query_s,
                "long_txn_multiplier": ba.long_txn_multiplier,
                "long_txn_s": ba.long_txn_s,
                "lock_timeout_s": ba.lock_timeout_s,
                "max_connections": ba.max_connections,
            }
            doc["blast_radius"] = blast
        print(json.dumps(doc, indent=2))
    else:
        print(_text(rows) + ("" if blast is None else _blast_text(blast)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
