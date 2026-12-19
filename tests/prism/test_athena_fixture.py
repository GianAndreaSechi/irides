"""Athena detection, fixture/dependency-only handling, dynamic tables and doubts (report-worker-like)."""

from irides_prism.scan.detectors import DatabaseDetector, ScanContext, TechnologyDetector
from irides_prism.scan.detectors.paths import is_fixture_path
from irides_prism.scan.detectors.sql import is_valid_table_name, join_concatenations
from irides_prism.render.markdown import render_database_markdown

WORKER_PY = '''import boto3

athena = boto3.client("athena", region_name="us-east-1")

def run_report(context):
    athena.start_query_execution(
        QueryString=f"SELECT * FROM report.sales_summary_{context} WHERE y = '2022'",
        QueryExecutionContext={"Database": "report"},
        WorkGroup="analytics",
        ResultConfiguration={"OutputLocation": "s3://analytics-results/out/path?token=abc"},
    )

def main_table():
    athena.start_query_execution(
        QueryString="""
            SELECT a.id FROM warehouse.fact_sales_summary a
            JOIN report.other_table o ON o.id = a.id
        """,
        QueryExecutionContext={"Database": "warehouse"},
        WorkGroup="analytics",
    )

def concat(name):
    return "SELECT * FROM prefix_" + name + " WHERE 1=1"
'''


def _build_fixture(root):
    (root / "src").mkdir()
    (root / "src" / "worker.py").write_text(WORKER_PY, encoding="utf-8")
    (root / "requirements.txt").write_text("mysql-connector-python==8.0.33\nboto3\n", encoding="utf-8")
    sql_dir = root / "tests" / "queries.sql"
    sql_dir.mkdir(parents=True)
    (sql_dir / "x.sql").write_text(
        "SELECT * FROM sales_summary_2022q1_20220509_103100;\n", encoding="utf-8"
    )


def _detect(root):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id="worker")
    return DatabaseDetector().detect(ctx, project_id="worker", technology_doc=tech), tech


def test_athena_instance_with_workgroup_region_and_databases(tmp_path):
    _build_fixture(tmp_path)
    doc, tech = _detect(tmp_path)

    athena = [i for i in doc.instances if i.db_type == "athena"]
    assert [i.instance for i in athena] == ["analytics"]
    inst = athena[0]
    assert inst.environment == "us-east-1"
    assert inst.confidence == "high"
    assert not inst.dependency_only
    by_symbol = {e.symbol: e for e in inst.evidence}
    assert by_symbol["databases"].detail == "databases=report,warehouse"
    assert all(e.path == "src/worker.py" and e.line for e in inst.evidence)
    assert by_symbol["output"].detail == "output=s3://analytics-results/"
    assert "token" not in " ".join(e.detail or "" for e in inst.evidence)
    assert "aws-athena" in {t.canonical_id for t in tech.technologies}


def test_mysql_dependency_only_and_not_used_for_table_types(tmp_path):
    _build_fixture(tmp_path)
    doc, _ = _detect(tmp_path)

    mysql = [i for i in doc.instances if i.db_type == "mysql"]
    assert len(mysql) == 1 and mysql[0].dependency_only and mysql[0].confidence == "low"
    assert all(t.db_type != "mysql" for t in doc.tables)
    assert {t.db_type for t in doc.tables} == {"athena"}


def test_fixture_table_is_low_and_flagged_and_dynamic_and_main_tables_found(tmp_path):
    _build_fixture(tmp_path)
    doc, _ = _detect(tmp_path)
    by_table = {t.table: t for t in doc.tables}

    fixture = by_table["sales_summary_2022q1_20220509_103100"]
    assert fixture.confidence == "low" and fixture.from_fixtures

    dyn = by_table["sales_summary_{context}"]
    assert dyn.dynamic and dyn.schema_name == "report" and not dyn.from_fixtures
    assert dyn.evidence[0].path == "src/worker.py" and dyn.evidence[0].line

    main = by_table["fact_sales_summary"]
    assert main.schema_name == "warehouse" and not main.dynamic and not main.from_fixtures
    assert "report" in {t.schema_name for t in doc.tables}
    assert by_table["prefix_{name}"].dynamic


def test_doubts_and_rendered_section(tmp_path):
    _build_fixture(tmp_path)
    doc, _ = _detect(tmp_path)

    kinds = [(d.kind, d.subject) for d in doc.doubts]
    assert kinds == [
        ("dependency_only_instance", "mysql"),
        ("inferred_db_type", "athena"),
        ("fixture_only_table", "sales_summary_2022q1_20220509_103100"),
        ("dynamic_table", "prefix_{name}"),
        ("dynamic_table", "report.sales_summary_{context}"),
    ]
    assert kinds == [(d.kind, d.subject) for d in _detect(tmp_path)[0].doubts]  # deterministic

    md = render_database_markdown(doc)
    section = md[md.index("## Doubts / to verify"):]
    assert section.splitlines()[0:5] == [
        "## Doubts / to verify",
        "",
        "| Kind | Subject | Reason | Evidence |",
        "| --- | --- | --- | --- |",
        "| dependency_only_instance | `mysql` | Only declared as a dependency (manifest / technology stack); "
        "no code, config or infrastructure usage was found. | `requirements.txt` |",
    ]
    assert (
        "| dynamic_table | `report.sales_summary_{context}` | Table name is a template resolved at "
        "runtime; the concrete tables cannot be determined statically. | `src/worker.py:" in section
    )
    assert "`sales_summary_{context}` _(dynamic)_" in md
    assert "_(fixtures only)_" in md
    assert "mysql _(dependency only)_" in md
    # false flags are pruned from frontmatter
    fm = md.split("---")[1]
    assert "from_fixtures: true" in fm and "dependency_only: true" in fm
    assert "from_fixtures: false" not in fm and "dynamic: false" not in fm


