import os

import pytest

from irides_core import DatabaseOverviewDoc, TechnologyOverviewDoc
from irides_prism.llm.apply import _apply_db_refinements, _apply_tech_refinements
from irides_prism.llm.outcomes import RefinementReport
from irides_prism.scan.detectors import ScanContext
from irides_prism.llm.verification import verify_citation

SRC = "import psycopg2  # postgres\n\n\ndef load():\n    cur.execute(\"SELECT id FROM Ledger_Entries WHERE x = 1\")\n    return cur\n\n\n# end\n"


@pytest.fixture
def ctx(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "repo.py").write_text(SRC, encoding="utf-8")
    return ScanContext(tmp_path)


def test_valid_citation_accepted_incl_window_whitespace_and_case(ctx):
    assert verify_citation(ctx, "app/repo.py", 5, 'SELECT id FROM Ledger_Entries', ["ledger_entries"])
    assert verify_citation(ctx, "app/repo.py", 5, "select  id   from ledger_entries", ["ledger_entries"])  # case-insens.
    assert verify_citation(ctx, "app/repo.py", 6, "SELECT id FROM Ledger_Entries", ["ledger_entries"])  # +-2 window
    assert verify_citation(ctx, "./app/repo.py", 1, "import psycopg2", ["psycopg2"])


def test_forged_line_or_quote_rejected(ctx):
    assert not verify_citation(ctx, "app/repo.py", 99, "SELECT id FROM Ledger_Entries")  # out of range
    assert not verify_citation(ctx, "app/repo.py", 9, "SELECT id FROM Ledger_Entries")  # too far from line 5
    assert not verify_citation(ctx, "app/repo.py", 5, "DROP TABLE ledger_entries")
    assert not verify_citation(ctx, "app/repo.py", 0, "import psycopg2")
    assert not verify_citation(ctx, "app/repo.py", True, "import psycopg2")
    assert not verify_citation(ctx, "app/repo.py", 5, "")
    assert not verify_citation(ctx, "app/repo.py", 5, None)
    assert not verify_citation(ctx, "app/missing.py", 1, "import psycopg2")


def test_identifier_must_be_in_window(ctx):
    assert not verify_citation(ctx, "app/repo.py", 1, "import psycopg2", ["ledger_entries"])
    assert not verify_citation(ctx, "app/repo.py", 5, "SELECT id FROM Ledger_Entries", ["ledger_entries"], required=["public"])
    assert verify_citation(ctx, "app/repo.py", 5, "SELECT id FROM Ledger_Entries", ["LEDGER_ENTRIES"])
    assert verify_citation(ctx, "app/repo.py", 5, "SELECT id FROM Ledger_Entries", [("nope", "ledger_entries")])  # any-of
    assert not verify_citation(ctx, "app/repo.py", 5, "SELECT id FROM Ledger_Entries", ["nope", "LEDGER_ENTRIES"])  # all-of


