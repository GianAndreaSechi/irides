"""Agentic-enrichment options are one definition (EnrichmentAgentOptionsMixin) shared by options, job scope, API and MCP."""

import importlib.util
import pathlib
import sys
from unittest.mock import MagicMock, patch

import pytest

from irides_core import EnrichmentAgentOptionsMixin
from irides_core.config import SUPPORTED_ENV_KEYS
from irides_core.jobs.models.enrichment_job import EnrichmentJobScope

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_env_keys_registered():
    for key in (
        "ENRICH_AGENTIC",
        "ENRICH_AGENT_MAX_STEPS",
        "ENRICH_AGENT_TIMEOUT",
        "ENRICH_AGENT_MAX_TOKENS",
        "ENRICH_AI_KEEP_UNVERIFIED",
        "IRIDES_ENRICH_BATCH_CHARS",
        "IRIDES_ENRICH_BATCH_TABLES",
        "IRIDES_ENRICH_MAX_BATCHES",
    ):
        assert key in SUPPORTED_ENV_KEYS


def test_scope_defaults_and_validation():
    scope = EnrichmentJobScope()
    assert scope.agentic is None and scope.agent_max_steps is None and scope.ai_keep_unverified is None
    with pytest.raises(ValueError):
        EnrichmentJobScope(agent_max_steps=0)
    with pytest.raises(ValueError):
        EnrichmentJobScope(agent_timeout=-1)
    # payloads stored before the fields existed still load
    assert EnrichmentJobScope.model_validate({"paths": ["/x"], "use_ai": True}).agentic is None


def test_options_scope_and_api_share_the_mixin():
    from irides_enrichment import EnrichmentOptions

    api = _load("services/api/irides_api/models/requests/enrichment_request.py", "req_api_enrich")
    for model in (EnrichmentOptions, EnrichmentJobScope, api.EnrichmentRequest):
        assert issubclass(model, EnrichmentAgentOptionsMixin)
    dumped = api.EnrichmentRequest(agentic=True, agent_max_steps=3, agent_timeout=9.5, agent_max_tokens=10, agent_model="m", ai_keep_unverified=True).model_dump()
    assert EnrichmentJobScope(**dumped).agent_timeout == 9.5


def test_mcp_request_schema_parity_with_the_mixin():
    """MCP does not depend on core: its request model duplicates the agent fields; keep names, types, defaults and bounds equal."""
    mod = _load("services/mcp/irides_mcp/models/requests/enrichment_request.py", "req_mcp_enrich_parity")
    mcp_fields = mod.EnrichmentRequest.model_fields

    def constraints(field):
        return sorted((type(m).__name__, getattr(m, k)) for m in field.metadata for k in ("gt", "ge", "le", "lt") if hasattr(m, k) and getattr(m, k) is not None)

    for name, field in EnrichmentAgentOptionsMixin.model_fields.items():
        assert name in mcp_fields, f"MCP request model is missing {name}"
        assert mcp_fields[name].annotation == field.annotation, name
        assert mcp_fields[name].default == field.default, name
        assert constraints(mcp_fields[name]) == constraints(field), name
    req = mod.EnrichmentRequest(agentic=True, agent_max_steps=3)
    assert EnrichmentJobScope(**req.model_dump()).agent_max_steps == 3


def test_worker_forwards_agent_options(monkeypatch):
    monkeypatch.setenv("IRIDES_AGENT_MODEL_ALLOWLIST", "m")  # remote models are honoured only when allow-listed
    from irides_enrichment.models import EnrichmentReport
    from worker_enrichment.irides_enrichment_worker.services.enrichment_executor_service import EnrichmentExecutorService

    svc = EnrichmentExecutorService(MagicMock())
    scope = EnrichmentJobScope(agentic=True, agent_max_steps=3, agent_timeout=9.5, agent_max_tokens=100, agent_model="m", ai_keep_unverified=True)
    with patch("worker_enrichment.irides_enrichment_worker.services.enrichment_executor_service._execute_enrichment_plugin", return_value=EnrichmentReport()) as run:
        svc.execute("j", scope)
    o = run.call_args.args[0]
    assert (o.agentic, o.agent_max_steps, o.agent_timeout, o.agent_max_tokens, o.agent_model, o.ai_keep_unverified) == (True, 3, 9.5, 100, "m", True)
