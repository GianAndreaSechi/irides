# irides-prism: ignore-file
"""ORM / client-library table scanners: SQLAlchemy, Django, Alembic, DynamoDB, MongoDB, TypeORM, JPA, Prisma."""

from __future__ import annotations

import re
from typing import Optional

from ..context import AddTableFn, NoteUnparsedFn
from .paths import line_of
from .sql import split_qualified_table, scan_embedded_sql, php_normalize_sql_literals, is_valid_table_name


_SQLALCHEMY_TABLENAME_RE = re.compile(r"""__tablename__\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_SQLALCHEMY_SCHEMA_RE = re.compile(r"""['"]schema['"]\s*:\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_SQLALCHEMY_TABLE_CALL_RE = re.compile(r"""\bTable\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_DJANGO_DB_TABLE_RE = re.compile(r"""db_table\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_ALEMBIC_OP_RE = re.compile(
    r"""op\.(create_table|alter_table|drop_table)\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]"""
)
_DYNAMO_TABLE_RE = re.compile(
    r"""(?:\.Table\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]|TableName\s*=\s*['"]([A-Za-z0-9_.\-]+)['"])"""
)
_MONGO_COLL_RE = re.compile(
    r"""(?:get_collection\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]|\bdb\[['"]([A-Za-z0-9_.\-]+)['"]\])"""
)
_MONGO_CONTEXT_RE = re.compile(
    r"\b(?:pymongo|motor|mongoengine|mongomock|MongoClient|AsyncIOMotorClient)\b"
)
_JPA_TABLE_RE = re.compile(r"""@Table\s*\([^)]*name\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_TYPEORM_ENTITY_RE = re.compile(r"""@Entity\s*\(\s*(?:['"]([A-Za-z0-9_.\-]+)['"]|\{[^}]*name\s*:\s*['"]([A-Za-z0-9_.\-]+)['"])""")
_PRISMA_MODEL_RE = re.compile(r"""model\s+([A-Za-z0-9_]+)\s*\{([^}]*)\}""", re.DOTALL)
_PRISMA_MAP_RE = re.compile(r"""@@map\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]\s*\)""")
# Doctrine (PHP): attributes `#[ORM\Table(name: "schema.table")]` and annotations `@ORM\Table(name="...")`
_DOCTRINE_TABLE_CALL_RE = re.compile(
    r"""#\[\s*(?:\\?(?:[A-Za-z]\w*\\){0,4})?Table\s*\(([^)]{0,500})\)|@ORM\\Table\s*\(([^)]{0,500})\)""", re.DOTALL
)
# Laravel / Eloquent (PHP)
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
_PHP_QB_SIGNAL_RE = re.compile(r"""\bDB::|Illuminate\\Database|\bQueryBuilder\b|createQueryBuilder|getConnection\(\)""")
_PHP_QB_TABLE_RE = re.compile(
    r"""->\s*(from|join|leftJoin|rightJoin|crossJoin|table)\(\s*['"]""" + _PHP_TBL + r"""(?:\s+as\s+\w+)?['"]"""
)
# DQL entity targets (`FROM App\Entity\Order o`): namespaced, never tables
_PHP_DQL_ENTITY_RE = re.compile(r"""(?i)\b(?:FROM|JOIN)\s+\\{0,2}([A-Za-z_]\w*)\\""")
_PHP_PLAIN_TARGET_RE = re.compile(r"""(?i)\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)(?![\w\\])""")
_DOCTRINE_TABLE_NAME_RE = re.compile(r"""\bname\s*[:=]\s*['"]([A-Za-z0-9_.\-]+)['"]""")


def scan_python_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    schema_hint_m = _SQLALCHEMY_SCHEMA_RE.search(text)
    schema_hint = schema_hint_m.group(1) if schema_hint_m else None

    for m in _SQLALCHEMY_TABLENAME_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(1))
        add_table(tbl, schema_name=sch or schema_hint, usage=("read", "write"), confidence="high", path=rel, symbol="__tablename__", detail="SQLAlchemy model")

    for m in _SQLALCHEMY_TABLE_CALL_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(1))
        add_table(tbl, schema_name=sch or schema_hint, usage=("read", "write"), confidence="high", path=rel, symbol="Table()", detail="SQLAlchemy Table")

    for m in _DJANGO_DB_TABLE_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(1))
        add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="db_table", detail="Django model")

    for m in _ALEMBIC_OP_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(2))
        add_table(tbl, schema_name=sch, usage=("ddl",), confidence="high", path=rel, symbol=f"op.{m.group(1)}", detail="Alembic migration")

    for m in _DYNAMO_TABLE_RE.finditer(text):
        tbl = m.group(1) or m.group(2)
        if tbl:
            add_table(tbl, db_type="dynamodb", usage=("read", "write"), confidence="high", path=rel, symbol="DynamoDB", detail="boto3 DynamoDB")

    for m in (_MONGO_COLL_RE.finditer(text) if _MONGO_CONTEXT_RE.search(text) else ()):
        coll = m.group(1) or m.group(2)
        if m.group(2) and m.group(2)[:1].isupper():
            continue  # `db["Name"]`: PascalCase keys are typical of boto3/API responses, not collections
        if coll:
            add_table(coll, db_type="mongodb", usage=("read", "write"), confidence="medium", path=rel, symbol="Mongo collection", detail="MongoDB collection")

    scan_embedded_sql(text, rel, add_table, note_unparsed)


def scan_js_ts_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    for m in _TYPEORM_ENTITY_RE.finditer(text):
        tbl = m.group(1) or m.group(2)
        if tbl:
            sch, name = split_qualified_table(tbl)
            add_table(name, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="@Entity", detail="TypeORM entity")
    scan_embedded_sql(text, rel, add_table, note_unparsed)


def scan_java_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    for m in _JPA_TABLE_RE.finditer(text):
        sch, name = split_qualified_table(m.group(1))
        add_table(name, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="@Table", detail="JPA entity")
    scan_embedded_sql(text, rel, add_table, note_unparsed)


def scan_php_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    """Doctrine entities (explicit table names) plus SQL strings embedded in PHP code."""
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

    # Laravel query builder / migrations / Eloquent
    seen_qb = set()
    for m in _LARAVEL_DB_TABLE_RE.finditer(text):
        seen_qb.add(m.start(1))
        sch, tbl = split_qualified_table(m.group(1))
        if is_valid_table_name(tbl):
            add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="DB::table", detail="Laravel query builder", line=line_of(text, m.start()))
    for m in _LARAVEL_SCHEMA_RE.finditer(text):
        method = m.group(1)
        names = [m.group(2)] + ([m.group(3)] if method == "rename" and m.group(3) else [])
        for raw in names:
            sch, tbl = split_qualified_table(raw)
            if is_valid_table_name(tbl):
                add_table(tbl, schema_name=sch, usage=("ddl",), confidence="high", path=rel, symbol=f"Schema::{method}", detail="Laravel migration", line=line_of(text, m.start()))
    if "$table" in text:
        eloquent = bool(_ELOQUENT_SIGNAL_RE.search(text))
        for m in _ELOQUENT_TABLE_RE.finditer(text):
            sch, tbl = split_qualified_table(m.group(1))
            if is_valid_table_name(tbl):
                add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high" if eloquent else "medium", path=rel, symbol="$table", detail="Eloquent model", line=line_of(text, m.start()))
    if _PHP_QB_SIGNAL_RE.search(text):
        for m in _PHP_QB_TABLE_RE.finditer(text):
            if m.start(2) in seen_qb:
                continue
            sch, tbl = split_qualified_table(m.group(2))
            if is_valid_table_name(tbl):
                usage = ("read", "write") if m.group(1) == "table" else ("read",)
                add_table(tbl, schema_name=sch, usage=usage, confidence="medium", path=rel, symbol=f"->{m.group(1)}()", detail="PHP query builder", line=line_of(text, m.start()))

    # DQL `FROM App\Entity\Order o` targets are entities, not tables: never report the namespace root as a table.
    dql_roots = {m.group(1).lower() for m in _PHP_DQL_ENTITY_RE.finditer(text)}
    if dql_roots:
        plain = {m.group(1).lower() for m in _PHP_PLAIN_TARGET_RE.finditer(text)}
        dql_roots -= plain

    def _add_table(name, *args, **kwargs):  # type: ignore[no-untyped-def]
        if dql_roots and name and name.lower() in dql_roots and not kwargs.get("schema_name") and kwargs.get("detail") == "embedded SQL":
            return
        return add_table(name, *args, **kwargs)

    scan_embedded_sql(php_normalize_sql_literals(text), rel, _add_table, note_unparsed, php=True)  # type: ignore[arg-type]


def scan_prisma(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in _PRISMA_MODEL_RE.finditer(text):
        model_name, body = m.group(1), m.group(2)
        map_m = _PRISMA_MAP_RE.search(body)
        table_name = map_m.group(1) if map_m else model_name
        add_table(table_name, usage=("read", "write", "ddl"), confidence="high", path=rel, symbol=f"model {model_name}", detail="Prisma schema")
