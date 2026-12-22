"""JS/TS ORM detection: TypeORM, Sequelize (+ sequelize-typescript), Objection, Sequelize migrations, Knex, Drizzle, Mongoose."""

import json
import time
from pathlib import Path

import pytest

from irides_prism.scan import DatabaseDetector, ScanContext, TechnologyDetector
from irides_prism.scan.detectors.orm import scan_js_ts_code
from irides_prism.scan.detectors.orm.js import _js_pluralize


def _detect(root: Path):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="js", project_path=".")
    db = DatabaseDetector().detect(ctx, project_id="js", project_path=".", technology_doc=tech)
    return tech, db


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tables(tmp_path: Path, rel: str, text: str):
    _write(tmp_path, "package.json", json.dumps({"name": "svc"}))
    _write(tmp_path, rel, text)
    _, db = _detect(tmp_path)
    return {(t.schema_name, t.table): t for t in db.tables}


def _ev(t):
    return t.evidence[0]


# ---------- TypeORM ----------

@pytest.mark.parametrize(
    "src,key",
    [
        ('@Entity("users")\nexport class User {}\n', (None, "users")),
        ('@Entity("billing.invoices")\nexport class Invoice {}\n', ("billing", "invoices")),
        ('@Entity({ name: "orders" })\nexport class Order {}\n', (None, "orders")),
    ],
)
def test_typeorm_named_entity(tmp_path, src, key):
    t = _tables(tmp_path, "src/e.ts", src)[key]
    assert t.confidence == "high"
    assert _ev(t).symbol == "@Entity" and _ev(t).detail == "TypeORM entity"
    assert _ev(t).line == 1


def test_typeorm_schema_option(tmp_path):
    got = _tables(tmp_path, "src/e.ts", '@Entity({ schema: "s", name: "a" })\nclass A {}\n@Entity("b", { schema: "s2" })\nclass B {}\n')
    assert ("s", "a") in got and ("s2", "b") in got


def test_typeorm_explicit_schema_wins(tmp_path):
    got = _tables(tmp_path, "src/e.ts", '@Entity({ name: "x.t", schema: "s" })\nclass A {}\n')
    assert ("x", "t") in got  # qualified name carries its own schema


def test_typeorm_derived_from_class_name(tmp_path):
    got = _tables(
        tmp_path,
        "src/e.ts",
        '@Entity()\n@Index(["a"])\nexport default abstract class UserProfile {}\n'
        '@Entity({ schema: "s" })\nexport class OrderItem {}\n',
    )
    t = got[(None, "user_profile")]
    assert t.confidence == "medium"
    assert _ev(t).detail == "TypeORM entity (derived from class name)"
    assert (("s", "order_item")) in got


def test_typeorm_entity_schema(tmp_path):
    got = _tables(
        tmp_path,
        "src/s.ts",
        'export const A = new EntitySchema({ name: "A", tableName: "a_tbl", schema: "s", columns: {} });\n'
        'export const B = new EntitySchema<B>({ name: "UserThing", columns: { id: { type: Number } } });\n',
    )
    assert got[("s", "a_tbl")].confidence == "high"
    b = got[(None, "user_thing")]
    assert b.confidence == "medium"


def test_typeorm_entity_without_class_yields_nothing(tmp_path):
    assert _tables(tmp_path, "src/e.ts", "@Entity()\n") == {}


def test_typeorm_entity_in_fixture_dir_is_capped(tmp_path):
    t = _tables(tmp_path, "tests/e.ts", '@Entity("ghost")\nclass G {}\n')[(None, "ghost")]
    assert t.from_fixtures is True and t.confidence == "low"


def test_entity_in_markdown_is_ignored(tmp_path):
    assert _tables(tmp_path, "docs/README.md", 'Use `@Entity("users")` on a class.\n') == {}


def test_plain_class_yields_nothing(tmp_path):
    assert _tables(tmp_path, "src/foo.ts", "export class Foo { bar() { return 1; } }\n") == {}


# ---------- Sequelize ----------

def test_sequelize_define_with_table_name(tmp_path):
    src = (
        "const sequelize = new Sequelize('x');\n"
        "const Customer = sequelize.define('Customer', { id: DataTypes.INTEGER }, { tableName: 'customers', schema: 'crm' });\n"
    )
    t = _tables(tmp_path, "src/m.js", src)[("crm", "customers")]
    assert t.confidence == "high" and _ev(t).detail == "Sequelize model" and _ev(t).line == 2


