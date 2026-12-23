"""Traffic snapshot: versioned JSON, strictly validated (see docs/SPEC.md)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from .snapshot import SnapshotError, _check_keys, _str, normalize_name

VERSION = 1


@dataclass(frozen=True)
class QueryClass:
    name: str
    kind: str  # "read" | "write"
    qps: float
    duration_ms: float | None = None  # typical duration


@dataclass(frozen=True)
class TableTraffic:
    name: str  # normalised, schema-qualified
    reads_qps: float
    writes_qps: float
    classes: tuple[QueryClass, ...] = ()


@dataclass(frozen=True)
class Traffic:
    tables: dict[str, TableTraffic]

    def get(self, name: str | None) -> TableTraffic | None:
        return None if name is None else self.tables.get(normalize_name(name))


def _num(v: object, where: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        raise SnapshotError(f"{where}: expected a finite non-negative number")
    return float(v)


def _classes(raw: object, w: str, reads: float, writes: float) -> tuple[QueryClass, ...]:
    if not isinstance(raw, list):
        raise SnapshotError(f"{w}.classes: expected a list")
    out: list[QueryClass] = []
    for j, cr in enumerate(raw):
        cw = f"{w}.classes[{j}]"
        d = _check_keys(cr, {"name", "kind", "qps"}, {"duration_ms"}, cw)
        if d["kind"] not in ("read", "write"):
            raise SnapshotError(f"{cw}.kind: expected 'read' or 'write'")
        name = _str(d["name"], f"{cw}.name")
        if any(c.name == name for c in out):
            raise SnapshotError(f"{cw}: duplicate class {name!r}")
        dur = d.get("duration_ms")
        out.append(
            QueryClass(
                name,
                d["kind"],
                _num(d["qps"], f"{cw}.qps"),
                None if dur is None else _num(dur, f"{cw}.duration_ms"),
            )
        )
    for kind, total in (("read", reads), ("write", writes)):
        if sum(c.qps for c in out if c.kind == kind) > total * (1 + 1e-9):
            raise SnapshotError(f"{w}.classes: {kind} qps exceeds the table's {kind}s_qps")
    return tuple(out)


def parse_traffic(data: object) -> Traffic:
    top = _check_keys(data, {"version", "tables"}, set(), "traffic")
    if top["version"] != VERSION or isinstance(top["version"], bool):
        raise SnapshotError(f"unsupported version {top['version']!r}; expected {VERSION}")
    if not isinstance(top["tables"], list):
        raise SnapshotError("tables: expected a list")
    tables: dict[str, TableTraffic] = {}
    for i, raw in enumerate(top["tables"]):
        w = f"tables[{i}]"
        t = _check_keys(raw, {"name", "reads_qps", "writes_qps"}, {"classes"}, w)
        name = normalize_name(_str(t["name"], f"{w}.name"))
        if name in tables:
            raise SnapshotError(f"{w}: duplicate table {name}")
        r, wr = _num(t["reads_qps"], f"{w}.reads_qps"), _num(t["writes_qps"], f"{w}.writes_qps")
        classes = _classes(t["classes"], w, r, wr) if "classes" in t else ()
        tables[name] = TableTraffic(name, r, wr, classes)
    return Traffic(tables)


def load_traffic(path: str | Path) -> Traffic:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SnapshotError(f"invalid JSON: {e}") from e
    return parse_traffic(data)
