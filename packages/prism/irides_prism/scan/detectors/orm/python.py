# irides-prism: ignore-file
"""Python ORM / client-library scanners (SQLAlchemy, Django, Alembic, DynamoDB, MongoDB) plus embedded SQL."""

from __future__ import annotations

import re
from typing import Optional

from ...context import AddTableFn, NoteUnparsedFn
from ..sql import scan_embedded_sql, split_qualified_table

# ── SQLAlchemy ──────────────────────────────────────────
# Supported: `__tablename__`, `Table("name", ...)`, `{"schema": "..."}` hint shared by both
# Not supported: implicit table names, schema set through `MetaData(schema=...)`
_SQLALCHEMY_TABLENAME_RE = re.compile(r"""__tablename__\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_SQLALCHEMY_SCHEMA_RE = re.compile(r"""['"]schema['"]\s*:\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_SQLALCHEMY_TABLE_CALL_RE = re.compile(r"""\bTable\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]""")


def _scan_sqlalchemy(text: str, rel: str, add_table: AddTableFn) -> None:
    schema_hint_m = _SQLALCHEMY_SCHEMA_RE.search(text)
    schema_hint = schema_hint_m.group(1) if schema_hint_m else None

    for m in _SQLALCHEMY_TABLENAME_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(1))
        add_table(tbl, schema_name=sch or schema_hint, usage=("read", "write"), confidence="high", path=rel, symbol="__tablename__", detail="SQLAlchemy model")

    for m in _SQLALCHEMY_TABLE_CALL_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(1))
        add_table(tbl, schema_name=sch or schema_hint, usage=("read", "write"), confidence="high", path=rel, symbol="Table()", detail="SQLAlchemy Table")


# ── Django ──────────────────────────────────────────────
# Supported: `db_table = "..."` in `Meta`
# Not supported: implicit table names (default `app_model`)
_DJANGO_DB_TABLE_RE = re.compile(r"""db_table\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")


def _scan_django(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in _DJANGO_DB_TABLE_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(1))
        add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="db_table", detail="Django model")


# ── Alembic ─────────────────────────────────────────────
# Supported: `op.create_table|alter_table|drop_table("name")`
# Not supported: `op.add_column`/`op.create_index` and other operations
_ALEMBIC_OP_RE = re.compile(
    r"""op\.(create_table|alter_table|drop_table)\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]"""
)


def _scan_alembic(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in _ALEMBIC_OP_RE.finditer(text):
        sch, tbl = split_qualified_table(m.group(2))
        add_table(tbl, schema_name=sch, usage=("ddl",), confidence="high", path=rel, symbol=f"op.{m.group(1)}", detail="Alembic migration")


# ── DynamoDB ────────────────────────────────────────────
# Supported: boto3 `.Table("name")` and `TableName="name"`
# Not supported: table names from variables
_DYNAMO_TABLE_RE = re.compile(
    r"""(?:\.Table\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]|TableName\s*=\s*['"]([A-Za-z0-9_.\-]+)['"])"""
)


def _scan_dynamodb(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in _DYNAMO_TABLE_RE.finditer(text):
        tbl = m.group(1) or m.group(2)
        if tbl:
            add_table(tbl, db_type="dynamodb", usage=("read", "write"), confidence="high", path=rel, symbol="DynamoDB", detail="boto3 DynamoDB")


# ── MongoDB ─────────────────────────────────────────────
# Supported: `get_collection("name")` and `db["name"]` when pymongo/motor/mongoengine-style context is present
# Not supported: attribute-style collections (`db.users`), PascalCase keys
_MONGO_COLL_RE = re.compile(
    r"""(?:get_collection\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]|\bdb\[['"]([A-Za-z0-9_.\-]+)['"]\])"""
)
_MONGO_CONTEXT_RE = re.compile(
    r"\b(?:pymongo|motor|mongoengine|mongomock|MongoClient|AsyncIOMotorClient)\b"
)


def _scan_mongodb(text: str, rel: str, add_table: AddTableFn) -> None:
    for m in (_MONGO_COLL_RE.finditer(text) if _MONGO_CONTEXT_RE.search(text) else ()):
        coll = m.group(1) or m.group(2)
        if m.group(2) and m.group(2)[:1].isupper():
            continue  # `db["Name"]`: PascalCase keys are typical of boto3/API responses, not collections
        if coll:
            add_table(coll, db_type="mongodb", usage=("read", "write"), confidence="medium", path=rel, symbol="Mongo collection", detail="MongoDB collection")


# ── Entry point ─────────────────────────────────────────
_PY_SCANNERS = (_scan_sqlalchemy, _scan_django, _scan_alembic, _scan_dynamodb, _scan_mongodb)


def scan_python_code(text: str, rel: str, add_table: AddTableFn, note_unparsed: Optional[NoteUnparsedFn] = None) -> None:
    """SQLAlchemy / Django / Alembic / DynamoDB / MongoDB tables plus SQL strings embedded in Python code."""
    for scanner in _PY_SCANNERS:
        scanner(text, rel, add_table)
    scan_embedded_sql(text, rel, add_table, note_unparsed)