def test_sequelize_define_derived_plural(tmp_path):
    src = (
        "const sequelize = require('sequelize');\n"
        "db.define('Customer', {});\ndb.define('Category', {});\ndb.define('Box', {});\n"
    )
    got = _tables(tmp_path, "src/m.js", src)
    assert {"Customers", "Categories", "Boxes"} <= {k[1] for k in got}
    assert got[(None, "Customers")].confidence == "medium"
    assert _ev(got[(None, "Customers")]).detail == "Sequelize model (derived from model name)"


def test_sequelize_define_freeze_table_name(tmp_path):
    src = "import { DataTypes } from 'sequelize';\nsequelize.define('Customer', {}, { freezeTableName: true });\n"
    t = _tables(tmp_path, "src/m.ts", src)[(None, "Customer")]
    assert t.confidence == "medium"


def test_sequelize_define_window_does_not_leak_to_next_model(tmp_path):
    src = "import 'sequelize';\ns.define('A', {});\ns.define('B', {}, { tableName: 'b_tbl' });\n"
    got = _tables(tmp_path, "src/m.ts", src)
    assert (None, "As") in got and (None, "b_tbl") in got and (None, "Bs") not in got


def test_sequelize_init_table_name_and_model_name(tmp_path):
    src = (
        "import { Model } from 'sequelize';\n"
        "User.init({ id: 1 }, { sequelize, tableName: 'app_users', schema: 'auth' });\n"
        "Post.init({ id: 1 }, { sequelize, modelName: 'Post' });\n"
    )
    got = _tables(tmp_path, "src/m.ts", src)
    assert got[("auth", "app_users")].confidence == "high"
    assert got[(None, "Posts")].confidence == "medium"


def test_sequelize_typescript_table_decorator(tmp_path):
    src = "import { Table } from 'sequelize-typescript';\n@Table({ tableName: 'invoices' })\nclass Invoice extends Model {}\n"
    t = _tables(tmp_path, "src/m.ts", src)[(None, "invoices")]
    assert t.confidence == "high" and _ev(t).symbol == "@Table"


def test_objection_static_and_getter(tmp_path):
    src = (
        "const { Model } = require('objection');\n"
        "class A extends Model { static tableName = 'a_tbl'; }\n"
        "class B extends Model { static get tableName() { return 'public.b_tbl'; } }\n"
    )
    got = _tables(tmp_path, "src/m.js", src)
    assert got[(None, "a_tbl")].confidence == "high"
    b = got[("public", "b_tbl")]
    assert _ev(b).detail == "Objection model"


def test_sequelize_migration_query_interface(tmp_path):
    src = (
        "module.exports = { up: async (queryInterface, Sequelize) => {\n"
        "  await queryInterface.createTable('new_t', {});\n"
        "  await queryInterface.renameTable('old_t', 'renamed_t');\n"
        "  await queryInterface.dropTable('gone_t');\n}};\n"
    )
    got = _tables(tmp_path, "migrations/001.js", src)
    for name in ("new_t", "old_t", "renamed_t", "gone_t"):
        t = got[(None, name)]
        assert list(t.usage) == ["ddl"] and t.confidence == "high"
    assert _ev(got[(None, "new_t")]).symbol == "queryInterface.createTable"
    assert _ev(got[(None, "new_t")]).detail == "Sequelize migration"


def test_define_without_sequelize_signal_yields_nothing(tmp_path):
    assert _tables(tmp_path, "src/m.js", "amd.define('Customer', { tableName: 'nope' });\n") == {}


# ---------- F1: pluralisation ----------

@pytest.mark.parametrize(
    "name,expected",
    [
        ("Customer", "Customers"), ("Users", "Users"), ("Orders", "Orders"),
        ("Address", "Addresses"), ("Class", "Classes"), ("Status", "Statuses"), ("Bus", "Buses"),
        ("Analysis", "Analyses"),
        ("Box", "Boxes"), ("Quiz", "Quizzes"), ("Waltz", "Waltzes"), ("Buzz", "Buzzes"), ("Match", "Matches"), ("Dish", "Dishes"),
        ("Category", "Categories"), ("Key", "Keys"), ("Day", "Days"),
        ("Person", "People"), ("person", "people"), ("Child", "Children"), ("Man", "Men"), ("Woman", "Women"),
        ("Mouse", "Mice"), ("Goose", "Geese"), ("Tooth", "Teeth"), ("Foot", "Feet"),
        ("Series", "Series"), ("Species", "Species"), ("News", "News"), ("Sheep", "Sheep"), ("Fish", "Fish"),
        ("Data", "Data"), ("Media", "Media"), ("Information", "Information"), ("Equipment", "Equipment"),
        ("user_profile", "user_profiles"),
        ("Datum", "Data"), ("datum", "data"), ("Matrix", "Matrices"), ("Index", "Indices"), ("Vertex", "Vertices"),
        ("Tomato", "Tomatoes"), ("Potato", "Potatoes"), ("Hero", "Heroes"), ("Leaf", "Leaves"), ("Knife", "Knives"),
        ("Life", "Lives"), ("Wife", "Wives"), ("Half", "Halves"),
    ],
)
def test_js_pluralize(name, expected):
    assert _js_pluralize(name) == expected


