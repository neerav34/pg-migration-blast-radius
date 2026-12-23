"""Command line: pg-blast-radius analyze migration.sql --snapshot snap.json."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from .classify import analyze
from .holdtime import OperationEstimate, estimate_all
from .snapshot import SnapshotError, load_snapshot

DISCLAIMER = "estimate from assumed throughputs (docs/SPEC.md); not measured, not validated"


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


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pg-blast-radius")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="estimate lock hold time per statement")
    a.add_argument("migration")
    a.add_argument("--snapshot", required=True)
    a.add_argument("--pg-version", type=int, default=16)
    a.add_argument("--format", choices=["text", "json"], default="text")
    args = p.parse_args(argv)
    try:
        with open(args.migration, encoding="utf-8") as f:
            sql = f.read()
        snap = load_snapshot(args.snapshot)
        rows = [_row(e) for e in estimate_all(analyze(sql, args.pg_version), snap)]
    except (OSError, SnapshotError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.format == "json":
        doc = {"disclaimer": DISCLAIMER, "pg_version": args.pg_version, "operations": rows}
        print(json.dumps(doc, indent=2))
    else:
        print(_text(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
