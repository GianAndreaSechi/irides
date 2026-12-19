"""Regression tests for verification findings on the Athena/fixtures/doubts batch."""

import time

import pytest
from pydantic import ValidationError

from irides_core import (
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DoubtEntry,
)
from irides_prism.llm.apply import _apply_db_refinements, _filter_doubts
from irides_prism.scan.detectors import DatabaseDetector, ScanContext, TechnologyDetector
from irides_prism.scan.detectors.paths import truncate_words
from irides_prism.scan.detectors.sql import join_concatenations, scan_embedded_sql


def _detect(root):
    return DatabaseDetector().detect(ScanContext(root), project_id="p")


# --- #3 regex robustness / performance -------------------------------------------------------------
def test_embedded_sql_regex_is_fast_on_hostile_input(tmp_path):
    lines = []
    for i in range(3000):
        lines.append(f'x{i} = "SELECT a FROM t{i} WHERE b = ')           # unclosed double quote
        lines.append(f"y{i} = 'UPDATE z SET")                              # unclosed single quote
    lines.append('z = """SELECT ' * 1500)                                 # many unclosed triple quotes
    lines.append("SELECT " * 20000)
    (tmp_path / "big.py").write_text("\n".join(lines), encoding="utf-8")
    start = time.perf_counter()
    _detect(tmp_path)
    assert time.perf_counter() - start < 3.0
    # focused check on the embedded scanner itself
    start = time.perf_counter()
    scan_embedded_sql("\n".join(lines), "big.py", lambda *a, **k: None)
    assert time.perf_counter() - start < 1.0


def test_single_quoted_literal_does_not_cross_newlines_and_handles_escapes(tmp_path):
    (tmp_path / "a.py").write_text(
        'a = "SELECT * FROM first_t WHERE n = \\"x\\""\n'
        'b = "SELECT * FROM\n'
        'broken_t"\n'
        'c = """SELECT *\nFROM triple_t WHERE n = \'x\'"""\n',
        encoding="utf-8",
    )
    names = {t.table for t in _detect(tmp_path).tables}
    assert "first_t" in names and "triple_t" in names
    assert "broken_t" not in names


def test_concat_does_not_break_quote_boundaries():
    src = 'a = "x" + y\nb = "SELECT * FROM t_" + n + \'z\'\nc = "FROM t_" + n + " w" + m + "q"'
    out = join_concatenations(src)
    assert out.count("\n") == src.count("\n")
    assert 'b = "SELECT * FROM t_" + n + \'z\'' in out  # mixed quotes left untouched
    assert 'c = "FROM t_{n} w{m}q"' in out
    assert 'a = "x{y}"' in out


# --- #4 false positives / dynamic qualifier / truncation ------------------------------------------
def test_prose_and_code_strings_are_not_sql(tmp_path):
    (tmp_path / "svc.py").write_text(
        'DOC = "Update derived Markdown exports."\n'
        'sub = parser.add_parser("update") ; update.add_argument("--x")\n'
        'MSG = "Select tables from the catalog."\n',
        encoding="utf-8",
    )
    doc = _detect(tmp_path)
    assert doc.tables == []
    assert doc.doubts == []


def test_real_sql_shapes_still_detected(tmp_path):
    (tmp_path / "s.py").write_text(
        'a = "UPDATE accounts SET x = 1"\n'
        'b = "INSERT INTO audit_log (a) VALUES (1)"\n'
        'c = "DELETE FROM old_rows WHERE 1"\n'
        'd = "CREATE TABLE IF NOT EXISTS made_t (id int)"\n',
        encoding="utf-8",
    )
    assert {t.table for t in _detect(tmp_path).tables} == {"accounts", "audit_log", "old_rows", "made_t"}


def test_expression_in_system_qualifier_is_system_access_not_unparsed(tmp_path):
    (tmp_path / "trino.py").write_text(
        'q = f"SELECT table_name FROM {quote_identifier(instance_name)}.information_schema.tables"\n',
        encoding="utf-8",
    )
    doc = _detect(tmp_path)
    assert doc.tables == []
    assert [d.kind for d in doc.doubts] == ["system_catalog_access"]


