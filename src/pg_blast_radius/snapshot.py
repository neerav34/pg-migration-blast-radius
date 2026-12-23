"""Table-size snapshot: versioned JSON, strictly validated (see docs/SPEC.md)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VERSION = 1


class SnapshotError(ValueError):
    """The snapshot is malformed."""


@dataclass(frozen=True)
class Index:
    name: str
    bytes: int


@dataclass(frozen=True)
class Table:
    name: str  # normalised, schema-qualified
    rows: int
    bytes: int
    indexes: tuple[Index, ...] = ()
    partitions: tuple[str, ...] | None = None


def normalize_name(name: str) -> str:
    """Unquote, lowercase unquoted parts, default schema `public`."""
    parts: list[str] = []
    for p in _split_dots(name.strip()):
        parts.append(p[1:-1].replace('""', '"') if p.startswith('"') else p.lower())
    if len(parts) == 1:
        parts.insert(0, "public")
    return ".".join(parts)


def _split_dots(s: str) -> list[str]:
    out: list[str] = []
    cur = ""
    q = False
    for ch in s:
        if ch == '"':
            q = not q
        if ch == "." and not q:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [*out, cur]


@dataclass(frozen=True)
class Snapshot:
    tables: dict[str, Table]

    def get(self, name: str | None) -> Table | None:
        return None if name is None else self.tables.get(normalize_name(name))


def _check_keys(obj: object, required: set[str], optional: set[str], where: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise SnapshotError(f"{where}: expected an object")
    missing, extra = required - obj.keys(), obj.keys() - required - optional
    if missing:
        raise SnapshotError(f"{where}: missing {sorted(missing)}")
    if extra:
        raise SnapshotError(f"{where}: unknown keys {sorted(extra)}")
    return obj


def _nat(v: object, where: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise SnapshotError(f"{where}: expected a non-negative integer")
    return v


def _str(v: object, where: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise SnapshotError(f"{where}: expected a non-empty string")
    return v


def parse_snapshot(data: object) -> Snapshot:
    top = _check_keys(data, {"version", "tables"}, set(), "snapshot")
    if top["version"] != VERSION or isinstance(top["version"], bool):
        raise SnapshotError(f"unsupported version {top['version']!r}; expected {VERSION}")
    if not isinstance(top["tables"], list):
        raise SnapshotError("tables: expected a list")
    tables: dict[str, Table] = {}
    for i, raw in enumerate(top["tables"]):
        w = f"tables[{i}]"
        t = _check_keys(raw, {"name", "rows", "bytes"}, {"indexes", "partitions"}, w)
        name = normalize_name(_str(t["name"], f"{w}.name"))
        if name in tables:
            raise SnapshotError(f"{w}: duplicate table {name}")
        idx_raw = t.get("indexes", [])
        if not isinstance(idx_raw, list):
            raise SnapshotError(f"{w}.indexes: expected a list")
        indexes = []
        for j, ir in enumerate(idx_raw):
            iw = f"{w}.indexes[{j}]"
            d = _check_keys(ir, {"name", "bytes"}, set(), iw)
            indexes.append(Index(_str(d["name"], f"{iw}.name"), _nat(d["bytes"], f"{iw}.bytes")))
        parts = t.get("partitions")
        if parts is not None:
            if not isinstance(parts, list):
                raise SnapshotError(f"{w}.partitions: expected a list")
            parts = tuple(_str(p, f"{w}.partitions[]") for p in parts)
        tables[name] = Table(
            name,
            _nat(t["rows"], f"{w}.rows"),
            _nat(t["bytes"], f"{w}.bytes"),
            tuple(indexes),
            parts,
        )
    return Snapshot(tables)


def load_snapshot(path: str | Path) -> Snapshot:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SnapshotError(f"invalid JSON: {e}") from e
    return parse_snapshot(data)