def test_path_traversal_absolute_and_symlink_escape_rejected(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("SELECT a FROM leaked_table\n", encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "ok.py").write_text("SELECT a FROM fine_table\n", encoding="utf-8")
    os.symlink(outside / "secret.py", proj / "link.py")
    c = ScanContext(proj)
    assert verify_citation(c, "ok.py", 1, "SELECT a FROM fine_table", ["fine_table"])
    assert not verify_citation(c, "../outside/secret.py", 1, "SELECT a FROM leaked_table")
    assert not verify_citation(c, "a/../../outside/secret.py", 1, "SELECT a FROM leaked_table")
    assert not verify_citation(c, str(outside / "secret.py"), 1, "SELECT a FROM leaked_table")
    assert not verify_citation(c, "/etc/passwd", 1, "root")
    assert not verify_citation(c, "link.py", 1, "SELECT a FROM leaked_table", ["leaked_table"])


def _db():
    return DatabaseOverviewDoc(project="p")


GOOD = {"table": "ledger_entries", "usage": ["read"], "path": "app/repo.py", "line": 5, "quote": "FROM Ledger_Entries"}
FORGED = {"table": "ghost_table", "usage": ["read"], "path": "app/repo.py", "line": 5, "quote": "FROM ghost_table"}
WRONG_ID = {"table": "other_table", "path": "app/repo.py", "line": 5, "quote": "SELECT id FROM Ledger_Entries"}


def test_unverified_tables_dropped_by_default_and_counted(ctx):
    rep = RefinementReport()
    out = _apply_db_refinements(_db(), {"additional_tables": [GOOD, FORGED, WRONG_ID]}, ctx, False, rep)
    assert [t.table for t in out.tables] == ["ledger_entries"]
    t = out.tables[0]
    assert t.provenance == "ai-verified" and t.confidence == "medium"
    assert (t.evidence[0].path, t.evidence[0].line, t.evidence[0].detail) == ("app/repo.py", 5, "AI-cited")
    assert (rep.verified, rep.unverified, rep.dropped) == (1, 0, 2)
    assert not out.doubts


def test_keep_unverified_flags_low_confidence_and_doubt(ctx):
    rep = RefinementReport()
    out = _apply_db_refinements(_db(), {"additional_tables": [GOOD, FORGED]}, ctx, True, rep)
    by = {t.table: t for t in out.tables}
    assert by["ghost_table"].provenance == "ai-unverified" and by["ghost_table"].confidence == "low"
    assert by["ledger_entries"].provenance == "ai-verified"
    assert [(d.kind, d.subject) for d in out.doubts] == [("ai_unverified", "ghost_table")]
    assert (rep.verified, rep.unverified, rep.dropped) == (1, 1, 0)


def test_unverified_item_with_hostile_path_does_not_keep_path(ctx):
    item = {"table": "x_tbl", "path": "../../etc/passwd", "line": 3, "quote": "x_tbl"}
    out = _apply_db_refinements(_db(), {"additional_tables": [item]}, ctx, True, RefinementReport())
    assert out.tables[0].evidence[0].path == "." and out.tables[0].evidence[0].line is None


def test_instances_and_technologies_verified(ctx):
    rep = RefinementReport()
    db = _apply_db_refinements(
        _db(),
        {
            "additional_instances": [
                {"db_type": "postgres", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"},
                {"db_type": "mysql", "instance": "billing", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"},
            ]
        },
        ctx,
        False,
        rep,
    )
    assert [(i.db_type, i.provenance) for i in db.instances] == [("postgres", "ai-verified")]
    tech = _apply_tech_refinements(
        TechnologyOverviewDoc(project="p"),
        {
            "additional_technologies": [
                {"canonical_id": "psycopg2", "name": "psycopg2", "category": "databases & caching", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"},
                {"canonical_id": "kafka", "name": "Kafka", "category": "Messaging & Streaming", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"},
            ]
        },
        ctx,
        False,
        rep,
    )
    assert [(t.canonical_id, t.provenance) for t in tech.technologies] == [("psycopg2", "ai-verified")]
    assert (rep.verified, rep.dropped) == (2, 2)


def test_no_context_means_nothing_verifiable():
    out = _apply_db_refinements(_db(), {"additional_tables": [GOOD]})
    assert out.tables == []


def test_removals_never_delete_and_require_reason(ctx):
    from irides_core import DatabaseTableEntry

    doc = DatabaseOverviewDoc(project="p", tables=[DatabaseTableEntry(table="select"), DatabaseTableEntry(table="keep")])
    rep = RefinementReport()
    out = _apply_db_refinements(
        doc, {"remove_tables": [{"table": "select", "reason": "SQL keyword"}, {"table": "keep"}, "keep"]}, ctx, False, rep
    )
    assert [t.table for t in out.tables] == ["select", "keep"]  # nothing deleted
    assert [(d.kind, d.subject) for d in out.doubts] == [("ai_suggested_removal", "select")]
    assert [(r.kind, r.name, r.reason, r.action) for r in rep.removed] == [("table", "select", "SQL keyword", "suggested")]
    assert any("reason is required" in n for n in rep.notes)


def test_removal_citing_verified_fixture_or_comment_downgrades_confidence(tmp_path):
    from irides_core import DatabaseTableEntry

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("q = 'SELECT a FROM ghost'\n", encoding="utf-8")
    (tmp_path / "svc.py").write_text("# SELECT a FROM old_tbl\nx = 1\n", encoding="utf-8")
    c = ScanContext(tmp_path)
    doc = DatabaseOverviewDoc(
        project="p",
        tables=[DatabaseTableEntry(table="ghost", confidence="high"), DatabaseTableEntry(table="old_tbl", confidence="high"),
                DatabaseTableEntry(table="live", confidence="high")],
    )
    rep = RefinementReport()
    spec = [
        {"table": "ghost", "reason": "only in a test", "path": "tests/test_x.py", "line": 1, "quote": "FROM ghost"},
        {"table": "old_tbl", "reason": "commented out", "path": "svc.py", "line": 1, "quote": "FROM old_tbl"},
        {"table": "live", "reason": "dubious", "path": "svc.py", "line": 2, "quote": "x = 1"},  # citation fails identifier
    ]
    out = _apply_db_refinements(doc, {"remove_tables": spec}, c, False, rep)
    by = {t.table: t for t in out.tables}
    assert by["ghost"].confidence == "low" and by["old_tbl"].confidence == "low" and by["live"].confidence == "high"
    assert {(r.name, r.action) for r in rep.removed} == {("ghost", "downgraded"), ("old_tbl", "downgraded"), ("live", "suggested")}
    assert [d.subject for d in out.doubts] == ["live"]


def test_technology_removal_is_a_doubt_and_purposes_are_marked_and_capped(ctx):
    from irides_core import TechnologyEntry

    doc = TechnologyOverviewDoc(
        project="p",
        technologies=[TechnologyEntry(canonical_id="redis", name="Redis", category="c", purpose="old"),
                      TechnologyEntry(canonical_id="kafka", name="Kafka", category="c")],
    )
    rep = RefinementReport()
    out = _apply_tech_refinements(
        doc,
        {"remove_technologies": [{"canonical_id": "kafka", "reason": "keyword"}],
         "technology_purposes": {"redis": "Cache " + "x" * 500 + " password=hunter2hunter2"}},
        ctx, False, rep,
    )
    assert [t.canonical_id for t in out.technologies] == ["redis", "kafka"]
    assert out.technologies[0].purpose.startswith("(AI) Cache") and len(out.technologies[0].purpose) <= 210
    assert [(d.kind, d.subject) for d in rep.extra_doubts] == [("ai_suggested_removal", "kafka")]


def test_identifier_charset_min_length_and_unknown_types_are_unverified(ctx):
    bad_db = {"db_type": "frobnicator", "instance": "billing_db", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"}
    rep = RefinementReport()
    assert _apply_db_refinements(_db(), {"additional_instances": [bad_db]}, ctx, False, rep).instances == []
    short = {"table": "ab", "path": "app/repo.py", "line": 5, "quote": "SELECT id FROM Ledger_Entries"}
    weird = {"table": "x;DROP", "path": "app/repo.py", "line": 5, "quote": "SELECT id FROM Ledger_Entries"}
    assert _apply_db_refinements(_db(), {"additional_tables": [short, weird]}, ctx, False, rep).tables == []
    assert rep.dropped == 3
    tech = {"canonical_id": "psycopg2", "name": "psycopg2", "category": "Nonsense", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"}
    out = _apply_tech_refinements(TechnologyOverviewDoc(project="p"), {"additional_technologies": [tech]}, ctx, True, rep)
    assert out.technologies[0].provenance == "ai-unverified" and out.technologies[0].confidence == "low"


def test_every_claimed_identifier_must_match_with_word_boundaries(ctx):
    # table found, but claimed schema is not in the window
    item = {"table": "ledger_entries", "schema_name": "finance", "path": "app/repo.py", "line": 5, "quote": "FROM Ledger_Entries"}
    assert _apply_db_refinements(_db(), {"additional_tables": [item]}, ctx, False, RefinementReport()).tables == []
    # substring only (ledger vs ledger_entries) must not verify
    sub = {"table": "ledger", "path": "app/repo.py", "line": 5, "quote": "FROM Ledger_Entries"}
    assert _apply_db_refinements(_db(), {"additional_tables": [sub]}, ctx, False, RefinementReport()).tables == []
    # both instance and host claimed: host missing -> dropped
    inst = {"db_type": "postgres", "instance": "psycopg2", "host": "db.internal", "path": "app/repo.py", "line": 1, "quote": "import psycopg2"}
    assert _apply_db_refinements(_db(), {"additional_instances": [inst]}, ctx, False, RefinementReport()).instances == []


def test_caps_on_items_and_string_lengths(ctx):
    rep = RefinementReport()
    items = [dict(GOOD, table=f"tbl_{i:03d}") for i in range(150)]
    out = _apply_db_refinements(_db(), {"additional_tables": items, "database_summary": "s" * 900}, ctx, True, rep)
    assert len(out.tables) == 100
    assert len(out.summary) == 500
    assert any("only the first 100" in n for n in rep.notes)
    long_name = dict(GOOD, table="t" * 400)
    out = _apply_db_refinements(_db(), {"additional_tables": [long_name]}, ctx, True, RefinementReport())
    assert len(out.tables[0].table) == 200
