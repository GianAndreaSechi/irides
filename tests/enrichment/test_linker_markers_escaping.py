from irides_core import DatabaseInstanceEntry, DatabaseOverviewDoc, DatabaseTableEntry
from irides_core.contracts.exporting.prism import render_prism_database_markdown
from irides_enrichment.database_md_linker import _parse_markdown_database_mentions


def test_linker_strips_all_prism_markers_and_escaping():
    doc = DatabaseOverviewDoc(
        project="p",
        instances=[
            DatabaseInstanceEntry(db_type="postgres", instance="main_db", provenance="ai-verified", dependency_only=True),
            DatabaseInstanceEntry(db_type="mysql", provenance="ai-unverified"),
        ],
        tables=[
            DatabaseTableEntry(table="orders_{x}", db_type="postgres", schema_name="rep", dynamic=True, from_fixtures=True, provenance="ai-verified", usage=["read"]),
            DatabaseTableEntry(table="we|rd", db_type="postgres", usage=["write"], provenance="ai-unverified"),
        ],
    )
    inst, tables = _parse_markdown_database_mentions(render_prism_database_markdown(doc))
    assert [(i["db_type"], i["instance"]) for i in inst] == [("postgres", "main_db"), ("mysql", "")]
    assert {t["table"] for t in tables} == {"orders_{x}", "we|rd"}
    by = {t["table"]: t for t in tables}
    assert by["orders_{x}"]["schema_name"] == "rep" and by["orders_{x}"]["usage"] == ["read"]


def test_linker_handles_escaped_marker_variants_and_entities():
    body = (
        "## Database Instances\n\n| Type | Instance / DB | Host | Confidence | Evidence |\n| --- | --- | --- | --- | --- |\n"
        "| postgres \\_(AI, verified)\\_ | `a` | | high | |\n| my&amp;db _(dependency only)_ _(AI, unverified)_ | | | low | |\n"
    )
    inst, _ = _parse_markdown_database_mentions(body)
    assert [i["db_type"] for i in inst] == ["postgres", "my&db"]
