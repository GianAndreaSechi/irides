"""Curated override file (irides.prism.yaml): schema, application, provenance, rendering, discovery and safety."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from irides_prism import PrismOptions, run_prism
from irides_prism.cli.standalone import build_standalone_parser, main as prism_main, options_from_args
from irides_prism.scan.detectors import DatabaseDetector, ScanContext, TechnologyDetector
from irides_prism.override import (
    MAX_NESTING_DEPTH,
    MAX_OVERRIDE_BYTES,
    OverrideError,
    apply_override,
    load_override,
)

import sys

sys.path.insert(0, str(Path(__file__).parent))
from test_athena_fixture import _build_fixture  # noqa: E402

FULL = """\
version: 1
database:
  summary: "Athena only: workgroup analytics, databases report and warehouse."
  instances:
    remove:
      - {db_type: mysql}
    set:
      - match: {db_type: athena, instance: analytics}
        values: {environment: production, host: "https://athena.us-east-1.amazonaws.com:443/x"}
    add:
      - {db_type: redshift, instance: wh, host: "user:pw@redshift.example.com", port: 5439, environment: prod, note: "manual"}
  tables:
    remove:
      - {table: "sales_summary_2022q*"}
    set:
      - match: {table: other_table, schema_name: report}
        values: {usage: [read, write]}
    add:
      - {table: fact_sales_summary, schema_name: warehouse, instance: analytics, db_type: athena, usage: [read]}
      - {table: "sales_summary_{context}", schema_name: report, db_type: athena, dynamic: true, usage: [read], note: "built in report_builder.py"}
  doubts:
    resolve:
      - {kind: dynamic_table, subject: "report.sales_summary_{context}", resolution: "Resolved by hand: one table per context."}
technology:
  summary: "Curated stack."
  add:
    - {canonical_id: aws-athena, name: AWS Athena, category: database, purpose: "Analytics queries"}
    - {canonical_id: my-tool, name: My Tool, category: tooling}
  remove: [mysql]
