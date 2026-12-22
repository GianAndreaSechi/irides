"""JS/TS detection: golden baselines (unchanged output) and suffix coverage (.mjs/.cjs/.mts/.cts)."""

import json
import time
from pathlib import Path

import pytest

from irides_core import DatabaseOverviewDoc
from irides_prism.ai_settings import AiSettings
from irides_prism.llm.selection import select_files
from irides_prism.scan.detectors.paths import is_fixture_path
from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector


def _detect(root: Path):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="js", project_path=".")
    db = DatabaseDetector().detect(ctx, project_id="js", project_path=".", technology_doc=tech)
    return tech, db


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _projection(tech, db):
    return {
        "tables": sorted(
            (t.table, t.schema_name, t.db_type, t.confidence, list(t.usage)) for t in db.tables
        ),
        "instances": sorted(str(i.db_type) for i in db.instances),
        "technologies": sorted(t.canonical_id for t in tech.technologies),
        "doubts": sorted(d.kind for d in db.doubts),
    }


def _evidence(db):
    """(path, line, symbol) of every evidence item, per table name."""
    return {t.table: sorted((e.path, e.line, e.symbol) for e in t.evidence) for t in db.tables}


def test_golden_js_project_baseline(tmp_path):
    _write(
        tmp_path,
        "package.json",
        json.dumps({"dependencies": {"@prisma/client": "^5.0.0", "pg": "^8.0.0", "mongoose": "^7.0.0"}}),
    )
    _write(
        tmp_path,
        "prisma/schema.prisma",
        'model User {\n  id Int @id\n  @@map("app_users")\n}\n\nmodel Post {\n  id Int @id\n}\n',
    )
    _write(tmp_path, "src/entities/account.ts", '@Entity("accounts")\nexport class Account {}\n')
    _write(tmp_path, "src/entities/invoice.ts", '@Entity({ name: "invoices" })\nexport class Invoice {}\n')
    _write(tmp_path, "src/repo.ts", "export const q = `SELECT id FROM orders WHERE status = 'open'`;\n")
    _write(tmp_path, ".env.example", "DATABASE_URL=postgres://localhost:5432/appdb\n")

    tech, db = _detect(tmp_path)
    assert _projection(tech, db) == {
        "tables": [
            ("Post", None, "postgres", "high", ["read", "write", "ddl"]),
            ("accounts", None, "postgres", "high", ["read", "write"]),
            ("app_users", None, "postgres", "high", ["read", "write", "ddl"]),
            ("invoices", None, "postgres", "high", ["read", "write"]),
            ("orders", None, "postgres", "medium", ["read"]),
        ],
        "instances": ["mongodb", "postgres"],
        "technologies": ["mongodb", "mongoose", "postgresql", "prisma"],
        "doubts": ["dependency_only_instance", "inferred_db_type"],
    }
    # TypeORM evidence carries the source line of the decorator; Prisma/SQL evidence is unchanged.
    evidence = _evidence(db)
    assert evidence["accounts"] == [("src/entities/account.ts", 1, "@Entity")]
    assert evidence["invoices"] == [("src/entities/invoice.ts", 1, "@Entity")]
    assert evidence["app_users"] == [("prisma/schema.prisma", None, "model User")]
    assert evidence["Post"] == [("prisma/schema.prisma", None, "model Post")]


def test_golden_python_project_baseline(tmp_path):
    _write(tmp_path, "requirements.txt", "sqlalchemy==2.0\npsycopg2-binary\n")
    _write(
        tmp_path,
        "app/models.py",
        "from sqlalchemy import Column, Integer\n"
        "from sqlalchemy.orm import declarative_base\n"
        "Base = declarative_base()\n"
        "class Customer(Base):\n"
        "    __tablename__ = 'customers'\n"
        "    id = Column(Integer, primary_key=True)\n",
    )

    tech, db = _detect(tmp_path)
    assert _projection(tech, db) == {
        "tables": [("customers", None, None, "high", ["read", "write"])],
        "instances": ["postgres"],
        "technologies": ["postgresql", "sqlalchemy"],
        "doubts": ["dependency_only_instance"],
    }
    # Python evidence has no line number (unchanged: only TypeORM/Sequelize/Objection/PHP scanners set `line`).
    assert _evidence(db) == {"customers": [("app/models.py", None, "__tablename__")]}


@pytest.mark.parametrize("suffix", [".mjs", ".cjs", ".mts", ".cts"])
def test_module_suffixes_are_scanned(tmp_path, suffix):
    _write(tmp_path, "package.json", json.dumps({"name": "svc"}))
    _write(tmp_path, f"src/db{suffix}", "export const q = 'SELECT id FROM suffix_orders WHERE id = 1';\n")

    _, db = _detect(tmp_path)
    assert "suffix_orders" in {t.table for t in db.tables}


