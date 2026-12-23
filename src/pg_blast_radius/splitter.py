"""Split SQL text into statements and mask comments and literals."""

from __future__ import annotations

import re

_DOLLAR = re.compile(r"\$[A-Za-z_]*\$")


def _scan(sql: str) -> list[tuple[str, str]]:
    """Return (kind, text) chunks: 'code', 'comment', 'str' (quotes included), 'ident', 'semi'."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(sql)
    code_start = 0

    def flush(end: int) -> None:
        if end > code_start:
            out.append(("code", sql[code_start:end]))

    while i < n:
        c = sql[i]
        j = i
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            kind = "comment"
        elif sql.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            kind = "comment"
        elif c in "'\"":
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            j = min(j + 1, n)
            kind = "str" if c == "'" else "ident"
        elif c == "$" and (m := _DOLLAR.match(sql, i)):
            end = sql.find(m.group(), m.end())
            j = n if end < 0 else end + len(m.group())
            kind = "str"
        elif c == ";":
            flush(i)
            out.append(("semi", ";"))
            i = code_start = i + 1
            continue
        else:
            i += 1
            continue
        flush(i)
        out.append((kind, sql[i:j]))
        i = code_start = j
    flush(n)
    return out


def split_statements(sql: str) -> list[str]:
    """Statements split on top-level `;`, stripped, comments removed, empty ones dropped."""
    stmts: list[str] = []
    cur: list[str] = []

    def end() -> None:
        s = "".join(cur).strip()
        if s:
            stmts.append(s)
        cur.clear()

    for kind, text in _scan(sql):
        if kind == "semi":
            end()
        elif kind == "comment":
            cur.append(" ")
        else:
            cur.append(text)
    end()
    return stmts


def mask(sql: str) -> str:
    """Comments become a space and string literals become '_', so keyword regexes are safe.

    Quoted identifiers are kept as written.
    """
    return "".join(
        " " if k == "comment" else "'_'" if k == "str" else t for k, t in _scan(sql)
    )