def test_templated_qualifier_is_one_dynamic_table(tmp_path):
    (tmp_path / "q.py").write_text(
        'q = f"SELECT * FROM {quote_identifier(catalog)}.sales.orders"\nr = "SELECT * FROM ${schema}.users"\n',
        encoding="utf-8",
    )
    doc = _detect(tmp_path)
    got = {(t.table, t.schema_name, t.dynamic) for t in doc.tables}
    assert ("{quote_identifier(catalog)}.sales.orders", None, True) in got
    assert ("${schema}.users", None, True) in got


def test_truncate_words_boundary():
    assert truncate_words("short") == "short"
    out = truncate_words("SELECT alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu", 40)
    assert out.endswith("…") and len(out) <= 41
    assert out[:-1] in "SELECT alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu"
    assert not out[:-1].endswith(" ") and out[:-1].split(" ")[-1] in out


def test_unparsed_doubt_subject_not_cut_mid_word(tmp_path):
    long = "SELECT " + " ".join(f"column_number_{i}" for i in range(20)) + " FROM (SELECT"
    (tmp_path / "a.py").write_text(f'q = "{long}"\n', encoding="utf-8")
    doc = _detect(tmp_path)
    subject = doc.doubts[0].subject
    assert subject.endswith("…")
    assert subject[:-1].split(" ")[-1].startswith("column_number_")
    assert subject[:-1].split(" ")[-1] in long.split(" ")


# --- #5 Athena scoping ---------------------------------------------------------------------------
def test_athena_region_not_taken_from_unrelated_clients(tmp_path):
    (tmp_path / "svc.py").write_text(
        'import boto3\n'
        's3 = boto3.client("s3", region_name="eu-west-1")\n'
        'table_args = {"schema_name": "x"}\n'
        'engine_kw = dict(schema_name="x")\n'
        'athena = boto3.client("athena", region_name="us-east-1")\n'
        'athena.start_query_execution(QueryString="select 1", WorkGroup="wg")\n',
        encoding="utf-8",
    )
    inst = next(i for i in _detect(tmp_path).instances if i.db_type == "athena")
    assert inst.instance == "wg" and inst.environment == "us-east-1"
    details = " ".join(e.detail or "" for e in inst.evidence)
    assert "eu-west-1" not in details and "databases=x" not in details


def test_athena_two_workgroups_are_not_cross_attached(tmp_path):
    (tmp_path / "svc.py").write_text(
        'import boto3\n'
        'c = boto3.client("athena")\n'
        'c.start_query_execution(QueryString="a", WorkGroup="wg_a", QueryExecutionContext={"Database": "db_a"},\n'
        '    ResultConfiguration={"OutputLocation": "s3://bucket-a/x"})\n'
        'c.start_query_execution(QueryString="b", WorkGroup="wg_b", QueryExecutionContext={"Database": "db_b"},\n'
        '    ResultConfiguration={"OutputLocation": "s3://bucket-b/x"})\n',
        encoding="utf-8",
    )
    by = {i.instance: i for i in _detect(tmp_path).instances if i.db_type == "athena"}
    assert set(by) == {"wg_a", "wg_b"}
    for name, db, out in (("wg_a", "db_a", "bucket-a"), ("wg_b", "db_b", "bucket-b")):
        details = [e.detail for e in by[name].evidence]
        assert f"databases={db}" in details
        assert f"output=s3://{out}/" in details
        assert len([d for d in details if d and d.startswith("databases=")]) == 1


def test_athena_only_in_tests_is_low(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_q.py").write_text(
        'c = boto3.client("athena")\nc.start_query_execution(QueryString="x", WorkGroup="wg")\n', encoding="utf-8"
    )
    (tmp_path / "tests" / "helper.py").write_text('import awswrangler as wr\nwr.athena.read_sql_query("select 1")\n', encoding="utf-8")
    inst = [i for i in _detect(tmp_path).instances if i.db_type == "athena"]
    assert inst and all(i.confidence == "low" for i in inst)


def test_athena_nameless_instance_from_fixture_markers_is_low(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "helper.py").write_text('c = boto3.client("athena")\n', encoding="utf-8")
    (tmp_path / "app.py").write_text("import awswrangler as wr\n", encoding="utf-8")
    inst = next(i for i in _detect(tmp_path).instances if i.db_type == "athena")
    assert inst.confidence == "low"