"""


def _scan(root, project="worker"):
    ctx = ScanContext(root)
    tech = TechnologyDetector().detect(ctx, project_id=project, project_path=".")
    db = DatabaseDetector().detect(ctx, project_id=project, project_path=".", technology_doc=tech)
    return db, tech


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "worker"
    root.mkdir()
    _build_fixture(root)
    return root


def _write(root, text, name="irides.prism.yaml"):
    (root / name).write_text(text, encoding="utf-8")
    return root / name


def _run(repo, tmp_path, **opts):
    out = tmp_path / "out"
    report = run_prism(PrismOptions(paths=[str(repo)], output_dir=str(out), save_metadata=False, export_markdown=False, export_okf=False, **opts))
    return report, out


def _db_md(out):
    return next(out.rglob("database.md")).read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------ application
def test_full_override_add_remove_set_and_provenance(repo):
    path = _write(repo, FULL)
    db, tech = _scan(repo)
    ov, lines = load_override(path)
    new_db, new_tech, summary = apply_override(db, tech, ov, lines, file_name=path.name)

    assert new_db.summary.startswith("Athena only")
    types = [(i.db_type, i.instance) for i in new_db.instances]
    assert ("mysql", None) not in types and ("redshift", "wh") in types
    athena = next(i for i in new_db.instances if i.db_type == "athena")
    assert athena.environment == "production" and athena.provenance == "override" and athena.host == "athena.us-east-1.amazonaws.com" and athena.port == 443
    redshift = next(i for i in new_db.instances if i.db_type == "redshift")
    assert redshift.host == "redshift.example.com" and "pw" not in str(redshift.model_dump()) and redshift.port == 5439
    assert redshift.provenance == "override" and redshift.confidence == "high"
    ev = redshift.evidence[-1]
    assert (ev.path, ev.detail) == ("irides.prism.yaml", "override: manual") and ev.line and ev.line > 1

    names = [t.table for t in new_db.tables]
    assert "sales_summary_2022q1_20220509_103100" not in names  # glob removal
    wh = next(t for t in new_db.tables if t.table == "fact_sales_summary")
    assert wh.provenance == "override" and wh.instance == "analytics" and wh.usage == ["read"] and wh.confidence == "high"
    dyn = next(t for t in new_db.tables if t.table == "sales_summary_{context}")
    assert dyn.dynamic and dyn.provenance == "override" and dyn.evidence[0].detail == "override: built in report_builder.py"
    other = next(t for t in new_db.tables if t.table == "other_table")
    assert other.usage == ["read", "write"] and other.provenance == "override"
    # untouched entries stay generated
    assert next(t for t in new_db.tables if t.table == "prefix_{name}").provenance == "rule"

    # doubts: explicit resolve + auto-resolution for removed entries
    by_subject = {d.subject: d for d in new_db.doubts}
    assert by_subject["report.sales_summary_{context}"].resolved
    assert by_subject["report.sales_summary_{context}"].resolution.startswith("Resolved by hand")
    assert by_subject["sales_summary_2022q1_20220509_103100"].resolved  # removed table
    assert by_subject["mysql"].resolved  # removed instance
    assert not by_subject["prefix_{name}"].resolved

    tids = {t.canonical_id: t for t in new_tech.technologies}
    assert "mysql" not in tids and tids["my-tool"].provenance == "override"
    assert tids["aws-athena"].purpose == "Analytics queries" and tids["aws-athena"].provenance == "override"
    assert new_tech.summary == "Curated stack."

    assert summary.status == "applied" and (summary.added, summary.changed, summary.removed) == (2, 5, 3)
    assert "table sales_summary_2022q1_20220509_103100" in summary.removed_items
    assert "instance mysql" in summary.removed_items and "technology mysql" in summary.removed_items
    # the inputs are not mutated
    assert any(i.db_type == "mysql" for i in db.instances)


def test_unmatched_rules_are_reported(repo):
    path = _write(repo, "database:\n  tables:\n    remove:\n      - {table: nothing_like_this}\n  instances:\n    remove:\n      - {db_type: oracle}\n")
    db, tech = _scan(repo)
    ov, lines = load_override(path)
    _, _, summary = apply_override(db, tech, ov, lines, file_name=path.name)
    assert summary.removed == 0 and len(summary.unmatched) == 2


def test_add_existing_entry_updates_instead_of_duplicating(repo):
    path = _write(repo, "database:\n  tables:\n    add:\n      - {table: other_table, schema_name: report, db_type: redshift, usage: [write]}\n")
    db, tech = _scan(repo)
    ov, lines = load_override(path)
    new_db, _, summary = apply_override(db, tech, ov, lines, file_name=path.name)
    rows = [t for t in new_db.tables if t.table == "other_table"]
    assert len(rows) == 1 and rows[0].db_type == "redshift" and rows[0].usage == ["write"] and summary.added == 0 and summary.changed == 1


def test_overrides_win_over_ai_added_items(repo):
    from irides_core import DatabaseTableEntry

    path = _write(repo, "database:\n  tables:\n    remove:\n      - {table: ai_table}\n    set:\n      - match: {table: ai_other}\n        values: {db_type: athena}\n")
    db, tech = _scan(repo)
    db = db.model_copy(deep=True)
    db.tables += [
        DatabaseTableEntry(table="ai_table", db_type="mysql", provenance="ai-verified"),
        DatabaseTableEntry(table="ai_other", db_type="mysql", provenance="ai-unverified"),
    ]
    ov, lines = load_override(path)
    new_db, _, _ = apply_override(db, tech, ov, lines, file_name=path.name)
    assert "ai_table" not in [t.table for t in new_db.tables]
    other = next(t for t in new_db.tables if t.table == "ai_other")
    assert other.db_type == "athena" and other.provenance == "override"


# ------------------------------------------------------------------------------------------------ rendering / run
def test_run_prism_applies_override_and_renders_provenance(repo, tmp_path):
    _write(repo, FULL)
    report, out = _run(repo, tmp_path)
    assert report.ok
    result = report.targets[0]
    assert result.override_applied and result.override_applied.status == "applied" and result.override_applied.removed >= 3
    md = _db_md(out)
    assert "_(override)_" in md
    body = md.split("# Database Overview")[1].split("## Doubts")[0]
    assert "mysql" not in body and "sales_summary_2022q1" not in body
    assert "`irides.prism.yaml:" in md  # evidence points at the override file
    assert "(resolved)" in md
    tech_md = next(out.rglob("technology.md")).read_text(encoding="utf-8")
    assert "My Tool" in tech_md and "_(override)_" in tech_md
    data = json.loads(json.dumps(report.model_dump(mode="json")))
    assert data["targets"][0]["override_applied"]["file"] == "irides.prism.yaml"


def test_no_override_file_output_is_unchanged_and_report_has_no_override_key(repo, tmp_path):
    report, out = _run(repo, tmp_path)
    assert report.targets[0].override_applied is None
    assert "override_applied" not in report.model_dump(mode="json")["targets"][0]
    assert "_(override)_" not in _db_md(out)
    db, tech = _scan(repo)
    from irides_prism.render.markdown import render_database_markdown

    assert _db_md(out) == render_database_markdown(db)


def test_override_file_is_not_detection_evidence(repo):
    _write(repo, "database:\n  instances:\n    add:\n      - {db_type: mongodb, instance: from_override_only, host: mongo.example.com}\n")
    (repo / "irides.prism.yml").write_text("mysql://u:p@evil.example.com/db\n", encoding="utf-8")
    db, tech = _scan(repo)
    assert all(i.db_type != "mongodb" for i in db.instances)
    assert all("irides.prism" not in e.path for i in db.instances for e in i.evidence)
    assert "evil.example.com" not in json.dumps(db.model_dump(mode="json"))
    ctx = ScanContext(repo)
    assert not any(p.name.startswith("irides.prism.") for p in ctx.files)


def test_yml_extension_is_accepted(repo, tmp_path):
    _write(repo, "technology:\n  summary: from yml\n", name="irides.prism.yml")
    report, _ = _run(repo, tmp_path)
    assert report.targets[0].override_applied.file == "irides.prism.yml" and report.targets[0].technology_doc.summary == "from yml"


def test_explicit_override_file_wins_over_project_file(repo, tmp_path):
    _write(repo, "technology:\n  summary: project file\n")
    explicit = tmp_path / "elsewhere.yaml"
    explicit.write_text("technology:\n  summary: explicit file\n", encoding="utf-8")
    report, _ = _run(repo, tmp_path, override_file=str(explicit))
    assert report.targets[0].technology_doc.summary == "explicit file"
    assert report.targets[0].override_applied.file == "elsewhere.yaml"


def test_explicit_override_file_inside_repo_is_not_scanned(repo, tmp_path):
    inside = repo / "docs"
    inside.mkdir()
    f = inside / "curated.yaml"
    f.write_text("database:\n  instances:\n    add:\n      - {db_type: mongodb, instance: only_here}\n", encoding="utf-8")
    report, _ = _run(repo, tmp_path, override_file=str(f))
    assert any(i.db_type == "mongodb" for i in report.targets[0].database_doc.instances)
    ctx = ScanContext(repo, exclude_paths=[f])
    assert f.resolve() not in [p.resolve() for p in ctx.files]


def test_explicit_override_file_must_exist(repo, tmp_path):
    with pytest.raises(ValueError, match="override-file"):
        run_prism(PrismOptions(paths=[str(repo)], dry_run=True, override_file=str(tmp_path / "missing.yaml")))
    assert prism_main([str(repo), "--dry-run", "--override-file", str(tmp_path / "missing.yaml")]) == 1


def test_monorepo_each_subproject_uses_its_own_file(tmp_path):
    root = tmp_path / "mono"
    for name in ("svc_a", "svc_b"):
        d = root / "services" / name
        d.mkdir(parents=True)
        (d / "requirements.txt").write_text("psycopg2\n", encoding="utf-8")
        (d / "app.py").write_text('import psycopg2\nconn = psycopg2.connect("postgresql://u:p@db.example.com/x")\nQ = "SELECT * FROM public.t1"\n', encoding="utf-8")
    (root / "services" / "svc_a" / "irides.prism.yaml").write_text("technology:\n  summary: summary of A\n", encoding="utf-8")
    report = run_prism(
        PrismOptions(paths=[str(root)], mode="monorepo", project_dirs=["services/svc_a", "services/svc_b"], dry_run=True, save_metadata=False, export_markdown=False, export_okf=False)
    )
    by_path = {t.relative_path: t for t in report.targets}
    assert by_path["services/svc_a"].technology_doc.summary == "summary of A"
    assert by_path["services/svc_a"].override_applied.status == "applied"
    assert by_path["services/svc_b"].override_applied is None
    assert by_path["services/svc_b"].technology_doc.summary != "summary of A"


# ------------------------------------------------------------------------------------------------ validation
@pytest.mark.parametrize(
    "text,needle",
    [
        ("database:\n  tables:\n    add:\n      - {table: t, db_type: x, bogus: 1}\nextra_top: 1\n", "unknown key(s)"),
        ("version: 2\n", "version"),
        ("database:\n  tables:\n    add:\n      - {table: t}\n", "db_type"),
        ("database:\n  tables:\n    add:\n      - {table: t, db_type: x, usage: [teleport]}\n", "usage"),
        ("- just\n- a list\n", "mapping"),
        ("database: [unclosed\n", "YAML syntax error"),
        ("a: &x [1]\nb: *x\n", "anchors"),
        ("database:\n  doubts:\n    resolve:\n      - {kind: not_a_kind, subject: s, resolution: r}\n", "kind"),
    ],
)
def test_invalid_files_raise_clear_errors(tmp_path, text, needle):
    f = tmp_path / "irides.prism.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(OverrideError) as exc:
        load_override(f)
    assert needle in str(exc.value)


def test_unknown_keys_are_listed_with_their_paths(tmp_path):
    f = tmp_path / "o.yaml"
    f.write_text("database:\n  tables:\n    add:\n      - {table: t, db_type: x, bogus: 1}\nextra_top: 1\n", encoding="utf-8")
    with pytest.raises(OverrideError) as exc:
        load_override(f)
    msg = str(exc.value)
    assert "database.tables.add[0].bogus" in msg and "extra_top" in msg


def test_error_messages_never_echo_file_content(tmp_path):
    f = tmp_path / "o.yaml"
    f.write_text("database:\n  summary: [SECRET-VALUE-123\n", encoding="utf-8")
    with pytest.raises(OverrideError) as exc:
        load_override(f)
    assert "SECRET-VALUE-123" not in str(exc.value)
    f.write_text("database:\n  tables:\n    add:\n      - {table: SECRET-VALUE-123, db_type: [x]}\n", encoding="utf-8")
    with pytest.raises(OverrideError) as exc:
        load_override(f)
    assert "SECRET-VALUE-123" not in str(exc.value)


def test_size_cap(tmp_path):
    f = tmp_path / "o.yaml"
    f.write_text("technology:\n  summary: " + "a" * (MAX_OVERRIDE_BYTES + 10) + "\n", encoding="utf-8")
    with pytest.raises(OverrideError, match="larger than"):
        load_override(f)


def test_python_object_tags_are_not_executed(tmp_path):
    f = tmp_path / "o.yaml"
    marker = tmp_path / "pwned"
    f.write_text(f"database:\n  summary: !!python/object/apply:os.system ['touch {marker}']\n", encoding="utf-8")
    with pytest.raises(OverrideError):
        load_override(f)
    assert not marker.exists()


def test_symlinked_override_in_repo_is_refused(repo, tmp_path):
    secret = tmp_path / "outside.yaml"
    secret.write_text("technology:\n  summary: leaked\n", encoding="utf-8")
    os.symlink(secret, repo / "irides.prism.yaml")
    report, _ = _run(repo, tmp_path)
    res = report.targets[0]
    assert res.override_applied.status == "error" and "symbolic link" in res.override_applied.error
    assert res.technology_doc.summary != "leaked"


def test_invalid_file_is_reported_and_run_continues_with_generated_docs(repo, tmp_path):
    _write(repo, "database:\n  tables:\n    add:\n      - {table: t}\n")
    report, out = _run(repo, tmp_path)
    assert report.ok  # warn + continue (documented)
    res = report.targets[0]
    assert res.override_applied.status == "error" and "db_type" in res.override_applied.error
    assert any("override file irides.prism.yaml ignored" in w for w in report.warnings)
    assert "_(override)_" not in _db_md(out) and res.database_doc.tables


def test_secrets_in_free_text_and_hosts_are_redacted(repo):
    path = _write(
        repo,
        "database:\n  summary: 'uses password=SuperSecretPassw0rd123 for x'\n  instances:\n    add:\n"
        "      - {db_type: mysql, instance: y, host: 'mysql://root:topsecret@db.internal:3306/y'}\n",
    )
    db, tech = _scan(repo)
    ov, lines = load_override(path)
    new_db, _, _ = apply_override(db, tech, ov, lines, file_name=path.name)
    dumped = json.dumps(new_db.model_dump(mode="json"))
    assert "SuperSecretPassw0rd123" not in dumped and "topsecret" not in dumped
    inst = next(i for i in new_db.instances if i.instance == "y")
    assert inst.host == "db.internal" and inst.port == 3306


def test_rendering_escapes_override_values(repo, tmp_path):
    _write(repo, "database:\n  tables:\n    add:\n      - {table: 'x|y`z', db_type: 'a|b', note: 'n|ote'}\n")
    report, out = _run(repo, tmp_path)
    md = _db_md(out)
    row = next(line for line in md.splitlines() if "x" in line and "_(override)_" in line)
    assert "x\\|y'z" in row and "a\\|b" in row


def test_cli_flag_maps_to_options():
    args = build_standalone_parser().parse_args(["--override-file", "/tmp/o.yaml"])
    assert options_from_args(args).override_file == "/tmp/o.yaml"
    assert options_from_args(build_standalone_parser().parse_args([])).override_file is None


def test_override_applied_after_ai_and_agent(repo, tmp_path, monkeypatch):
    """The override is the last step: it removes an item the agent/AI stage added and wins on conflicts."""
    from irides_prism.pipeline import runner

    monkeypatch.setenv("LITELLM_API_KEY", "sk-test-not-real")
    _write(repo, "database:\n  tables:\n    remove:\n      - {table: ai_added_table}\n")
    seen = {}
    real = runner._apply_project_override

    def spy(opts, target, db_doc, tech_doc, report):
        seen["tables"] = [t.table for t in db_doc.tables]
        return real(opts, target, db_doc, tech_doc, report)

    from irides_core import DatabaseTableEntry
    from irides_prism.pipeline.llm_stages import LlmStageResult

    def fake_stages(ctx, db_doc, tech_doc, **kw):
        db = db_doc.model_copy(deep=True)
        db.tables.append(DatabaseTableEntry(table="ai_added_table", db_type="athena", provenance="ai-verified"))
        return LlmStageResult(db, tech_doc)

    monkeypatch.setattr(runner, "run_llm_stages", fake_stages)
    monkeypatch.setattr(runner, "_apply_project_override", spy)
    report, _ = _run(repo, tmp_path)
    assert "ai_added_table" in seen["tables"]  # the override saw the AI-added table ...
    assert "ai_added_table" not in [t.table for t in report.targets[0].database_doc.tables]  # ... and removed it


# --- nesting / recursion safety ------------------------------------------------------------------
def _nested_lists(depth: int) -> str:
    return "database:\n  summary: " + "[" * depth + "]" * depth + "\n"


def test_deeply_nested_file_is_refused_without_recursion_error(tmp_path):
    """PyYAML itself can blow the stack on very deep input: it must surface as an OverrideError."""
    f = tmp_path / "o.yaml"
    f.write_text(_nested_lists(8000), encoding="utf-8")
    with pytest.raises(OverrideError, match="nested too deeply"):
        load_override(f)


def test_nesting_depth_cap_is_enforced_before_validation(tmp_path):
    """A structure PyYAML can parse is still refused by the depth guard in ``_plain``."""
    f = tmp_path / "o.yaml"
    f.write_text(_nested_lists(MAX_NESTING_DEPTH + 1), encoding="utf-8")
    with pytest.raises(OverrideError, match=f"max {MAX_NESTING_DEPTH} levels"):
        load_override(f)


def test_normal_nesting_is_accepted(tmp_path):
    f = tmp_path / "o.yaml"
    f.write_text(
        "database:\n  instances:\n    add:\n      - {db_type: mysql, instance: db1}\n",
        encoding="utf-8",
    )
    override, _ = load_override(f)
    assert override.database.instances.add[0].db_type == "mysql"


def test_deeply_nested_project_override_does_not_fail_the_run(repo, tmp_path):
    """A repo cannot break the workspace with a deep override file: warn, keep the generated docs."""
    _write(repo, _nested_lists(8000))
    report, out = _run(repo, tmp_path)
    assert report.ok
    res = report.targets[0]
    assert res.override_applied.status == "error"
    assert "nested too deeply" in res.override_applied.error
    assert any("override file irides.prism.yaml ignored" in w for w in report.warnings)
    assert res.database_doc.tables  # generated documents kept
    assert "_(override)_" not in _db_md(out)