def test_sequelize_define_plural_names_are_not_double_pluralised(tmp_path):
    src = "const sequelize = require('sequelize');\ndb.define('Users', {});\ndb.define('Address', {});\n"
    got = _tables(tmp_path, "src/m.js", src)
    assert {"Users", "Addresses"} <= {k[1] for k in got}
    assert "Userses" not in {k[1] for k in got}


# ---------- F2: Objection gating ----------

def test_objection_react_static_table_name_yields_nothing(tmp_path):
    src = "import React from 'react';\nclass Panel extends React.Component { static tableName = 'not-a-db'; }\n"
    assert _tables(tmp_path, "src/Panel.jsx", src) == {}


def test_objection_without_signal_yields_nothing_even_for_valid_name(tmp_path):
    assert _tables(tmp_path, "src/c.js", "class Grid { static tableName = 'rows'; }\n") == {}


def test_objection_import_gates_high(tmp_path):
    src = "import { Model } from 'objection';\nclass A extends Base { static tableName = 'a_tbl'; }\n"
    t = _tables(tmp_path, "src/a.ts", src)[(None, "a_tbl")]
    assert t.confidence == "high" and _ev(t).detail == "Objection model"


def test_objection_extends_model_without_import(tmp_path):
    src = (
        "class A extends BaseModel { static tableName = 'a_tbl'; }\n"
        "class B extends Other { static tableName = 'b_tbl'; }\n"
    )
    got = _tables(tmp_path, "src/a.ts", src)
    assert (None, "a_tbl") in got and (None, "b_tbl") not in got


def test_objection_rejects_hyphenated_names(tmp_path):
    src = "const { Model } = require('objection');\nclass A extends Model { static tableName = 'my-table'; }\n"
    assert _tables(tmp_path, "src/a.js", src) == {}


# ---------- F3: @Table needs a sequelize signal ----------

def test_table_decorator_without_sequelize_signal_yields_nothing(tmp_path):
    src = "import { Table } from './ui';\n@Table({ tableName: 'grid_rows' })\nclass Grid {}\n"
    assert _tables(tmp_path, "src/g.ts", src) == {}


# ---------- F4: TypeORM @Entity arguments and class binding ----------

def test_typeorm_entity_args_with_paren_in_string(tmp_path):
    got = _tables(tmp_path, "src/e.ts", '@Entity({ comment: "a)b", name: "orders" })\nexport class Order {}\n')
    assert got[(None, "orders")].confidence == "high"


def test_typeorm_entity_args_with_escaped_quote(tmp_path):
    got = _tables(tmp_path, "src/e.ts", '@Entity({ comment: "say \\"hi)\\"", name: "greetings" })\nclass G {}\n')
    assert (None, "greetings") in got


def test_typeorm_derived_binds_through_decorators_and_comments(tmp_path):
    src = (
        "@Entity()\n// note\n/* block */\n@Index(['a', 'b'], { unique: true })\n@Foo.Bar\n"
        "export default abstract class UserProfile {}\n"
        "@Entity() declare class Ghost {}\n"
    )
    got = _tables(tmp_path, "src/e.ts", src)
    assert (None, "user_profile") in got and (None, "ghost") in got


def test_typeorm_derived_does_not_bind_unrelated_class(tmp_path):
    src = "@Entity()\nfunction helper() { return 1; }\nclass Unrelated {}\n"
    assert _tables(tmp_path, "src/e.ts", src) == {}


def test_typeorm_malformed_entity_followed_by_class(tmp_path):
    assert _tables(tmp_path, "src/e.ts", "@Entity(\nclass Unrelated {}\n") == {}
    assert _tables(tmp_path, "src/e2.ts", "@Entity() const x = 1;\nclass Unrelated {}\n") == {}


def test_typeorm_entity_does_not_steal_next_entity_class(tmp_path):
    got = _tables(tmp_path, "src/e.ts", '@Entity()\n@Entity("named")\nclass X {}\n')
    assert (None, "named") in got and (None, "x") not in got


