"""JS/TS doubts: an ORM/query builder is present but no table was found (``orm_no_tables``), mirroring the PHP doubts."""

import json
from pathlib import Path

import pytest

from irides_core import DatabaseOverviewDoc, DoubtEntry
from irides_prism.llm.apply import _filter_doubts
from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _detect(root: Path):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="p", project_path=".")
    return DatabaseDetector().detect(ctx, project_id="p", project_path=".", technology_doc=tech)


def _kinds(db, *kinds):
    return [d for d in db.doubts if d.kind in kinds]


def _package(root: Path, **deps: str) -> None:
    _write(root, "package.json", json.dumps({"dependencies": deps}))


@pytest.mark.parametrize(
    "deps,subject,label",
    [
        ({"typeorm": "^0.3.0"}, "typeorm", "TypeORM"),
        ({"knex": "^3.0.0"}, "knex", "Knex"),
        ({"drizzle-orm": "^0.30.0"}, "drizzle-orm", "Drizzle"),
        ({"sequelize": "^6.0.0"}, "sequelize", "Sequelize"),
        ({"objection": "^3.0.0"}, "objection", "Objection"),
        ({"mongoose": "^8.0.0"}, "mongoose", "Mongoose"),
    ],
)
def test_orm_without_tables_gets_doubt(tmp_path, deps, subject, label):
    _package(tmp_path, **deps)
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    found = _kinds(_detect(tmp_path), "orm_no_tables")
    assert len(found) == 1
    assert found[0].subject == subject
    assert found[0].reason == f"{label} detected but no table found statically (dynamic table names, or patterns not supported)."
    assert found[0].evidence[0].path == "package.json"


def test_combined_subject_is_sorted_and_evidence_capped(tmp_path):
    _package(tmp_path, typeorm="1", knex="1", sequelize="1", objection="1", **{"drizzle-orm": "1"})
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    (found,) = _kinds(_detect(tmp_path), "orm_no_tables")
    assert found.subject == "drizzle-orm, knex, objection, sequelize, typeorm"
    assert found.reason.startswith("Drizzle/Knex/Objection/Sequelize/TypeORM detected")
    assert len(found.evidence) == 3


def test_dynamic_only_knex_project_gets_doubt(tmp_path):
    _package(tmp_path, knex="^3.0.0")
    _write(tmp_path, "src/db.js", "const knex = require('knex')(cfg);\nknex(tableName).select();\n")
    assert len(_kinds(_detect(tmp_path), "orm_no_tables")) == 1


def test_orm_with_tables_gets_no_doubt(tmp_path):
    _package(tmp_path, typeorm="^0.3.0")
    _write(tmp_path, "src/user.ts", "@Entity('users')\nexport class User {}\n")
    db = _detect(tmp_path)
    assert [t.table for t in db.tables] == ["users"]
    assert _kinds(db, "orm_no_tables") == []


def test_prisma_only_project_gets_no_doubt(tmp_path):
    _package(tmp_path, **{"@prisma/client": "^5.0.0", "prisma": "^5.0.0"})
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    assert _kinds(_detect(tmp_path), "orm_no_tables") == []


def test_js_project_without_orm_gets_no_doubt(tmp_path):
    _package(tmp_path, express="^4.0.0")
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    assert _kinds(_detect(tmp_path), "orm_no_tables") == []


def test_js_sources_without_package_json_are_a_js_project(tmp_path):
    _write(tmp_path, "src/db.js", "import knex from 'knex';\nexport default knex(cfg);\n")
    (found,) = _kinds(_detect(tmp_path), "orm_no_tables")
    assert found.subject == "knex" and found.evidence[0].path == "src/db.js"


def test_python_project_gets_no_js_doubt(tmp_path):
    _write(tmp_path, "pyproject.toml", '[project]\nname="x"\ndependencies=["sqlalchemy"]\n')
    _write(tmp_path, "app.py", "x = 1\n")
    assert _kinds(_detect(tmp_path), "orm_no_tables") == []


def test_no_js_connection_doubt_exists(tmp_path):
    _package(tmp_path, typeorm="^0.3.0")
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    assert all(d.kind != "js_no_connection" for d in _detect(tmp_path).doubts)


def test_polyglot_project_gets_one_doubt_per_ecosystem(tmp_path):
    # Design choice: PHP and JS each emit their own `orm_no_tables` (distinct subject/reason); AI pruning removes both.
    _write(tmp_path, "composer.json", '{"require": {"doctrine/orm": "^3.0"}}')
    _write(tmp_path, "src/Entity.php", "<?php\nclass Entity {}\n")
    _package(tmp_path, knex="^3.0.0")
    _write(tmp_path, "web/app.ts", "export const x = 1;\n")
    found = _kinds(_detect(tmp_path), "orm_no_tables")
    assert [d.subject for d in found] == ["doctrine", "knex"]
    assert found[0].reason.startswith("Doctrine/Laravel detected")
    assert found[1].reason.startswith("Knex detected")


def test_js_doubts_are_deterministic(tmp_path):
    _package(tmp_path, typeorm="^0.3.0", knex="^3.0.0")
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    first = _detect(tmp_path).model_dump_json()
    assert first == _detect(tmp_path).model_dump_json()


def test_ai_added_table_prunes_js_doubt(tmp_path):
    _package(tmp_path, typeorm="^0.3.0")
    _write(tmp_path, "src/app.ts", "export const x = 1;\n")
    db = _detect(tmp_path)
    (doubt,) = _kinds(db, "orm_no_tables")
    from irides_core import DatabaseTableEntry

    assert _filter_doubts([doubt], db.instances, []) == [doubt]
    added = [DatabaseTableEntry(table="users", db_type="postgres")]
    assert _filter_doubts([doubt], db.instances, added) == []
