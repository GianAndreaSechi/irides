# irides-prism: ignore-file
"""PHP ORM scanners (Doctrine, Laravel/Eloquent, PHP query builder, DQL filter) plus embedded SQL."""

from __future__ import annotations

import re
from typing import Optional, Set

from ...context import AddTableFn, NoteUnparsedFn
from ..paths import LineIndex
from ..sql import is_valid_table_name, php_normalize_sql_literals, scan_embedded_sql, split_qualified_table

# ── Doctrine ────────────────────────────────────────────
# Supported: attributes `#[ORM\Table(name: "schema.table")]` and annotations `@ORM\Table(name="...")`
# Not supported: Doctrine XML/YAML mappings, implicit table names
_DOCTRINE_TABLE_CALL_RE = re.compile(
    r"""#\[\s*(?:\\?(?:[A-Za-z]\w*\\){0,4})?Table\s*\(([^)]{0,500})\)|@ORM\\Table\s*\(([^)]{0,500})\)""", re.DOTALL
)
_DOCTRINE_TABLE_NAME_RE = re.compile(r"""\bname\s*[:=]\s*['"]([A-Za-z0-9_.\-]+)['"]""")


def _scan_doctrine(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in _DOCTRINE_TABLE_CALL_RE.finditer(text):
        args = m.group(1) if m.group(1) is not None else m.group(2)
        name_m = _DOCTRINE_TABLE_NAME_RE.search(args or "")
        if not name_m:
            continue
        sch, tbl = split_qualified_table(name_m.group(1))
        if m.group(1) is None:
            symbol = "@ORM\\Table"
        else:
            symbol = "#[ORM\\Table]" if "ORM" in m.group(0)[:14] else "#[Table]"
        if not is_valid_table_name(tbl):
            continue
        add_table(
            tbl,
            schema_name=sch,
            usage=("read", "write"),
            confidence="high",
            path=rel,
            symbol=symbol,
            detail="Doctrine entity",
        )


# ── Laravel / Eloquent ──────────────────────────────────
# Supported: `DB::table`, `Schema::create|table|drop|dropIfExists|rename`, Eloquent `$table`
# Not supported: implicit Eloquent table names, tables built from variables
_PHP_TBL = r"([A-Za-z_][A-Za-z0-9_.\-]{0,119})"
_LARAVEL_DB_TABLE_RE = re.compile(
    r"""\bDB::(?:connection\(\s*[^()]{0,100}\)\s*->\s*)?table\(\s*['"]""" + _PHP_TBL + r"""(?:\s+as\s+\w+)?['"]"""
)
_LARAVEL_SCHEMA_RE = re.compile(
    r"""\bSchema::(?:connection\(\s*[^()]{0,100}\)\s*->\s*)?(create|table|drop|dropIfExists|rename)\(\s*['"]"""
    + _PHP_TBL
    + r"""['"](?:\s*,\s*['"]""" + _PHP_TBL + r"""['"])?"""
)
_ELOQUENT_TABLE_RE = re.compile(
    r"""\b(?:protected|public|var)\s+(?:\??string\s+)?\$table\s*=\s*['"]""" + _PHP_TBL + r"""['"]"""
)
_ELOQUENT_SIGNAL_RE = re.compile(
    r"""\bextends\s+\\?(?:[A-Za-z_]\w*\\){0,6}(?:Model|Authenticatable|Pivot)\b|\buse\s+Illuminate\\Database\\Eloquent"""
)


def _scan_laravel(text: str, rel: str, add_table: AddTableFn, lines: LineIndex) -> Set[int]:
    """Scan Laravel/Eloquent; return the start offsets of ``DB::table`` names (skipped by the generic query builder)."""
    seen_qb: Set[int] = set()
    for m in _LARAVEL_DB_TABLE_RE.finditer(text):
        seen_qb.add(m.start(1))
        sch, tbl = split_qualified_table(m.group(1))
        if is_valid_table_name(tbl):
            add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="DB::table", detail="Laravel query builder", line=lines.at(m.start()))
    for m in _LARAVEL_SCHEMA_RE.finditer(text):
        method = m.group(1)
        names = [m.group(2)] + ([m.group(3)] if method == "rename" and m.group(3) else [])
        for raw in names:
            sch, tbl = split_qualified_table(raw)
            if is_valid_table_name(tbl):
                add_table(tbl, schema_name=sch, usage=("ddl",), confidence="high", path=rel, symbol=f"Schema::{method}", detail="Laravel migration", line=lines.at(m.start()))
    if "$table" in text:
        eloquent = bool(_ELOQUENT_SIGNAL_RE.search(text))
        for m in _ELOQUENT_TABLE_RE.finditer(text):
            sch, tbl = split_qualified_table(m.group(1))
            if is_valid_table_name(tbl):
                add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high" if eloquent else "medium", path=rel, symbol="$table", detail="Eloquent model", line=lines.at(m.start()))
    return seen_qb


