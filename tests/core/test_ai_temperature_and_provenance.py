import json
from unittest.mock import MagicMock, patch

import yaml

from irides_core import (
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DoubtEntry,
    LLMJsonClient,
    TechnologyEntry,
    TechnologyOverviewDoc,
)
from irides_core.contracts.exporting.prism import render_prism_database_markdown, render_prism_technology_markdown


def _resp(content):
    msg = MagicMock()
    msg.content = json.dumps(content)
    choice = MagicMock()
    choice.message = msg
    resp = MagicMock()
    resp.choices = [choice]
    return resp


def _call(client, **kwargs):
    litellm = MagicMock(completion=MagicMock(return_value=_resp({"ok": 1})))
    with patch.dict("sys.modules", {"litellm": litellm}):
        assert client.complete_json("s", "u", context_label="t", **kwargs) == {"ok": 1}
    return litellm.completion.call_args.kwargs


def test_temperature_not_sent_by_default():
    assert "temperature" not in _call(LLMJsonClient(model_name="m", json_mode="off"))


def test_temperature_sent_when_set_on_client_or_call():
    assert _call(LLMJsonClient(model_name="m", json_mode="off", temperature=0))["temperature"] == 0
    kwargs = _call(LLMJsonClient(model_name="m", json_mode="off", temperature=0.7), temperature=0)
    assert kwargs["temperature"] == 0
    assert _call(LLMJsonClient(model_name="m", json_mode="off"), temperature=0.2)["temperature"] == 0.2


def test_provenance_defaults_and_old_json_loads():
    old = {"db_type": "postgres", "evidence": [{"path": "a.py"}]}
    assert DatabaseInstanceEntry.model_validate(old).provenance == "rule"
    assert DatabaseTableEntry.model_validate({"table": "t"}).provenance == "rule"
    assert TechnologyEntry.model_validate({"canonical_id": "x", "name": "X", "category": "C"}).provenance == "rule"
    doc = DatabaseOverviewDoc.model_validate({"project": "p", "instances": [old], "tables": [{"table": "t"}]})
    assert doc.model_dump(mode="json")["tables"][0]["provenance"] == "rule"  # present in JSON


def test_provenance_pruned_from_frontmatter_only_when_rule():
    doc = DatabaseOverviewDoc(
        project="p",
        mode="ai",
        summary="s",
        instances=[DatabaseInstanceEntry(db_type="postgres", provenance="ai-verified")],
        tables=[
            DatabaseTableEntry(table="rule_t"),
            DatabaseTableEntry(table="ai_t", provenance="ai-unverified", confidence="low"),
        ],
        doubts=[DoubtEntry(kind="ai_unverified", subject="ai_t", reason="r")],
    )
    md = render_prism_database_markdown(doc, include_frontmatter=True)
    fm = yaml.safe_load(md.split("---")[1])
    assert fm["instances"][0]["provenance"] == "ai-verified"
    assert "provenance" not in fm["tables"][0]
    assert fm["tables"][1]["provenance"] == "ai-unverified"
    assert "_(AI, unverified)_" in md and "_(AI, verified)_" in md
    assert "> _AI-generated summary._" in md

    tech = TechnologyOverviewDoc(
        project="p",
        technologies=[
            TechnologyEntry(canonical_id="a", name="A", category="C"),
            TechnologyEntry(canonical_id="b", name="B", category="C", provenance="ai-verified"),
        ],
    )
    tfm = yaml.safe_load(render_prism_technology_markdown(tech, include_frontmatter=True).split("---")[1])
    assert "provenance" not in tfm["technologies"][0]
    assert tfm["technologies"][1]["provenance"] == "ai-verified"