# --- #7 ignore-file marker ---------------------------------------------------------------------
def test_ignore_file_marker_files_are_skipped(tmp_path):
    (tmp_path / "rules.py").write_text(
        '# irides-prism: ignore-file\nimport boto3\nc = boto3.client("athena")\nURI = "postgresql://u:p@db.host/x"\n',
        encoding="utf-8",
    )
    det = tmp_path / "detectors"
    det.mkdir()
    (det / "catalog.yaml").write_text("# irides-prism: ignore-file\nx: mysql://u:p@catalog.host/db\n", encoding="utf-8")
    ctx = ScanContext(tmp_path)
    doc = DatabaseDetector().detect(ctx, project_id="p")
    assert doc.instances == []
    assert "aws-athena" not in {t.canonical_id for t in TechnologyDetector().detect(ctx, project_id="p").technologies}

    (tmp_path / "rules.py").write_text('import boto3\nc = boto3.client("athena")\n', encoding="utf-8")
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="p")
    assert [i.db_type for i in doc.instances] == ["athena"]


def test_prism_scanning_itself_reports_nothing_from_rule_files():
    from pathlib import Path
    import irides_prism

    root = Path(irides_prism.__file__).parent
    doc = DatabaseDetector().detect(ScanContext(root / "scan" / "detectors"), project_id="self")
    assert doc.instances == [] and doc.tables == []


# --- #8 / #9 -------------------------------------------------------------------------------------
def test_doubt_kind_is_validated():
    with pytest.raises(ValidationError):
        DoubtEntry(kind="nope", subject="s", reason="r")


def test_filter_doubts_drops_doubts_of_missing_subjects():
    doc = DatabaseOverviewDoc(
        project="p",
        instances=[DatabaseInstanceEntry(db_type="mysql", dependency_only=True, confidence="low")],
        tables=[
            DatabaseTableEntry(table="gone", db_type="mysql", dynamic=True),
            DatabaseTableEntry(table="kept_{x}", db_type="postgres", dynamic=True),
        ],
        doubts=[
            DoubtEntry(kind="dynamic_table", subject="gone", reason="r"),
            DoubtEntry(kind="dynamic_table", subject="kept_{x}", reason="r"),
            DoubtEntry(kind="dependency_only_instance", subject="mysql", reason="r"),
            DoubtEntry(kind="inferred_db_type", subject="mysql", reason="r"),
            DoubtEntry(kind="inferred_db_type", subject="postgres", reason="r"),
            DoubtEntry(kind="unparsed_sql", subject="select", reason="r"),
        ],
    )
    out = _filter_doubts(doc.doubts, doc.instances, [t for t in doc.tables if t.table != "gone"])
    assert [(d.kind, d.subject) for d in out] == [
        ("dynamic_table", "kept_{x}"),
        ("dependency_only_instance", "mysql"),
        ("inferred_db_type", "postgres"),
        ("unparsed_sql", "select"),
    ]


# --- residual findings -----------------------------------------------------------------------
def test_system_catalogs_are_excluded_with_one_aggregated_doubt(tmp_path):
    files = {
        "a.py": 'q = "SELECT * FROM INFORMATION_SCHEMA.COLUMNS WHERE 1=1"\nr = "SELECT name FROM sqlite_master"\n',
        "b.sql": "SELECT * FROM pg_catalog.pg_class;\nSELECT * FROM duckdb_tables;\n"
                 "SELECT * FROM svv_table_info;\nSELECT * FROM mysql.user;\nSELECT * FROM sys.objects;\n"
                 "SELECT * FROM real_table;\n",
    }
    for i in range(10):
        files[f"m{i}.py"] = 'q = "SELECT * FROM information_schema.tables"\n'
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    doc = _detect(tmp_path)
    assert [t.table for t in doc.tables] == ["real_table"]
    sys_doubts = [d for d in doc.doubts if d.kind == "system_catalog_access"]
    assert len(sys_doubts) == 1
    assert len(sys_doubts[0].evidence) == 8
    assert doc.doubts[-1].kind == "system_catalog_access"  # sorted last