# ---------- F5: Sequelize .init derived from the class name ----------

def test_sequelize_init_derived_from_class_name(tmp_path):
    src = (
        "import { Model } from 'sequelize';\n"
        "Customer.init({ id: 1 }, { sequelize });\n"
        "Person.init({ id: 1 }, { sequelize, freezeTableName: true });\n"
        "UserProfile.init({ id: 1 }, { sequelize, underscored: true });\n"
    )
    got = _tables(tmp_path, "src/m.ts", src)
    assert got[(None, "Customers")].confidence == "medium"
    assert _ev(got[(None, "Customers")]).detail == "Sequelize model (derived from class name)"
    assert (None, "Person") in got
    assert (None, "user_profiles") in got


def test_sequelize_init_ignores_model_super_this_receivers(tmp_path):
    src = "import { Model } from 'sequelize';\nModel.init({}, { sequelize });\nsuper.init({}, { sequelize });\nthis.init({}, { sequelize });\n"
    assert _tables(tmp_path, "src/m.ts", src) == {}


def test_init_without_sequelize_signal_yields_nothing(tmp_path):
    assert _tables(tmp_path, "src/m.ts", "Widget.init({}, { mode: 'fast' });\n") == {}


def test_sequelize_define_underscored(tmp_path):
    src = "import 'sequelize';\ndb.define('UserProfile', {}, { underscored: true });\n"
    assert (None, "user_profiles") in _tables(tmp_path, "src/m.ts", src)


# ---------- Review fixes R1-R7 ----------

def test_sequelize_table_decorator_with_paren_in_string(tmp_path):
    src = "import { Table } from 'sequelize-typescript';\n@Table({ comment: \"a)b\", tableName: \"invoices\" })\nclass Invoice {}\n"
    assert (None, "invoices") in _tables(tmp_path, "src/i.ts", src)


def test_objection_plain_class_resets_model_context(tmp_path):
    src = "class A extends BaseModel { static tableName = 'a_tbl'; }\nclass Panel { static tableName = 'rows'; }\n"
    got = _tables(tmp_path, "src/a.ts", src)
    assert (None, "a_tbl") in got and (None, "rows") not in got


def test_objection_heuristic_skipped_in_sequelize_file(tmp_path):
    src = "import { Model } from 'sequelize';\nclass A extends BaseModel { static tableName = 'a_tbl'; }\n"
    assert (None, "a_tbl") not in _tables(tmp_path, "src/a.ts", src)


def test_objection_import_wins_even_with_sequelize_mention(tmp_path):
    src = "import { Model } from 'objection';\n// not sequelize\nclass A extends Model { static tableName = 'a_tbl'; }\n"
    assert (None, "a_tbl") in _tables(tmp_path, "src/a.ts", src)


def test_typeorm_bare_entities_scale_with_file_size():
    for n in (5000, 60000):
        text = "".join(f"@Entity()\n@Index(['a'])\nexport class Ent{i} {{}}\n" for i in range(n))
        seen = set()
        start = time.perf_counter()
        scan_js_ts_code(text, "src/x.ts", lambda *a, **k: seen.add(a[0]), None)
        assert len(seen) == n
        assert time.perf_counter() - start < 10


def test_typeorm_bind_budget_exhaustion_is_bounded_and_silent():
    # Hostile prefix burns the (2M-char) budget; derived names after it are dropped, explicit names are still read.
    text = "@Entity()\n" * 20_000 + "@Entity()\nclass Late {}\n@Entity('explicit')\nclass E {}\n"
    seen = []
    start = time.perf_counter()
    scan_js_ts_code(text, "src/x.ts", lambda *a, **k: seen.append(a[0]), None)
    assert time.perf_counter() - start < 2.0
    assert "explicit" in seen and "late" not in seen


def test_entity_schema_without_table_or_name_yields_nothing(tmp_path):
    assert _tables(tmp_path, "src/e.ts", "new EntitySchema({ columns: {} });\n") == {}


# ---------- F6: LineIndex ----------

def test_line_index_empty_and_single_line():
    from irides_prism.scan.detectors.paths import LineIndex, line_of

    assert LineIndex("").at(0) == 1 == line_of("", 0)
    one = "no newline here"
    idx = LineIndex(one)
    assert [idx.at(i) for i in (0, 5, len(one))] == [1, 1, 1]


def test_line_index_matches_line_of():
    from irides_prism.scan.detectors.paths import LineIndex, line_of

    text = "a\nbb\n\nccc\n"
    idx = LineIndex(text)
    assert [idx.at(i) for i in range(len(text) + 1)] == [line_of(text, i) for i in range(len(text) + 1)]


