"""Classify migration statements into operations with a lock level (see docs/SPEC.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .locks import LockMode
from .splitter import mask, split_statements

MIN_PG, MAX_PG = 11, 18

_ID = r'(?:"(?:[^"]|"")+"|[A-Za-z_][\w$]*)'
NAME = rf"{_ID}(?:\.{_ID})?"
_F = re.IGNORECASE | re.DOTALL


def _re(p: str) -> re.Pattern[str]:
    return re.compile(p, _F)


@dataclass(frozen=True)
class Operation:
    statement: int  # index of the statement in the script
    kind: str
    table: str | None
    lock: LockMode | None
    rewrites_table: bool | None = False  # None: cannot tell from the SQL alone
    scans_table: bool = False
    extra_locks: tuple[tuple[str, LockMode], ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def blocks_reads(self) -> bool:
        return self.lock is not None and self.lock.blocks_reads

    @property
    def blocks_writes(self) -> bool:
        return self.lock is not None and self.lock.blocks_writes


def analyze(sql: str, pg_version: int = 16) -> list[Operation]:
    """Operations for every statement in `sql`, in order."""
    if not MIN_PG <= pg_version <= MAX_PG:
        raise ValueError(f"pg_version must be {MIN_PG}..{MAX_PG}, got {pg_version}")
    ops: list[Operation] = []
    for i, stmt in enumerate(split_statements(sql)):
        ops.extend(_classify(i, " ".join(mask(stmt).split()), pg_version))
    return ops


def _split_commas(s: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(depth - 1, 0)
        if ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur).strip())
    return [p for p in parts if p]


_ALTER = _re(rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?({NAME})\s*\*?\s+(.+)$")
_CREATE_TABLE = _re(
    rf"^CREATE\s+(?:(?:GLOBAL\s+|LOCAL\s+)?(?:TEMP|TEMPORARY)\s+|UNLOGGED\s+)?TABLE\s+"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?({NAME})"
)
_CREATE_INDEX = _re(
    rf"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
    rf"(?:{NAME}\s+)?ON\s+(?:ONLY\s+)?({NAME})"
)
_DROP_INDEX = _re(r"^DROP\s+INDEX\s+(CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?\S")
_REINDEX = _re(r"^REINDEX\b(.*)$")
_REINDEX_TABLE = _re(rf"\bTABLE\s+(?:CONCURRENTLY\s+)?({NAME})")
_DROP_TABLE = _re(r"^DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(.+?)(?:\s+(?:CASCADE|RESTRICT))?$")
_TRUNCATE = _re(
    r"^TRUNCATE\s+(?:TABLE\s+)?(.+?)(?:\s+(?:RESTART|CONTINUE)\s+IDENTITY)?"
    r"(?:\s+(?:CASCADE|RESTRICT))?$"
)
_TRIGGER = _re(rf"^CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\b.*?\bON\s+({NAME})")
_VACUUM = _re(r"^VACUUM\b(.*)$")
_CLUSTER = _re(r"^CLUSTER\b(.*)$")
_REFRESH = _re(rf"^REFRESH\s+MATERIALIZED\s+VIEW\s+(CONCURRENTLY\s+)?({NAME})")
_NAME_ONLY = _re(rf"^(?:ONLY\s+)?({NAME})\s*\*?$")


def _classify(i: int, s: str, v: int) -> list[Operation]:
    if m := _ALTER.match(s):
        table = m.group(1)
        return [_alter_action(i, table, a, v) for a in _split_commas(m.group(2))]
    if m := _CREATE_INDEX.match(s):
        conc = bool(m.group(1))
        return [
            Operation(
                i,
                "CREATE_INDEX_CONCURRENTLY" if conc else "CREATE_INDEX",
                m.group(2),
                LockMode.SHARE_UPDATE_EXCLUSIVE if conc else LockMode.SHARE,
                scans_table=True,
            )
        ]
    if m := _DROP_INDEX.match(s):
        conc = bool(m.group(1))
        return [
            Operation(
                i,
                "DROP_INDEX_CONCURRENTLY" if conc else "DROP_INDEX",
                None,
                LockMode.SHARE_UPDATE_EXCLUSIVE if conc else LockMode.ACCESS_EXCLUSIVE,
                notes=("table not known from SQL; resolve index to table from the snapshot",),
            )
        ]
    if m := _REINDEX.match(s):
        rest = m.group(1)
        t = _REINDEX_TABLE.search(rest)
        conc = bool(re.search(r"\bCONCURRENTLY\b", rest, _F))
        notes = ("REINDEX INDEX/SCHEMA/DATABASE: table-level lock is approximated",)
        if conc and v >= 12:
            return [
                Operation(
                    i,
                    "REINDEX_CONCURRENTLY",
                    t and t.group(1),
                    LockMode.SHARE_UPDATE_EXCLUSIVE,
                    scans_table=True,
                    notes=notes,
                )
            ]
        extra = ("REINDEX CONCURRENTLY needs PG 12+; treated as plain REINDEX",) if conc else ()
        lock = LockMode.ACCESS_EXCLUSIVE if conc else LockMode.SHARE
        return [
            Operation(i, "REINDEX", t and t.group(1), lock, scans_table=True, notes=notes + extra)
        ]
    if m := _DROP_TABLE.match(s):
        return [
            Operation(i, "DROP_TABLE", t, LockMode.ACCESS_EXCLUSIVE) for t in _names(m.group(1))
        ]
    if m := _TRUNCATE.match(s):
        return [Operation(i, "TRUNCATE", t, LockMode.ACCESS_EXCLUSIVE) for t in _names(m.group(1))]
    if m := _TRIGGER.match(s):
        return [Operation(i, "TRIGGER", m.group(1), LockMode.SHARE_ROW_EXCLUSIVE)]
    if m := _REFRESH.match(s):
        conc = bool(m.group(1))
        return [
            Operation(
                i,
                "REFRESH_MATVIEW_CONCURRENTLY" if conc else "REFRESH_MATVIEW",
                m.group(2),
                LockMode.EXCLUSIVE if conc else LockMode.ACCESS_EXCLUSIVE,
                rewrites_table=True,
                scans_table=True,
            )
        ]
    if m := _VACUUM.match(s):
        rest = m.group(1)
        full = re.search(r"\bFULL\b(?!\s+(?:FALSE|OFF|0)\b)", rest, _F)
        tm = _first_name(rest)
        if full:
            return [
                Operation(
                    i,
                    "VACUUM_FULL",
                    tm,
                    LockMode.ACCESS_EXCLUSIVE,
                    rewrites_table=True,
                    scans_table=True,
                )
            ]
        return [Operation(i, "VACUUM", tm, LockMode.SHARE_UPDATE_EXCLUSIVE)]
    if m := _CLUSTER.match(s):
        return [
            Operation(
                i,
                "CLUSTER",
                _first_name(m.group(1)),
                LockMode.ACCESS_EXCLUSIVE,
                rewrites_table=True,
                scans_table=True,
            )
        ]
    if m := _CREATE_TABLE.match(s):
        return [Operation(i, "CREATE_TABLE", m.group(1), None)]
    return [Operation(i, "UNKNOWN", None, None, notes=("statement not modelled; no lock assumed",))]


def _first_name(rest: str) -> str | None:
    rest = re.sub(r"\(.*?\)", " ", rest)
    rest = re.sub(r"\b(?:FULL|FREEZE|ANALYZE|ANALYSE|VERBOSE|USING\b.*)\b", " ", rest, flags=_F)
    m = re.match(rf"\s*({NAME})", rest)
    return m.group(1) if m else None


def _names(s: str) -> list[str]:
    out = []
    for part in _split_commas(s):
        if m := _NAME_ONLY.match(part.strip()):
            out.append(m.group(1))
    return out


_CONSTRAINT = _re(
    rf"^ADD\s+(?:CONSTRAINT\s+{_ID}\s+)?(CHECK|UNIQUE|PRIMARY\s+KEY|FOREIGN\s+KEY|EXCLUDE)\b(.*)$"
)
_ADD_COLUMN = _re(
    rf"^ADD\s+(?!CONSTRAINT\b)(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?({_ID})(?:\s+(.*))?$"
)
_COL = rf"(?:COLUMN\s+)?{_ID}"
_REFERENCES = _re(rf"\bREFERENCES\s+({NAME})")
_NOT_VALID = _re(r"\bNOT\s+VALID\b")
_USING_INDEX = _re(r"\bUSING\s+INDEX\b")


def _alter_action(i: int, t: str, a: str, v: int) -> Operation:
    AE = LockMode.ACCESS_EXCLUSIVE

    def op(kind: str, lock: LockMode | None = AE, **kw: object) -> Operation:
        return Operation(i, kind, t, lock, **kw)  # type: ignore[arg-type]

    if m := _CONSTRAINT.match(a):
        what = " ".join(m.group(1).upper().split())
        rest = m.group(2)
        if what == "CHECK":
            valid = not _NOT_VALID.search(rest)
            return op("ADD_CHECK", scans_table=valid)
        if what == "FOREIGN KEY":
            valid = not _NOT_VALID.search(rest)
            ref = _REFERENCES.search(rest)
            extra = ((ref.group(1), LockMode.SHARE_ROW_EXCLUSIVE),) if ref else ()
            return op(
                "ADD_FOREIGN_KEY",
                LockMode.SHARE_ROW_EXCLUSIVE,
                scans_table=valid,
                extra_locks=extra,
            )
        kind = {"UNIQUE": "ADD_UNIQUE", "PRIMARY KEY": "ADD_PRIMARY_KEY"}.get(what, "ADD_EXCLUDE")
        return op(kind, scans_table=not _USING_INDEX.search(rest))
    if m := _ADD_COLUMN.match(a):
        return _add_column(i, t, m.group(2) or "", v)
    if re.match(r"^DROP\s+CONSTRAINT\b", a, _F):
        return op("DROP_CONSTRAINT")
    if re.match(r"^DROP\s+(?:COLUMN\s+)?(?:IF\s+EXISTS\s+)?" + _ID, a, _F):
        return op("DROP_COLUMN")
    if re.match(r"^RENAME\b", a, _F):
        return op("RENAME")
    if re.match(rf"^ALTER\s+{_COL}\s+(?:SET\s+DATA\s+)?TYPE\b", a, _F):
        return op(
            "ALTER_COLUMN_TYPE",
            rewrites_table=None,
            scans_table=True,
            notes=(
                "rewrite depends on the old type (e.g. int to bigint rewrites, widening "
                "varchar does not); not visible in the statement",
            ),
        )
    if re.match(rf"^ALTER\s+{_COL}\s+SET\s+NOT\s+NULL\b", a, _F):
        return op(
            "SET_NOT_NULL",
            scans_table=True,
            notes=(
                "PG 12+ skips the scan if a validated CHECK (col IS NOT NULL) exists; "
                "cannot be seen from this statement",
            ),
        )
    if re.match(rf"^ALTER\s+{_COL}\s+DROP\s+NOT\s+NULL\b", a, _F):
        return op("DROP_NOT_NULL")
    if re.match(rf"^ALTER\s+{_COL}\s+(?:SET|DROP)\s+DEFAULT\b", a, _F):
        return op("SET_DEFAULT")
    if re.match(rf"^ALTER\s+{_COL}\s+SET\s+STATISTICS\b", a, _F) or re.match(
        r"^(?:SET|RESET)\s*\(", a, _F
    ):
        return op("SET_OPTIONS", LockMode.SHARE_UPDATE_EXCLUSIVE)
    if re.match(r"^VALIDATE\s+CONSTRAINT\b", a, _F):
        return op(
            "VALIDATE_CONSTRAINT",
            LockMode.SHARE_UPDATE_EXCLUSIVE,
            scans_table=True,
        )
    if re.match(r"^(?:ENABLE|DISABLE)\s+(?:REPLICA\s+|ALWAYS\s+)?TRIGGER\b", a, _F):
        return op("TRIGGER", LockMode.SHARE_ROW_EXCLUSIVE)
    if re.match(r"^ATTACH\s+PARTITION\b", a, _F):
        lock = LockMode.SHARE_UPDATE_EXCLUSIVE if v >= 12 else AE
        return op("ATTACH_PARTITION", lock, scans_table=True)
    if re.match(r"^DETACH\s+PARTITION\b", a, _F):
        conc = bool(re.search(r"\bCONCURRENTLY\b", a, _F))
        if conc and v >= 14:
            return op("DETACH_PARTITION", LockMode.SHARE_UPDATE_EXCLUSIVE)
        notes = ("DETACH CONCURRENTLY needs PG 14+; treated as plain DETACH",) if conc else ()
        return op("DETACH_PARTITION", notes=notes)
    return op(
        "ALTER_TABLE_OTHER",
        rewrites_table=None,
        notes=("unrecognised ALTER TABLE action; worst-case lock assumed",),
    )


_VOLATILE = frozenset(
    "random gen_random_uuid uuid_generate_v1 uuid_generate_v1mc uuid_generate_v4 uuidv7 nextval "
    "clock_timestamp timeofday setseed txid_current gen_random_bytes".split()
)
_STABLE = frozenset(
    "now transaction_timestamp statement_timestamp current_setting lower upper coalesce nullif "
    "abs varchar char character numeric decimal timestamp timestamptz time timetz interval bit "
    "varbit array row".split()
)
_SERIAL = _re(r"^(?:small|big)?serial[248]?\b")
_IDENTITY = _re(r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b")
_STORED = _re(r"\bGENERATED\s+ALWAYS\s+AS\b.*\bSTORED\b")
_DEFAULT = _re(
    r"\bDEFAULT\b\s*(.+?)(?=\s(?:NOT\s+NULL|NULL|CHECK|REFERENCES|UNIQUE|PRIMARY|CONSTRAINT"
    r"|COLLATE|GENERATED)\b|$)"
)
_CALL = re.compile(r"([A-Za-z_][\w$.]*)\s*\(")


def _add_column(i: int, t: str, rest: str, v: int) -> Operation:
    lock = LockMode.ACCESS_EXCLUSIVE
    ref = _REFERENCES.search(rest)
    extra = ((ref.group(1), LockMode.SHARE_ROW_EXCLUSIVE),) if ref else ()
    why = None
    rewrite: bool | None = False
    if _SERIAL.match(rest):
        why = "serial column default is volatile"
    elif _IDENTITY.search(rest):
        why = "identity column fills every row from a sequence"
    elif _STORED.search(rest):
        why = "stored generated column is computed for every row"
    elif d := _DEFAULT.search(rest):
        if v < 11:
            why = "PG < 11 rewrites the table for any DEFAULT"
        else:
            calls = {c.lower().rsplit(".", 1)[-1] for c in _CALL.findall(d.group(1))}
            if calls & _VOLATILE:
                why = "volatile DEFAULT is evaluated per row"
            elif calls - _STABLE:
                rewrite = None
    if why:
        return Operation(i, "ADD_COLUMN", t, lock, True, True, extra, (why + "; full rewrite",))
    notes = (
        ("DEFAULT calls an unrecognised function; rewrite if it is volatile",)
        if rewrite is None
        else ()
    )
    return Operation(i, "ADD_COLUMN", t, lock, rewrite, False, extra, notes)