def test_module_suffix_imports_are_scanned(tmp_path):
    _write(tmp_path, "package.json", json.dumps({"name": "svc"}))
    _write(tmp_path, "src/model.cts", '@Entity("users")\nexport class User {}\n')
    _write(tmp_path, "src/client.cjs", "const { S3Client } = require('@aws-sdk/client-s3');\nmodule.exports = new S3Client({});\n")

    tech, db = _detect(tmp_path)
    assert "users" in {t.table for t in db.tables}
    # The catalog only resolves JS imports via `imports:` entries (not `pg`), so use the S3 SDK.
    assert "aws-s3" in {t.canonical_id for t in tech.technologies}


def test_selection_allows_module_suffixes(tmp_path):
    _write(tmp_path, "package.json", json.dumps({"name": "svc"}))
    _write(tmp_path, "src/db.mts", "export const q = `SELECT id FROM mts_items WHERE id = 1`;\n")
    _write(tmp_path, "README.md", "docs only\n")

    ctx = ScanContext(tmp_path)
    selected = select_files(ctx, DatabaseOverviewDoc(project="js"), AiSettings(max_files=5))
    assert any(f.path.endswith("db.mts") for f in selected)


@pytest.mark.parametrize("name", ["foo.test.mts", "db.spec.mjs", "x.test.cjs", "a/b.spec.cts", "q.test.ts", "q.spec.jsx"])
def test_new_suffix_test_files_are_fixture_paths(name):
    assert is_fixture_path(name)


@pytest.mark.parametrize("name", ["src/db.mts", "src/spec.mjs", "src/test.cjs"])
def test_regular_module_files_are_not_fixture_paths(name):
    assert not is_fixture_path(name)


def test_table_only_in_spec_mts_is_from_fixtures(tmp_path):
    _write(tmp_path, "package.json", json.dumps({"name": "svc"}))
    _write(tmp_path, "src/db.spec.mts", "export const q = 'SELECT id FROM spec_only WHERE id = 1';\n")
    _write(tmp_path, "src/db.spec.ts", "export const q = 'SELECT id FROM spec_ts WHERE id = 1';\n")

    _, db = _detect(tmp_path)
    by_name = {t.table: t for t in db.tables}
    assert by_name["spec_only"].from_fixtures is True
    assert by_name["spec_only"].confidence == by_name["spec_ts"].confidence == "low"


# ---------- Acceptance: issue #44 synthetic project (11 tables) ----------

def _issue_44_project(root: Path) -> None:
    _write(root, "package.json", json.dumps({"dependencies": {
        "typeorm": "^0.3.0", "sequelize": "^6.0.0", "knex": "^3.0.0", "drizzle-orm": "^0.30.0", "mongoose": "^8.0.0",
        "@prisma/client": "^5.0.0", "@nestjs/core": "^10.0.0", "pg": "^8.0.0",
    }}))
    _write(root, ".env.example", "DATABASE_URL=postgres://localhost:5432/appdb\nMONGO_URL=mongodb://localhost:27017/app\n")
    _write(root, "src/entities/account.ts", "@Entity('accounts')\nexport class Account {}\n")
    _write(root, "src/entities/invoice.ts", "@Entity({ name: 'invoices', schema: 'billing' })\nexport class Invoice {}\n")
    _write(root, "src/entities/profile.ts", "@Entity()\nexport class UserProfile {}\n")
    _write(root, "src/models/customer.js",
           "const { Sequelize } = require('sequelize');\nsequelize.define('Customer', {}, { tableName: 'customers' });\n")
    _write(root, "src/shipments.ts", "import knex from 'knex';\nexport const s = () => knex('shipments').select();\n")
    _write(root, "migrations/001.ts", "import knex from 'knex';\nexport const up = (k) => k.schema.createTable('audit_log', t => {});\n")
    _write(root, "src/db/payments.ts", "export const payments = pgTable('payments', {});\n")
    _write(root, "src/session.ts", "import mongoose from 'mongoose';\nmongoose.model('Session', s, 'sessions');\n")
    _write(root, "prisma/schema.prisma", 'model Widget {\n  id Int @id\n  @@map("widgets")\n}\n')
    _write(root, "src/report.ts", "export const q = `SELECT id FROM ledger_entries WHERE x = 1`;\n")
    _write(root, "src/legacy.mjs", "export const t = pgTable('legacy_events', {});\n")


