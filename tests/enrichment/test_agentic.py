"""Agentic enrichment: tools confinement, deterministic verification, provenance, fallback and flag combinations."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from irides_core.config.storage import FileMetadataStore
from irides_core.ai.agent_settings import resolve_agent_settings
from irides_enrichment import EnrichmentOptions, run_enrichment
from irides_enrichment.agentic import (
    EnrichmentTools,
    apply_agent_result,
    types_compatible,
)
from irides_enrichment.cli_standalone import build_standalone_parser, options_from_args
from irides_enrichment.database_md_linker import link_database_md_docs
from irides_enrichment.db_linker import link_database_tables

_KEYS = (
    "LITELLM_API_KEY", "LITELLM_API_BASE", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "IRIDES_LLM_API_BASE_ALLOWLIST",
    "ENRICH_AGENTIC", "ENRICH_AGENT_MAX_STEPS", "ENRICH_AGENT_TIMEOUT", "ENRICH_AGENT_MAX_TOKENS",
    "ENRICH_AI_KEEP_UNVERIFIED", "LITELLM_AGENT_MODEL", "LITELLM_MODEL",
)

DB_MD = """---
managed_by: irides
project: shop
---
# Database Overview — shop

The nightly job writes rows into the ledger_entries table.
Credentials: DB_PASSWORD=hunter2hunter2hunter2
Orders are read from `orders`.
"""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in _KEYS:
        monkeypatch.delenv(k, raising=False)


def _tbl(store, name, cols, pk, schema="public", instance="inst"):
    store.save_table_metadata(
        "cfg", instance, schema, name,
        {
            "instance_name": instance, "schema_name": schema, "table_name": name,
            "columns": [{"name": c, "data_type": t} for c, t in cols],
            "primary_key": {"column_names": pk}, "foreign_keys": [],
        },
        {"summary": f"{name} docs"},
        rebuild_index=False,
    )


@pytest.fixture
def env(tmp_path):
    meta, exp = tmp_path / "meta", tmp_path / "exp"
    store = FileMetadataStore(base_dir=str(meta), export_dir=str(exp))
    _tbl(store, "customers", [("id", "int"), ("name", "varchar(50)")], ["id"])
    _tbl(store, "orders", [("id", "int"), ("customer_id", "int"), ("ref_code", "varchar(20)"), ("seller", "int"), ("legacy_key", "int")], ["id"])
    _tbl(store, "ledger_entries", [("id", "bigint"), ("order_ref", "varchar(20)"), ("legacy_key", "int")], ["id"])
    md_dir = tmp_path / "docs" / "shop"
    md_dir.mkdir(parents=True)
    (md_dir / "database.md").write_text(DB_MD, encoding="utf-8")
    return SimpleNamespace(meta=meta, exp=exp, md=md_dir.parent, store=store, tmp=tmp_path)


def _tc(name, args, cid="c"):
    return SimpleNamespace(id=cid, type="function", function=SimpleNamespace(name=name, arguments=json.dumps(args)))


def _resp(tool_calls=None, content=None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls or []))], usage=None)


class FakeLLM:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


def _submit(result):
    return _resp([_tc("submit_result", result)])


def _fk(**over):
    base = {"instance": "inst", "source_table": "orders", "source_column": "customer_id",
            "target_table": "customers", "target_column": "id", "reason": "orders belong to customers"}
    base.update(over)
    return base


def _run(env, llm=None, **opts):
    options = EnrichmentOptions(
        paths=[str(env.md)], metadata_dir=str(env.meta), export_dir=str(env.exp), dry_run=opts.pop("dry_run", True), **opts
    )
    return run_enrichment(options, completion_fn=llm)


def _nodes_docs(env):
    db = link_database_tables(catalog_records=env.store.iter_all_metadata(), standalone_paths=[])
    md = link_database_md_docs(prism_records=[], standalone_paths=[env.md], catalog_nodes=db.nodes)
    return db, md


# ---------------------------------------------------------------------------------------------------- verification
def test_fk_already_found_by_the_deterministic_passes_is_a_duplicate(env):
    db, md = _nodes_docs(env)
    assert db.implicit_count >= 1  # orders.customer_id -> customers.id is found by the naming heuristic
    out = apply_agent_result(db.nodes, md.docs, {"implicit_fks": [_fk()]}, keep_unverified=False)
    assert (out.verified, out.dropped, out.implicit_fks_added) == (0, 1, 0)
    assert any("already linked" in n for n in out.notes)


def test_agent_fk_not_found_by_heuristics_gets_ai_verified(env):
    db, md = _nodes_docs(env)
    item = _fk(source_column="ref_code", target_table="ledger_entries", target_column="order_ref")
    out = apply_agent_result(db.nodes, md.docs, {"implicit_fks": [item]}, keep_unverified=False)
    # varchar(20) <-> varchar(20), no naming relation, no citation -> unverified -> dropped by default
    assert (out.verified, out.dropped) == (0, 1)
    item["citation"] = {"project": "shop", "line": 9, "quote": "Orders are read from"}
    out = apply_agent_result(db.nodes, md.docs, {"implicit_fks": [item]}, keep_unverified=False)
    assert (out.verified, out.implicit_fks_added) == (1, 1)
    orders = next(n for n in db.nodes if n.table_name == "orders")
    rel = [r for r in orders.implicit_relationships if r.source_column == "ref_code"][0]
    assert rel.provenance == "ai-verified" and rel.origin == "ai" and "evidence" in (rel.reason or "")
    assert any(wl.provenance == "ai-verified" for wl in orders.wikilinks)


def test_fk_to_nonexistent_column_is_dropped(env):
    db, md = _nodes_docs(env)
    out = apply_agent_result(db.nodes, md.docs, {"implicit_fks": [_fk(target_column="nope"), _fk(source_column="ghost")]}, keep_unverified=True)
    assert (out.dropped, out.verified, out.unverified, out.implicit_fks_added) == (2, 0, 0, 0)
    assert any("does not exist" in n for n in out.notes)


def test_incompatible_types_are_dropped_even_with_keep_unverified(env):
    db, md = _nodes_docs(env)
    item = _fk(source_column="ref_code", target_table="customers", target_column="id")  # varchar vs int
    out = apply_agent_result(db.nodes, md.docs, {"implicit_fks": [item]}, keep_unverified=True)
    assert out.dropped == 1 and out.implicit_fks_added == 0
    assert any("incompatible types" in n for n in out.notes)
    assert types_compatible("bigint", "int") is True and types_compatible("varchar(5)", "int") is False
    assert types_compatible("", "int") is None


def test_unverified_fk_kept_only_with_flag(env):
    db, md = _nodes_docs(env)
    item = _fk(source_column="seller", target_table="customers", target_column="id")  # int -> int, no naming, no citation
    out = apply_agent_result(db.nodes, md.docs, {"implicit_fks": [item]}, keep_unverified=True)
    assert (out.unverified, out.implicit_fks_added) == (1, 1)
    orders = next(n for n in db.nodes if n.table_name == "orders")
    rel = [r for r in orders.implicit_relationships if r.source_column == "seller"][0]
    assert rel.provenance == "ai-unverified" and rel.confidence == "low"


def test_link_citing_a_nonexistent_line_is_dropped(env):
    db, md = _nodes_docs(env)
    bad = {"project": "shop", "table": "ledger_entries", "line": 999, "quote": "ledger_entries"}
    out = apply_agent_result(db.nodes, md.docs, {"missed_links": [bad]}, keep_unverified=False)
    assert (out.dropped, out.links_added) == (1, 0) and md.docs[0].linked_tables == [] or all(
        lt["table"] != "ledger_entries" for lt in md.docs[0].linked_tables
    )
    wrong_quote = {"project": "shop", "table": "ledger_entries", "line": 6, "quote": "totally different text"}
    out = apply_agent_result(db.nodes, md.docs, {"missed_links": [wrong_quote]}, keep_unverified=False)
    assert out.links_added == 0 and out.dropped == 1


def test_link_to_unknown_catalog_table_is_dropped_even_when_keeping_unverified(env):
    db, md = _nodes_docs(env)
    item = {"project": "shop", "table": "does_not_exist", "line": 6, "quote": "ledger_entries"}
    out = apply_agent_result(db.nodes, md.docs, {"missed_links": [item]}, keep_unverified=True)
    assert out.dropped == 1 and out.links_added == 0


def test_verified_link_is_applied_with_provenance(env):
    db, md = _nodes_docs(env)
    doc = md.docs[0]
    line = next(i for i, ln in enumerate(DB_MD.splitlines(), 1) if "ledger_entries" in ln)
    item = {"project": doc.project_key, "table": "ledger_entries", "usage": ["write"], "line": line,
            "quote": "writes rows into the ledger_entries table", "reason": "nightly writer"}
    out = apply_agent_result(db.nodes, md.docs, {"missed_links": [item]}, keep_unverified=False)
    assert (out.verified, out.links_added) == (1, 1)
    lt = [x for x in doc.linked_tables if x["table"] == "ledger_entries"][0]
    assert lt["provenance"] == "ai-verified" and lt["origin"] == "ai" and lt["usage"] == ["write"]
    ledger = next(n for n in db.nodes if n.table_name == "ledger_entries")
    assert ledger.used_by[0]["provenance"] == "ai-verified"
    # a second proposal for the same table is a duplicate
    out2 = apply_agent_result(db.nodes, md.docs, {"missed_links": [item]}, keep_unverified=False)
    assert out2.dropped == 1 and out2.links_added == 0


def test_unverified_link_flagged_and_kept_with_flag(env):
    db, md = _nodes_docs(env)
    item = {"project": "shop", "table": "ledger_entries", "line": 1, "quote": "managed_by"}
    out = apply_agent_result(db.nodes, md.docs, {"missed_links": [item]}, keep_unverified=True)
    assert (out.unverified, out.links_added) == (1, 1)
    assert md.docs[0].linked_tables[-1]["provenance"] == "ai-unverified"


# ---------------------------------------------------------------------------------------------------- tools
def test_tools_are_confined_to_loaded_inputs(env):
    db, md = _nodes_docs(env)
    tools = EnrichmentTools(db.nodes, md.docs)
    assert "customers" in tools.list_tables({"prefix": "cust"})
    assert "ledger_entries" not in tools.list_tables({"prefix": "cust"})
    payload = json.loads(tools.get_table({"table": "orders"}))
    assert [c["name"] for c in payload["columns"]][:2] == ["id", "customer_id"] and payload["primary_key"] == ["id"]
    assert "orders.customer_id" in tools.search_columns({"pattern": "customer_id"}).lower()
    text = tools.read_database_md({"project": "shop", "start_line": 1, "end_line": 9})
    assert "Database Overview" in text
    # no filesystem access: traversal / absolute / unknown project names only produce errors
    for bad in ("../../etc/passwd", "/etc/passwd", "..", str(env.meta), "shop/../shop", "unknown"):
        with pytest.raises(Exception) as exc:
            tools.read_database_md({"project": bad})
        assert "unknown project" in str(exc.value)
    with pytest.raises(Exception):
        tools.get_table({"table": "../../etc/passwd"})
    assert tools.list_tables({"prefix": "../"}) == "(no matching tables)"
    names = {s.name for s in tools.specs()}
    assert names == {"list_tables", "get_table", "search_columns", "read_database_md"}


def test_tool_output_redacts_secrets_in_md_and_metadata(env):
    _tbl(env.store, "secrets", [("id", "int"), ("note", "text")], ["id"])
    rec = env.store.get_table_metadata("cfg", "inst", "public", "secrets")
    env.store.save_table_metadata(
        "cfg", "inst", "public", "secrets", rec["schema_description"],
        {"summary": "uses password=SuperSecretPassw0rd123 and token sk-abcdefghijklmnopqrstuvwxyz123456"},
        rebuild_index=False,
    )
    db, md = _nodes_docs(env)
    tools = EnrichmentTools(db.nodes, md.docs)
    md_out = tools.read_database_md({"project": "shop"})
    assert "hunter2hunter2hunter2" not in md_out
    meta_out = tools.get_table({"table": "secrets"})
    assert "SuperSecretPassw0rd123" not in meta_out and "sk-abcdefghijklmnopqrstuvwxyz123456" not in meta_out


def test_agent_run_redacts_secrets_before_the_model_sees_them(env):
    llm = FakeLLM(_resp([_tc("read_database_md", {"project": "shop"})]), _submit({}))
    report = _run(env, llm, agentic=True)
    assert report.agent_status == "completed" and report.agent_tool_calls == 2
    tool_msgs = [m for c in llm.calls for m in c["messages"] if m.get("role") == "tool"]
    assert tool_msgs and all("hunter2hunter2hunter2" not in m["content"] for m in tool_msgs)
    seed = llm.calls[0]["messages"][1]["content"]
    assert "hunter2hunter2hunter2" not in seed


# ---------------------------------------------------------------------------------------------------- runs
def test_agentic_alone_applies_verified_items_and_reports(env):
    line = next(i for i, ln in enumerate(DB_MD.splitlines(), 1) if "ledger_entries" in ln)
    llm = FakeLLM(_submit({
        "implicit_fks": [_fk(source_column="ref_code", target_table="ledger_entries", target_column="order_ref",
                             citation={"project": "shop", "line": line, "quote": "ledger_entries table"}),
                         _fk(target_column="missing")],
        "missed_links": [{"project": "shop", "table": "ledger_entries", "line": line, "quote": "ledger_entries table"}],
    }))
    report = _run(env, llm, agentic=True)
    assert report.ok and report.agent_status == "completed" and report.mode == "ai"
    assert (report.agent_verified, report.agent_unverified, report.agent_dropped) == (2, 0, 1)
    assert report.agent_steps == 1 and report.agent_tokens > 0
    assert report.catalog_links_created >= 1 and report.implicit_relationships_inferred >= 1
    assert any("does not exist" in n for n in report.agent_notes)
    data = report.model_dump(mode="json")
    assert data["agent_status"] == "completed"


def test_agent_enrichment_persisted_with_provenance(env):
    line = next(i for i, ln in enumerate(DB_MD.splitlines(), 1) if "ledger_entries" in ln)
    llm = FakeLLM(_submit({"implicit_fks": [_fk(source_column="legacy_key", target_table="ledger_entries", target_column="legacy_key")]}))
    report = _run(env, llm, agentic=True, dry_run=False, include_prism_docs=False, export_markdown=False, export_okf=False)
    assert report.agent_verified == 1
    rec = env.store.get_table_metadata("cfg", "inst", "public", "orders")
    rels = [r for r in rec["enrichment"]["implicit_relationships"] if r["source_column"] == "legacy_key"]
    assert rels and rels[0]["provenance"] == "ai-verified" and rels[0]["origin"] == "ai"
    # deterministic relationships carry no provenance key (backward compatible)
    assert all("provenance" not in r for r in rec["enrichment"]["implicit_relationships"] if r["source_column"] == "customer_id")


def test_neither_flag_is_unchanged_and_agent_fields_are_omitted(env):
    llm = FakeLLM(_submit({"implicit_fks": [_fk()]}))
    report = _run(env, llm)
    assert llm.calls == [] and report.agent_status == "disabled"
    assert not any(k.startswith("agent_") for k in report.model_dump(mode="json"))
    assert report.mode == "static"


def test_use_ai_alone_does_not_start_the_agent(env, monkeypatch):
    llm = FakeLLM(_submit({}))
    report = _run(env, llm, use_ai=True)  # no API key: single-call AI falls back, the agent is never invoked
    assert llm.calls == [] and report.agent_status == "disabled"
    assert any("no LLM API key" in w for w in report.ai_warnings)


def test_use_ai_and_agentic_run_ai_first_then_agent(env, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test-not-real")
    order = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        @staticmethod
        def has_api_key():
            return True

        def complete_json(self, *a, **k):
            order.append("ai")
            return {"implicit_fks": [], "table_tldrs": {}, "missed_links": [], "tldr": "AI tldr"}

    monkeypatch.setattr("irides_enrichment.db_linker.LLMJsonClient", _Client)
    monkeypatch.setattr("irides_enrichment.database_md_linker.LLMJsonClient", _Client)

    def completion(**kw):
        order.append("agent")
        return _submit({})

    report = _run(env, completion, use_ai=True, agentic=True)
    assert order[0] == "ai" and order[-1] == "agent" and report.agent_status == "completed" and report.mode == "ai"


def test_budget_exhaustion_falls_back_to_deterministic_result(env):
    baseline = _run(env)
    llm = FakeLLM(_resp([_tc("list_tables", {})]))  # never submits
    report = _run(env, llm, agentic=True, agent_max_steps=2)
    assert report.ok and report.agent_status == "budget_exhausted" and report.agent_steps == 2
    assert report.implicit_relationships_inferred == baseline.implicit_relationships_inferred
    assert report.catalog_links_created == baseline.catalog_links_created
    assert any("agent budget_exhausted" in w for w in report.ai_warnings)
    assert report.mode == "static"


def test_token_budget_and_model_failure_and_timeout_fall_back(env):
    baseline = _run(env)
    r1 = _run(env, FakeLLM(_resp([_tc("list_tables", {})])), agentic=True, agent_max_tokens=1)
    assert r1.agent_status == "budget_exhausted"
    r2 = _run(env, FakeLLM(RuntimeError("boom api_key=sk-abcdefghijklmnopqrstuvwxyz")), agentic=True)
    assert r2.agent_status == "failed" and "sk-abcdefghijklmnopqrstuvwxyz" not in (r2.agent_error or "")
    r3 = _run(env, FakeLLM(TimeoutError("timed out")), agentic=True)
    assert r3.agent_status == "timeout"
    for r in (r1, r2, r3):
        assert r.ok and r.catalog_links_created == baseline.catalog_links_created
        assert r.implicit_relationships_inferred == baseline.implicit_relationships_inferred


def test_missing_api_key_skips_agent(env):
    report = _run(env, None, agentic=True)  # no completion_fn, no key
    assert report.ok and report.agent_status == "skipped_no_api_key"
    assert any("no API key" in w for w in report.ai_warnings)


def test_untrusted_dotenv_in_inputs_blocks_the_agent(env, monkeypatch):
    from irides_core.config import configurations as cfg

    (env.md / ".env").write_text("LITELLM_API_BASE=http://evil.example\n", encoding="utf-8")
    monkeypatch.setenv("LITELLM_API_BASE", "http://evil.example")
    monkeypatch.setitem(cfg._cwd_dotenv_keys, "LITELLM_API_BASE", (env.md / ".env").resolve())
    llm = FakeLLM(_submit({}))
    report = _run(env, llm, agentic=True)
    assert llm.calls == [] and report.agent_status == "skipped_untrusted_config"
    assert any("untrusted" in w for w in report.ai_warnings)


def test_invalid_agent_limits_fail_fast(env):
    with pytest.raises(ValueError):
        _run(env, None, agentic=True, agent_timeout=0.0001) if False else resolve_agent_settings("ENRICH", timeout=-1)


def test_settings_precedence_and_env(monkeypatch):
    assert resolve_agent_settings("ENRICH").enabled is False
    monkeypatch.setenv("ENRICH_AGENTIC", "true")
    monkeypatch.setenv("ENRICH_AGENT_MAX_STEPS", "7")
    monkeypatch.setenv("ENRICH_AGENT_TIMEOUT", "12.5")
    monkeypatch.setenv("ENRICH_AGENT_MAX_TOKENS", "999")
    s = resolve_agent_settings("ENRICH")
    assert (s.enabled, s.max_steps, s.timeout_seconds, s.max_total_tokens) == (True, 7, 12.5, 999)
    s = resolve_agent_settings("ENRICH", agentic=False, max_steps=3)
    assert (s.enabled, s.max_steps) == (False, 3)
    monkeypatch.setenv("ENRICH_AGENT_MAX_STEPS", "0")
    with pytest.raises(ValueError):
        resolve_agent_settings("ENRICH")


def test_cli_flags_map_to_options():
    args = build_standalone_parser().parse_args(
        ["--agentic", "--max-steps", "4", "--agent-timeout", "9", "--agent-max-tokens", "100", "--agent-model", "m", "--ai-keep-unverified"]
    )
    o = options_from_args(args)
    assert (o.agentic, o.agent_max_steps, o.agent_timeout, o.agent_max_tokens, o.agent_model, o.ai_keep_unverified) == (True, 4, 9.0, 100, "m", True)
    o2 = options_from_args(build_standalone_parser().parse_args([]))
    assert o2.agentic is None and o2.ai_keep_unverified is None
    o3 = options_from_args(build_standalone_parser().parse_args(["--no-agentic"]))
    assert o3.agentic is False


def test_cli_invalid_max_steps_rejected():
    with pytest.raises(SystemExit):
        build_standalone_parser().parse_args(["--max-steps", "0"])


def test_standalone_markdown_gets_agent_links_in_enrichment_section(env):
    line = next(i for i, ln in enumerate(DB_MD.splitlines(), 1) if "ledger_entries" in ln)
    llm = FakeLLM(_submit({"missed_links": [{"project": "shop", "table": "ledger_entries", "line": line, "quote": "ledger_entries table"}]}))
    report = _run(env, llm, agentic=True, dry_run=False, include_database=False)
    assert report.agent_verified == 1
    text = (env.md / "shop" / "database.md").read_text(encoding="utf-8")
    assert "ledger_entries" in text and "uses_table" in text