def test_mongo_rule_requires_mongo_context(tmp_path):
    (tmp_path / "glue.py").write_text(
        'import boto3\nfor db in resp["DatabaseList"]:\n    n = db["Name"]\n    tbl["Name"]\n',
        encoding="utf-8",
    )
    assert _detect(tmp_path).tables == []
    (tmp_path / "glue.py").write_text('db = {}\nn = db["Name"]\n', encoding="utf-8")
    (tmp_path / "mongo.py").write_text(
        'import pymongo\ndb = pymongo.MongoClient().app\nc = db["events"]\nd = db.get_collection("users")\n'
        'e = db["Name"]\n',
        encoding="utf-8",
    )
    doc = _detect(tmp_path)
    assert {(t.table, t.db_type) for t in doc.tables} == {("events", "mongodb"), ("users", "mongodb")}


def test_ignore_marker_requires_comment_prefix_and_excludes_file(tmp_path):
    from irides_prism.scan.context import IGNORE_FILE_MARKER_RE

    for ok in ("# irides-prism: ignore-file", "  // irides-prism: ignore-file", "/* irides-prism: ignore-file */",
               "<!-- irides-prism: ignore-file -->", "-- irides-prism: ignore-file", "; irides-prism: ignore-file"):
        assert IGNORE_FILE_MARKER_RE.search("x = 1\n" + ok + "\n"), ok
    for bad in ('x = "irides-prism: ignore-file"', "see irides-prism: ignore-file in docs", "irides-prism: ignore-file"):
        assert not IGNORE_FILE_MARKER_RE.search(bad), bad

    (tmp_path / "docker-compose.yml").write_text("# irides-prism: ignore-file\nservices:\n  db:\n    image: postgres:16\n")
    (tmp_path / "notes.py").write_text('MSG = "irides-prism: ignore-file"\nURI = "postgresql://u:p@h/x"\n')
    ctx = ScanContext(tmp_path)
    assert [p.name for p in ctx.files] == ["notes.py"]  # compose file excluded -> no filename-based rule can match
    assert [i.db_type for i in DatabaseDetector().detect(ctx, project_id="p").instances] == ["postgres"]


def test_prism_readme_is_not_self_ignored():
    from pathlib import Path

    import irides_prism
    from irides_prism.scan.context import IGNORE_FILE_MARKER_RE

    readme = Path(irides_prism.__file__).parents[1] / "README.md"
    assert not IGNORE_FILE_MARKER_RE.search(readme.read_text(encoding="utf-8")[:2000])


def test_prism_self_scan_still_finds_nothing_without_catalog_special_case():
    from pathlib import Path

    import irides_prism

    ctx = ScanContext(Path(irides_prism.__file__).parent / "scan" / "detectors")
    assert not any(p.name == "catalog.yaml" for p in ctx.files)  # excluded by its line-1 marker
    doc = DatabaseDetector().detect(ctx, project_id="self")
    assert doc.instances == [] and doc.tables == [] and doc.doubts == []
    assert open(Path(irides_prism.__file__).parent / "scan" / "detectors" / "catalog.yaml").readline().strip() == "# irides-prism: ignore-file"


def test_ai_remove_tables_matches_schema_qualified_names():
    doc = DatabaseOverviewDoc(
        project="p",
        tables=[
            DatabaseTableEntry(table="Gone", schema_name="Report", db_type="x", dynamic=True),
            DatabaseTableEntry(table="other", schema_name="report", db_type="x", dynamic=True),
        ],
        doubts=[
            DoubtEntry(kind="dynamic_table", subject="Report.Gone", reason="r"),
            DoubtEntry(kind="dynamic_table", subject="report.other", reason="r"),
        ],
    )
    out = _apply_db_refinements(doc, {"remove_tables": [{"table": "report.gone", "reason": "false positive"}]})
    assert [t.table for t in out.tables] == ["Gone", "other"]  # AI removals never delete
    assert [(d.kind, d.subject) for d in out.doubts if d.kind == "ai_suggested_removal"] == [("ai_suggested_removal", "Report.Gone")]