# ---------- ReDoS ----------

@pytest.mark.parametrize(
    "chunk",
    [
        "@Entity({", "@Entity(", "@Entity()@A(", "@Entity()@A@A@A ", "@Entity(@Entity(", "@Entity('a\\", "new EntitySchema({ ",
        "sequelize.define('A', {", "A.init({ sequelize, ", "static get tableName(", "static tableName = '", "queryInterface.createTable(",
        "knex(", "knex('", "knex.schema.createTable(", ".from(", ".join(", ".withSchema('", "pgTable(", "pgTable('", "pgSchema('s').table(",
        "mongoose.model(", "mongoose.model('A', ", "new Schema({", "new Schema({}, { collection: ", "@Schema({", "model('A', new Schema({",
    ],
)
def test_pathological_input_is_linear(chunk):
    text = (chunk * (200_000 // len(chunk)))[:200_000]
    seen = []
    start = time.perf_counter()
    scan_js_ts_code(text, "src/x.ts", lambda *a, **k: seen.append(a), None)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize(
    "chunk",
    ["knex(", ".from(", "pgTable(", "mongoose.model(", "new Schema({", "knex.schema.createTable(", "const knex = require('knex')(", "x = pgSchema("],
)
def test_pathological_input_1mb_is_linear(chunk):
    text = ("import 'knex'; mongoose\n" + chunk * (1_000_000 // len(chunk)))[:1_000_000]
    start = time.perf_counter()
    scan_js_ts_code(text, "src/x.ts", lambda *a, **k: None, None)
    assert time.perf_counter() - start < 2.0


def test_many_derived_entities_are_all_bound():
    text = "".join(f"@Entity()\n@Index(['a'])\nexport class Ent{i} {{}}\n" for i in range(3000))
    seen = []
    scan_js_ts_code(text, "src/x.ts", lambda *a, **k: seen.append(a[0]), None)
    assert len(seen) == 3000


# ---------- Knex ----------

def _knex(tmp_path, body, rel="src/db.ts"):
    return _tables(tmp_path, rel, "import knex from 'knex';\n" + body)


def test_knex_call_read_write_high(tmp_path):
    t = _knex(tmp_path, "const db = knex({ client: 'pg' });\nawait knex('orders as o').select();\nawait db('users').select();\n")
    assert {(None, "orders"), (None, "users")} <= set(t)
    assert t[(None, "users")].confidence == "high" and set(t[(None, "users")].usage) == {"read", "write"}
    assert _ev(t[(None, "users")]).detail == "Knex query builder" and _ev(t[(None, "users")]).line == 4


def test_knex_receiver_requires_knex_assignment(tmp_path):
    t = _knex(tmp_path, "const db = getPool();\ndb('users');\nconst k = require('knex')({ client: 'pg' });\nk('accounts');\n")
    assert (None, "users") not in t and (None, "accounts") in t


def test_knex_clauses(tmp_path):
    t = _knex(tmp_path, "q.from('a_t'); q.into('b_t'); q.table('c_t'); q.join('d_t', 'x', 'y'); q.leftJoin('e_t', f); q.fullOuterJoin('f_t', 'a', 'b');\n")
    assert set(t[(None, "b_t")].usage) == {"write"} and t[(None, "b_t")].confidence == "medium"
    assert set(t[(None, "a_t")].usage) == {"read"}
    assert {"a_t", "b_t", "c_t", "d_t", "e_t", "f_t"} <= {k[1] for k in t}


def test_knex_with_schema(tmp_path):
    t = _knex(tmp_path, "knex.withSchema('s1').table('wt'); knex.withSchema(\"s2\").from(\"wf\");\n")
    assert (("s1", "wt") in t) and (("s2", "wf") in t)


def test_knex_migrations(tmp_path):
    t = _knex(
        tmp_path,
        "knex.schema.createTable('t1', () => 1); knex.schema.createTableIfNotExists('t2', f); knex.schema.dropTable('t3');\n"
        "knex.schema.dropTableIfExists('t4'); knex.schema.renameTable('old_t', 'new_t'); knex.schema.alterTable('t5', f);\n"
        "knex.schema.table('t6', f); knex.schema.withSchema('app').createTable('t7', f);\n",
    )
    for name in ("t1", "t2", "t3", "t4", "old_t", "new_t", "t5", "t6"):
        assert list(t[(None, name)].usage) == ["ddl"] and t[(None, name)].confidence == "high"
    assert _ev(t[(None, "t1")]).detail == "Knex migration"
    assert ("app", "t7") in t
    assert _ev(t[(None, "t6")]).symbol == "schema.table"  # not additionally read as a `.table()` clause


def test_knex_ignores_array_join_and_array_from(tmp_path):
    src = "const a = [1, 2].join(','); const b = x.join(''); const c = x.join('and'); const d = Array.from('abc'); const e = Buffer.from('ff', 'hex');\n"
    assert _knex(tmp_path, src) == {}


def test_knex_clauses_need_knex_signal(tmp_path):
    assert _tables(tmp_path, "src/rx.ts", "import { from } from 'rxjs';\nobs.from('stream_a'); q.into('x_t'); q.join('t', 'a', 'b');\n") == {}


def test_knex_schema_ddl_without_knex_word_yields_nothing(tmp_path):
    assert _tables(tmp_path, "src/k.ts", "await db.schema.createTable('kysely_t');\n") == {}


# ---------- Drizzle ----------

def test_drizzle_tables_by_dialect(tmp_path):
    src = (
        "import { pgTable } from 'drizzle-orm/pg-core';\n"
        "export const u = pgTable('users', {});\nexport const m = mysqlTable(\"mt\", {});\nexport const l = sqliteTable<X>('lt', {});\n"
    )
    got = _tables(tmp_path, "src/schema.ts", src)
    _write(tmp_path, "package.json", json.dumps({"name": "svc"}))
    _, db = _detect(tmp_path)
    types = {t.table: t.db_type for t in db.tables}
    assert types == {"users": "postgres", "mt": "mysql", "lt": "sqlite"}
    assert got[(None, "users")].confidence == "high" and _ev(got[(None, "users")]).detail == "Drizzle table"
    assert _ev(got[(None, "users")]).line == 2


def test_drizzle_schema_tables(tmp_path):
    src = (
        "import { pgSchema, mysqlSchema } from 'drizzle-orm/pg-core';\n"
        "export const priv = pgSchema('private');\nconst my = mysqlSchema(\"mydb\");\n"
        "export const a = priv.table('secret', {});\nexport const b = my.table('mtab', {});\nconst c = other.table('zz', {});\n"
    )
    got = _tables(tmp_path, "src/schema.ts", src)
    assert ("private", "secret") in got and ("mydb", "mtab") in got and (None, "zz") not in got and ("private", "zz") not in got
    _, db = _detect(tmp_path)
    assert {t.table: t.db_type for t in db.tables} == {"secret": "postgres", "mtab": "mysql"}


def test_drizzle_in_test_fixture_is_capped(tmp_path):
    got = _tables(tmp_path, "src/schema.test.ts", "export const u = pgTable('users', {});\n")
    assert got[(None, "users")].confidence != "high"


def test_drizzle_in_markdown_is_not_scanned(tmp_path):
    assert _tables(tmp_path, "docs/guide.md", "```ts\nexport const u = pgTable('users', {});\n```\n") == {}


# ---------- Mongoose ----------

def _mongoose(tmp_path, body, rel="src/models.ts"):
    _tables(tmp_path, rel, "import mongoose, { Schema } from 'mongoose';\n" + body)
    _, db = _detect(tmp_path)
    return {(t.schema_name, t.table): t for t in db.tables}


def test_mongoose_model_explicit_collection(tmp_path):
    t = _mongoose(tmp_path, "const A = mongoose.model('User', userSchema, 'people');\nconst B = model('Cat', new Schema({ a: String }), \"cats_x\");\n")
    assert t[(None, "people")].confidence == "high" and t[(None, "people")].db_type == "mongodb"
    assert t[(None, "cats_x")].confidence == "high"
    assert _ev(t[(None, "people")]).detail == "Mongoose model" and _ev(t[(None, "people")]).line == 2


def test_mongoose_model_default_collection(tmp_path):
    t = _mongoose(tmp_path, "const A = mongoose.model('Category', schema);\nconst B = conn.model<Doc>('Person', schema);\n")
    assert t[(None, "categories")].confidence == "medium" and (None, "people") in t
    assert _ev(t[(None, "categories")]).detail == "Mongoose model (default collection name)"


def test_mongoose_schema_collection_option(tmp_path):
    t = _mongoose(tmp_path, "const s = new Schema({ name: String, tags: [{ k: 'a,b' }] }, { collection: 'coll_a' });\nnew mongoose.Schema({}, { collection: \"coll_b\" });\n")
    assert t[(None, "coll_a")].confidence == "high" and t[(None, "coll_a")].db_type == "mongodb" and (None, "coll_b") in t


def test_mongoose_model_of_explicit_schema_is_not_given_default_name(tmp_path):
    t = _mongoose(tmp_path, "const userSchema = new Schema({}, { collection: 'people_x' });\nmongoose.model('User', userSchema);\n")
    assert set(k[1] for k in t) == {"people_x"}


def test_mongoose_nestjs_schema_decorator(tmp_path):
    src = "import { Schema, Prop } from '@nestjs/mongoose';\n@Schema({ collection: 'nest_c', timestamps: true })\nexport class X {}\n@Schema()\nclass Y {}\n"
    t = _tables(tmp_path, "src/x.schema.ts", src)
    assert list(t) == [(None, "nest_c")] and t[(None, "nest_c")].confidence == "high"


def test_mongoose_retrieval_and_dotted_names_are_ignored(tmp_path):
    assert _mongoose(tmp_path, "mongoose.model('Retrieve');\nmodel('X', s, 'a.b');\n") == {}


def test_mongoose_model_without_signal_yields_nothing(tmp_path):
    src = "const a = model('Thing', schema);\nnew Schema({}, { collection: 'x_c' });\n@Schema({ collection: 'q' })\nclass A {}\n"
    assert _tables(tmp_path, "src/m.ts", src) == {}


def test_mongoose_unclosed_or_huge_call_is_skipped(tmp_path):
    big = "model('Big', new Schema({" + "a: String, " * 1000 + "}), 'big_c');\n"
    assert (None, "big_c") not in _mongoose(tmp_path, big)


# ---------- Mongoose: inline schema collection / legacy pluralisation ----------

def test_mongoose_inline_schema_with_collection_yields_only_the_collection(tmp_path):
    t = _mongoose(tmp_path, "mongoose.model('User', new Schema({ a: String }, { collection: 'custom_users' }));\n")
    assert list(t) == [(None, "custom_users")] and t[(None, "custom_users")].confidence == "high"


def test_mongoose_inline_schema_without_collection_derives_default(tmp_path):
    t = _mongoose(tmp_path, "mongoose.model('User', new Schema({ a: String }));\n")
    assert list(t) == [(None, "users")] and t[(None, "users")].confidence == "medium"


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Session", "sessions"), ("UserInfo", "userinfos"), ("UserData", "userdatas"), ("Person", "people"),
        ("Human", "humans"), ("Status", "status"), ("Category", "categories"), ("Box", "boxes"), ("Datum", "data"),
        ("Mouse", "mice"), ("Knife", "knives"), ("Quiz", "quizzes"), ("News", "news"), ("Child", "children"),
        ("User", "users"), ("Address", "addresses"), ("Bus", "buses"), ("Media", "media"), ("Version2", "version2"),
    ],
)
def test_mongoose_collection_follows_legacy_pluralize(name, expected):
    from irides_prism.scan.detectors.orm.js import _mongoose_collection

    assert _mongoose_collection(name) == expected


def test_sequelize_pluralisation_is_unchanged_by_mongoose_rules():
    assert _js_pluralize("Person") == "People" and _js_pluralize("Status") == "Statuses"


# ---------- Knex: non-builder receivers ----------

def test_knex_ignores_path_and_utility_receivers(tmp_path):
    src = (
        "const knex = require('knex')(cfg);\n"
        "const a = path.join('users', 'avatar');\nconst b = path.posix.join('orders', 'x');\n"
        "const c = _.from('lodash_t', 'y');\nconst d = String.from('str_t', 'z');\nconst e = url.join('url_t', 'q');\n"
        "knex.from('real_t');\n"
    )
    assert list(_tables(tmp_path, "src/db.js", src)) == [(None, "real_t")]


# ---------- Comment masking ----------

@pytest.mark.parametrize(
    "src",
    [
        "// pgTable('ghost1', {})\n",
        "import knex from 'knex';\n/* knex('ghost2') */\n",
        "// @Entity('ghost4')\nexport class A {}\n",
        "import mongoose from 'mongoose';\n/**\n * Example:\n * mongoose.model('Ghost3', s)\n */\n",
        "import knex from 'knex';\n// knex.schema.createTable('ghost5', t => {})\n",
        "import { Sequelize } from 'sequelize';\n// sequelize.define('Ghost6', {}, { tableName: 'ghost6' })\n",
    ],
)
def test_commented_out_orm_code_yields_no_tables(tmp_path, src):
    assert _tables(tmp_path, "src/x.ts", src) == {}


def test_url_in_string_is_not_a_comment(tmp_path):
    t = _tables(tmp_path, "src/s.ts", "const url = \"http://x\"; pgTable('real', {});\nconst t = `//x ${1}`; pgTable('real2', {});\n")
    assert set(t) == {(None, "real"), (None, "real2")}


def test_comment_masker_preserves_offsets_strings_and_regexes():
    from irides_prism.scan.detectors.orm.js import _mask_js_comments

    src = "a = 'x // y'; // c1\nb = `t ${ {k:'//'}.k } // z` /* c2\n c3 */ c = /\\/\\/'/.test(s) // c4\nd = 1 / 2 // c5\n"
    out = _mask_js_comments(src)
    assert len(out) == len(src) and out.count("\n") == src.count("\n")
    assert "// y" in out and "// z" in out and "/\\/\\/'/" in out
    assert "c1" not in out and "c2" not in out and "c3" not in out and "c4" not in out and "c5" not in out


def test_comment_masking_keeps_line_numbers_and_embedded_sql(tmp_path):
    src = "/* header\n   comment */\n// db.query('SELECT 1 FROM commented_t')\nconst q = `SELECT * FROM raw_t`;\npgTable('real', {});\n"
    t = _tables(tmp_path, "src/l.ts", src)
    assert _ev(t[(None, "real")]).line == 5
    assert (None, "raw_t") in t  # embedded SQL still scans the raw text


@pytest.mark.parametrize("chunk", ["/*", "//", "'", '"', "`", "/[", "a/", "${`"])
def test_comment_masker_is_fast_on_hostile_input(chunk):
    from irides_prism.scan.detectors.orm.js import _mask_js_comments

    start = time.perf_counter()
    _mask_js_comments(chunk * (1_000_000 // len(chunk)))
    assert time.perf_counter() - start < 2.0


# ---------- Database type merge (F1) ----------

def _db_tables(tmp_path, files):
    for rel, text in files.items():
        _write(tmp_path, rel, text)
    return _detect(tmp_path)[1].tables


def test_drizzle_postgres_and_embedded_sql_report_one_table(tmp_path):
    tables = _db_tables(tmp_path, {
        "package.json": json.dumps({"name": "svc"}),
        ".env.example": "DATABASE_URL=postgresql://db.example.com:5432/app\n",
        "src/schema.ts": "export const users = pgTable('users', {});\n",
        "src/q.ts": "db.query('SELECT * FROM users');\n",
    })
    users = [t for t in tables if t.table == "users"]
    assert len(users) == 1 and users[0].db_type == "postgres"
    assert {e.path for e in users[0].evidence} == {"src/schema.ts", "src/q.ts"}
    assert users[0].confidence == "high" and "read" in users[0].usage


def test_mongoose_and_knex_same_table_in_mongo_only_project_report_one_table(tmp_path):
    tables = _db_tables(tmp_path, {
        "package.json": json.dumps({"name": "svc"}),
        ".env.example": "MONGO_URL=mongodb://db.example.com:27017/app\n",
        "src/m.ts": "import mongoose from 'mongoose';\nmongoose.model('User', s, 'users');\n",
        "src/k.ts": "import knex from 'knex';\nknex('users').select();\n",
    })
    users = [t for t in tables if t.table == "users"]
    assert len(users) == 1 and users[0].db_type == "mongodb"
    assert len(users[0].evidence) == 2


def test_two_different_explicit_db_types_stay_two_rows(tmp_path):
    tables = _db_tables(tmp_path, {
        "package.json": json.dumps({"name": "svc"}),
        "src/a.ts": "pgTable('users', {});\n",
        "src/b.ts": "mysqlTable('users', {});\n",
    })
    assert sorted(t.db_type for t in tables if t.table == "users") == ["mysql", "postgres"]


def test_dense_identifiers_with_all_gates_are_fast():
    gates = "knex sequelize mongoose drizzle-orm @Entity tableName @Table DataTypes\n"
    for chunk in ("a$", "a$ = ", "a$.init ", "a$.table ", "a$: b$ "):
        text = gates + chunk * (512 * 1024 // len(chunk))
        start = time.perf_counter()
        scan_js_ts_code(text, "a.ts", lambda *a, **k: None, lambda *a, **k: None)
        assert time.perf_counter() - start < 2.0


def test_identifier_receivers_are_left_anchored():
    found = []
    scan_js_ts_code(
        "const sequelize = new Sequelize();\nclass User extends Model {}\nUser.init({}, { sequelize, tableName: 'users' });\n",
        "m.js",
        lambda name, **kw: found.append(name),
        lambda *a, **k: None,
    )
    assert "users" in found