def test_doubts_section_omitted_when_empty(tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: postgres:16\n", encoding="utf-8")
    ctx = ScanContext(tmp_path)
    doc = DatabaseDetector().detect(ctx, project_id="p")
    assert doc.doubts == []
    assert "Doubts" not in render_database_markdown(doc)


def test_unparsed_sql_doubt(tmp_path):
    (tmp_path / "app.py").write_text('q = "SELECT x FROM (SELECT"\n', encoding="utf-8")
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="p")
    assert [d.kind for d in doc.doubts] == ["unparsed_sql"]
    assert doc.doubts[0].evidence[0].line == 1


def test_athena_env_keys_and_terraform(tmp_path):
    (tmp_path / ".env.example").write_text(
        "ATHENA_WORKGROUP=analytics\nATHENA_DATABASE=report\nATHENA_OUTPUT_LOCATION=s3://res-bucket/some/key\nAWS_REGION=eu-west-1\n",
        encoding="utf-8",
    )
    (tmp_path / "main.tf").write_text(
        'resource "aws_athena_database" "wh" {\n  name = "warehouse"\n}\n', encoding="utf-8"
    )
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="p")
    athena = [i for i in doc.instances if i.db_type == "athena"]
    assert [i.instance for i in athena] == ["analytics"]
    assert athena[0].environment == "eu-west-1"
    dbs = next(e for e in athena[0].evidence if e.symbol == "databases")
    assert dbs.detail == "databases=report,warehouse"
    assert any(e.detail == "output=s3://res-bucket/" for e in athena[0].evidence)


def test_athena_without_workgroup_creates_nameless_instance(tmp_path):
    (tmp_path / "etl.py").write_text(
        "import awswrangler as wr\ndf = wr.athena.read_sql_query('SELECT 1', database='sales')\n", encoding="utf-8"
    )
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="p")
    athena = [i for i in doc.instances if i.db_type == "athena"]
    assert len(athena) == 1 and athena[0].instance is None
    assert any(e.detail == "databases=sales" for e in athena[0].evidence)


def test_technology_detector_athena_patterns(tmp_path):
    (tmp_path / "a.py").write_text('import boto3\nc = boto3.client("athena")\n', encoding="utf-8")
    (tmp_path / "b.py").write_text("import awswrangler as wr\n", encoding="utf-8")
    tech = TechnologyDetector().detect(ScanContext(tmp_path), project_id="p")
    entry = next(t for t in tech.technologies if t.canonical_id == "aws-athena")
    assert {e.path for e in entry.evidence} >= {"a.py", "b.py"}
    assert any(e.path == "a.py" and e.line == 2 for e in entry.evidence)


def test_placeholder_forms_in_table_names():
    for name in ("t_{ctx}", "t_${ctx}", "t_%s", "t_%(ctx)s", "t_{{ ctx }}".replace(" ", ""), "{table}"):
        assert is_valid_table_name(name), name
    assert not is_valid_table_name("bad name")
    assert not is_valid_table_name("a{b")


def test_placeholder_extraction_in_embedded_sql(tmp_path):
    (tmp_path / "q.py").write_text(
        "a = 'SELECT * FROM t_${ctx}'\n"
        "b = 'SELECT * FROM u_%s'\n"
        "c = 'SELECT * FROM v_%(x)s'\n"
        "d = 'SELECT * FROM w_{{ ctx }}'\n"
        "e = 'SELECT * FROM x_{}'.format(1)\n",
        encoding="utf-8",
    )
    doc = DatabaseDetector().detect(ScanContext(tmp_path), project_id="p")
    got = {t.table for t in doc.tables if t.dynamic}
    assert got == {"t_${ctx}", "u_%s", "v_%(x)s", "w_{{ctx}}", "x_{}"}


def test_concat_preserves_line_numbers():
    src = 'a = "x"\nq = "SELECT * FROM t_" + n + " WHERE 1"\n'
    assert "{n}" in join_concatenations(src)
    assert join_concatenations(src).count("\n") == src.count("\n")


def test_fixture_path_rules():
    for p in ("tests/a.sql", "src/Test/x.py", "a/fixtures/b.sql", "pkg/__tests__/x.ts", "examples/q.py",
              "d/testdata/x", "src/test_app.py", "src/app_test.py", "src/conftest.py"):
        assert is_fixture_path(p), p
    for p in ("src/app.py", "src/contest.py", "latest/app.py", "src/testing_utils.py"):
        assert not is_fixture_path(p), p
