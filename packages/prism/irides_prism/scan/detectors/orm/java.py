# irides-prism: ignore-file
"""Java ORM scanner (JPA) plus embedded SQL."""

from __future__ import annotations

import re
from typing import Optional

from ...context import AddTableFn, NoteUnparsedFn
from ..sql import scan_embedded_sql, split_qualified_table

# ── JPA ─────────────────────────────────────────────────
# Supported: `@Table(name = "...")`
# Not supported: implicit table names, `@JoinTable`/`@SecondaryTable`
_JPA_TABLE_RE = re.compile(r"""@Table\s{0,10}\([^)]{0,500}?\bname\s{0,10}=\s{0,10}['"]([A-Za-z0-9_.\-]{1,120})['"]""")


def _scan_jpa(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in _JPA_TABLE_RE.finditer(text):
        sch, name = split_qualified_table(m.group(1))
        add_table(name, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="@Table", detail="JPA entity")


# ── Entry point ─────────────────────────────────────────
_JAVA_SCANNERS = (_scan_jpa,)


def scan_java_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    """JPA `@Table(name = ...)` entities plus SQL strings embedded in Java code."""
    for scanner in _JAVA_SCANNERS:
        scanner(text, rel, add_table)
    scan_embedded_sql(text, rel, add_table, note_unparsed)