def test_issue_44_acceptance_eleven_tables(tmp_path):
    _issue_44_project(tmp_path)
    tech, db = _detect(tmp_path)
    got = {(t.schema_name, t.table): t for t in db.tables}
    assert sorted(got, key=lambda k: (k[0] or "", k[1])) == [
        (None, "accounts"), (None, "audit_log"), (None, "customers"), (None, "ledger_entries"), (None, "legacy_events"),
        (None, "payments"), (None, "sessions"), (None, "shipments"), (None, "user_profile"), (None, "widgets"),
        ("billing", "invoices"),
    ]
    assert len(db.tables) == 11
    # two database types in the project (postgres + mongodb): no default type is inferred for untyped tables
    assert got[("billing", "invoices")].db_type is None and got[(None, "shipments")].db_type is None
    assert got[(None, "sessions")].db_type == "mongodb"
    assert got[(None, "payments")].db_type == "postgres" and got[(None, "legacy_events")].db_type == "postgres"
    assert got[(None, "audit_log")].usage == ["ddl"] and got[(None, "widgets")].usage == ["read", "write", "ddl"]
    assert got[(None, "ledger_entries")].usage == ["read"] and got[(None, "ledger_entries")].confidence == "medium"
    assert got[(None, "user_profile")].confidence == "medium" and got[(None, "accounts")].confidence == "high"
    assert all(not t.from_fixtures for t in db.tables)
    ids = {t.canonical_id for t in tech.technologies}
    assert {"typeorm", "sequelize", "knex", "drizzle-orm", "prisma", "postgresql", "mongodb", "mongoose", "nestjs"} <= ids
    assert [d for d in db.doubts if d.kind == "orm_no_tables"] == []


@pytest.mark.parametrize("folder", ["tests", "examples"])
def test_copies_under_fixture_dirs_are_capped(tmp_path, folder):
    _write(tmp_path, "package.json", json.dumps({"dependencies": {"typeorm": "1"}}))
    _write(tmp_path, f"{folder}/sample.ts", "export const t = pgTable('phantom', {});\n@Entity('phantom_e')\nclass A {}\n")
    _, db = _detect(tmp_path)
    assert {t.table for t in db.tables} == {"phantom", "phantom_e"}
    assert all(t.from_fixtures and t.confidence == "low" for t in db.tables)


def test_js_driver_imports_are_detected(tmp_path):
    _write(tmp_path, "src/db.ts", "import pg from 'pg';\nconst r = require('ioredis');\nimport m from 'mysql2/promise';\n")
    tech, _ = _detect(tmp_path)
    assert {"postgresql", "redis", "mysql"} <= {t.canonical_id for t in tech.technologies}


def test_python_imports_do_not_trigger_js_driver_imports(tmp_path):
    _write(tmp_path, "app.py", "import sqlite3\nimport redis\nimport pg\n")
    tech, _ = _detect(tmp_path)
    assert {t.canonical_id for t in tech.technologies} == set()


def test_js_import_scan_is_bounded_and_symbols_capped(tmp_path):
    _write(tmp_path, "src/big.ts", "const p = require('pg/" + "x" * (512 * 1024))
    _write(tmp_path, "src/many.ts", "from '" + "x\n" * (256 * 1024))
    start = time.perf_counter()
    _detect(tmp_path)
    assert time.perf_counter() - start < 2.0


def test_js_import_symbol_is_capped(tmp_path):
    long_path = "pg/" + "a" * 150
    _write(tmp_path, "src/db.ts", f"import x from '{long_path}';\nimport y from 'pg';\n")
    tech, _ = _detect(tmp_path)
    symbols = [ev.symbol for t in tech.technologies for ev in t.evidence if ev.detail == "js/ts import"]
    assert symbols and all(len(s) <= 120 for s in symbols)
    assert "pg" in symbols


@pytest.mark.parametrize(
    "value, leaked",
    [
        ("pg/postgres://" + "u" * 100 + ":supersecret@h/db", "supersec"),
        ("pg/x?" + "a" * 100 + "&token=ghp_" + "A1b2C3d4" * 6, "ghp_"),
    ],
)
def test_js_import_symbol_redacts_before_truncating(tmp_path, value, leaked):
    _write(tmp_path, "src/db.ts", f"import x from '{value}';\n")
    tech, _ = _detect(tmp_path)
    symbols = [ev.symbol for t in tech.technologies for ev in t.evidence if ev.detail == "js/ts import"]
    assert symbols and all(len(s) <= 120 for s in symbols)
    assert not any(leaked in s for s in symbols)
