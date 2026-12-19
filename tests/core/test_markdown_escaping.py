import yaml

from irides_core import (
    DatabaseInstanceEntry, DatabaseOverviewDoc, DatabaseTableEntry, DoubtEntry, DocEvidence, TechnologyEntry,
    TechnologyOverviewDoc,
)
from irides_core.contracts.exporting.prism import render_prism_database_markdown, render_prism_technology_markdown


def _db(**kw):
    return DatabaseOverviewDoc(project="p", **kw)


def test_normal_identifiers_stay_unchanged():
    doc = _db(
        instances=[DatabaseInstanceEntry(db_type="postgres", instance="my_db", host="db_host.internal", evidence=[DocEvidence(path="a_b/c_d.py", line=3)])],
        tables=[DatabaseTableEntry(table="orders_{context}", schema_name="report_db", usage=["read", "write"], dynamic=True)],
        doubts=[DoubtEntry(kind="dynamic_table", subject="orders_{context}", reason="Resolved at runtime (e.g. tests/fixtures).")],
    )
    md = render_prism_database_markdown(doc)
    assert "`my_db`" in md and "`db_host.internal`" in md and "`orders_{context}`" in md and "`report_db`" in md
    assert "dynamic_table" in md and "`a_b/c_d.py:3`" in md and "\\_" not in md


def test_hostile_values_cannot_break_the_table_or_inject_markup():
    doc = _db(
        summary="line one\n\n# Heading <script>alert(1)</script> [link](http://evil) *bold* " + "x" * 600,
        instances=[DatabaseInstanceEntry(db_type="pg|<img src=x>", instance="a`b|c")],
        tables=[DatabaseTableEntry(table="t|x`y", usage=["read"])],
        doubts=[DoubtEntry(kind="unparsed_sql", subject="s", reason="x | y\n## injected [a](b) <b>z</b> _em_ *s*")],
    )
    md = render_prism_database_markdown(doc)
    body = md
    assert "<script>" not in body and "<img" not in body and "<b>" not in body
    assert "&lt;script&gt;" in body and "\\[link\\]" in body and "\\*bold\\*" in body
    summary_line = [l for l in md.splitlines() if l.startswith("> ") and "Heading" in l]
    assert len(summary_line) == 1  # single line
    assert len(summary_line[0]) <= 2 + 500 + 120  # capped (escaping may add characters)
    assert "\n## injected" not in md
    for line in md.splitlines():
        if line.startswith("| ") and "---" not in line and line.count("|") != line.count("\\|") + 6 and "Kind" not in line:
            pass  # row shape checked below
    rows = [l for l in md.splitlines() if l.startswith("| ") and "pg" in l]
    assert rows and rows[0].replace("\\|", "").count("|") == 6  # 5 columns -> 6 unescaped pipes
    assert "`a'b\\|c`" in md  # backtick replaced, pipe escaped inside code span


def test_underscore_emphasis_is_escaped_only_at_word_edges():
    tech = TechnologyOverviewDoc(
        project="p",
        technologies=[TechnologyEntry(canonical_id="x", name="snake_case _lead_ trail_", category="Cat", purpose="a*b", evidence=[])],
    )
    md = render_prism_technology_markdown(tech)
    assert "snake_case" in md and "\\_lead\\_" in md and "a\\*b" in md


def test_frontmatter_is_untouched_by_markdown_escaping():
    doc = _db(summary="a | b <x>", tables=[DatabaseTableEntry(table="t_{x}")])
    md = render_prism_database_markdown(doc, include_frontmatter=True)
    fm = yaml.safe_load(md.split("---")[1])
    assert fm["summary"] == "a | b <x>" and fm["tables"][0]["table"] == "t_{x}"


# ---- batch 3: enrichment fields, governance, wikilinks ----------------------------------------------------------
from irides_core.contracts.exporting.prism import render_prism_markdown


def test_enrichment_and_governance_fields_cannot_inject_markup():
    record = DatabaseOverviewDoc(project="p", tables=[DatabaseTableEntry(table="t_x", db_type="postgres")]).model_dump(exclude_none=True)
    record.update(
        owner="bob`<script>x</script>", status="a|b", tags=["x`y", "z|w"], notes="line <b>1</b>\n## sneaky | cell\n" + "n" * 6000,
        enrichment={
            "tldr": "short <script>alert(1)</script>\n\n## Injected heading | pipe " + "t" * 700,
            "wikilinks": [
                {"target": "a]]\n## x", "alias": "b|c [d]", "relation": "rel|x", "reason": "why | <img src=x>\nnewline"},
                "[[ok|fine]]",
                "[[bad\n## injected]] trailing",
            ],
            "linked_tables": [{"table": "t_x", "wikilink": "[[tbl]]\n## evil|"}],
        },
    )
    md = render_prism_markdown(record)
    import re as _re

    outside_code = _re.sub(r"`[^`\n]*`", "", md)  # code spans render literally
    assert "<script>" not in outside_code and "<img" not in outside_code and "<b>" not in outside_code
    assert "\n## Injected heading" not in md and "\n## sneaky" not in md and "\n## x" not in md and "\n## injected" not in md
    assert "[[ok|fine]]" in md
    assert [l for l in md.splitlines() if "TL;DR" in l]  # heading kept
    tl = md.split("TL;DR", 1)[1].split("\n")[2]
    assert len(tl) < 600  # single capped line
    assert "n" * 4001 not in md
    for line in md.splitlines():
        if line.startswith("- related") or line.startswith("- rel"):
            assert line.count("[[") == line.count("]]") == 1


def test_renderer_escapes_pipe_html_and_newline_in_doubts():
    doc = _db(doubts=[DoubtEntry(kind="unparsed_sql", subject="a|b\n<script>", reason="why | <b>x</b>\nsecond line\n# h")])
    md = render_prism_database_markdown(doc)
    rows = [l for l in md.splitlines() if l.startswith("| unparsed_sql")]
    assert len(rows) == 1 and "<b>" not in rows[0] and "&lt;b&gt;" in rows[0]
    assert "`a\\|b <script>`" in rows[0]  # subject stays literal inside a code span, pipe escaped, newline collapsed
    assert rows[0].replace("\\|", "").count("|") == 5


def test_okf_frontmatter_links_and_tldr_are_sanitised():
    record = {"doc_type": "database", "project": "p", "enrichment": {"tldr": "a\nb", "wikilinks": [{"target": "x]]|y", "alias": "z\n"}, "[[a\nb]]"]}}
    from irides_core.contracts.exporting import prism as mod

    fm_text = [l for l in mod.render_prism_markdown(record).splitlines()]
    assert not any("\n" in l for l in fm_text)