# ── PHP query builder ───────────────────────────────────
# Supported: `->from|join|leftJoin|rightJoin|crossJoin|table('name')`, only with a query-builder signal in the file
# Not supported: tables built from variables, `$sql .= "..."` across statements
_PHP_QB_SIGNAL_RE = re.compile(r"""\bDB::|Illuminate\\Database|\bQueryBuilder\b|createQueryBuilder|getConnection\(\)""")
_PHP_QB_TABLE_RE = re.compile(
    r"""->\s*(from|join|leftJoin|rightJoin|crossJoin|table)\(\s*['"]""" + _PHP_TBL + r"""(?:\s+as\s+\w+)?['"]"""
)


def _scan_php_query_builder(text: str, rel: str, add_table: AddTableFn, seen_qb: Set[int], lines: LineIndex) -> None:
    if not _PHP_QB_SIGNAL_RE.search(text):
        return
    for m in _PHP_QB_TABLE_RE.finditer(text):
        if m.start(2) in seen_qb:
            continue
        sch, tbl = split_qualified_table(m.group(2))
        if is_valid_table_name(tbl):
            usage = ("read", "write") if m.group(1) == "table" else ("read",)
            add_table(tbl, schema_name=sch, usage=usage, confidence="medium", path=rel, symbol=f"->{m.group(1)}()", detail="PHP query builder", line=lines.at(m.start()))


# ── DQL filter & entry point ────────────────────────────
# DQL entity targets (`FROM App\Entity\Order o`): namespaced, never tables
_PHP_DQL_ENTITY_RE = re.compile(r"""(?i)\b(?:FROM|JOIN)\s+\\{0,2}([A-Za-z_]\w*)\\""")
_PHP_PLAIN_TARGET_RE = re.compile(r"""(?i)\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)(?![\w\\])""")


def _dql_entity_roots(text: str) -> Set[str]:
    """Lower-cased namespace roots of DQL ``FROM App\\Entity\\X`` targets (minus names also used as plain tables)."""
    roots = {m.group(1).lower() for m in _PHP_DQL_ENTITY_RE.finditer(text)}
    if roots:
        plain = {m.group(1).lower() for m in _PHP_PLAIN_TARGET_RE.finditer(text)}
        roots -= plain
    return roots


def scan_php_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    """Doctrine, Laravel/Eloquent and PHP query-builder tables plus SQL strings embedded in PHP (DQL entity targets filtered)."""
    # No `_PHP_SCANNERS` tuple (unlike JS): `_scan_laravel` returns the `seen_qb` offsets that the generic query-builder
    # scanner must skip, so the two are chained explicitly instead of being independent, order-free scanners.
    lines = LineIndex(text)
    _scan_doctrine(text, rel, add_table)
    seen_qb = _scan_laravel(text, rel, add_table, lines)
    _scan_php_query_builder(text, rel, add_table, seen_qb, lines)
    # DQL `FROM App\Entity\Order o` targets are entities, not tables: never report the namespace root as a table.
    dql_roots = _dql_entity_roots(text)

    def _add_table(name, *args, **kwargs):  # type: ignore[no-untyped-def]
        if dql_roots and name and name.lower() in dql_roots and not kwargs.get("schema_name") and kwargs.get("detail") == "embedded SQL":
            return
        return add_table(name, *args, **kwargs)

    scan_embedded_sql(php_normalize_sql_literals(text), rel, _add_table, note_unparsed, php=True)  # type: ignore[arg-type]
