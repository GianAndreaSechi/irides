"""Remote callers cannot set unbounded agent budgets or pick arbitrary models."""

import importlib.util
import pathlib
import sys
from unittest.mock import MagicMock, patch

import pytest

from irides_core.jobs.limits import apply_remote_limits
from irides_core.jobs.models.enrichment_job import EnrichmentJobScope
from irides_core.jobs.models.prism_job import PrismJobScope

ROOT = pathlib.Path(__file__).resolve().parents[2]
OVER = [("agent_max_steps", 51), ("agent_timeout", 901), ("agent_max_tokens", 1_000_001)]
PRISM_ONLY = [("ai_max_chars", 200_001), ("ai_max_files", 101), ("ai_file_chars", 20_001), ("ai_max_calls", 33), ("ai_max_tokens", 32_001)]


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("field,value", OVER)
def test_enrichment_models_reject_over_cap(field, value):
    api = _load("services/api/irides_api/models/requests/enrichment_request.py", "e_api")
    mcp = _load("services/mcp/irides_mcp/models/requests/enrichment_request.py", "e_mcp")
    for model in (EnrichmentJobScope, api.EnrichmentRequest, mcp.EnrichmentRequest):
        with pytest.raises(ValueError):
            model(**{field: value})
        model(**{field: value - 1})


@pytest.mark.parametrize("field,value", OVER + PRISM_ONLY)
def test_prism_models_reject_over_cap(field, value):
    api = _load("services/api/irides_api/models/requests/prism_scan_request.py", "p_api")
    mcp = _load("services/mcp/irides_mcp/models/requests/prism_scan_request.py", "p_mcp")
    for model in (PrismJobScope, api.PrismScanRequest, mcp.PrismScanRequest):
        with pytest.raises(ValueError):
            model(paths=["/r"], **{field: value})


def test_defaults_fit_the_caps():
    PrismJobScope(paths=["/r"], ai_max_chars=16000, ai_max_files=12, ai_file_chars=2500, ai_max_calls=8, ai_max_tokens=4096,
                  agent_max_steps=15, agent_timeout=300, agent_max_tokens=200_000)


def test_clamp_to_ceilings_and_default_caps():
    vals = {"agent_max_steps": 50, "agent_timeout": 900.0, "agent_max_tokens": 1_000_000}
    assert apply_remote_limits(vals, {})[0] == vals and apply_remote_limits(vals, {})[1] == []
    env = {"IRIDES_AGENT_MAX_STEPS_CEILING": "10", "IRIDES_AGENT_TIMEOUT_CEILING": "60", "IRIDES_AGENT_MAX_TOKENS_CEILING": "5000"}
    out, warns = apply_remote_limits(vals, env)
    assert (out["agent_max_steps"], out["agent_timeout"], out["agent_max_tokens"]) == (10, 60.0, 5000) and len(warns) == 3
    out, _ = apply_remote_limits({"agent_max_steps": 5, "agent_timeout": None}, env)
    assert out["agent_max_steps"] == 5 and out["agent_timeout"] == 60.0  # unset + default above ceiling -> ceiling
    assert apply_remote_limits({"agent_max_steps": 99}, {"IRIDES_AGENT_MAX_STEPS_CEILING": "bad"})[0]["agent_max_steps"] == 50


def test_model_allowlist():
    vals = {"agent_model": "gpt-x", "ai_model": "ok-model"}
    out, warns = apply_remote_limits(vals, {})
    assert out == {"agent_model": None, "ai_model": None} and len(warns) == 2
    out, warns = apply_remote_limits(vals, {"IRIDES_AGENT_MODEL_ALLOWLIST": "ok-model, other"})
    assert out == {"agent_model": None, "ai_model": "ok-model"} and len(warns) == 1 and "gpt-x" in warns[0]


def test_prism_worker_clamps_and_reports(monkeypatch):
    from irides_prism.models import PrismReport
    from worker_prism.irides_prism_worker.services.prism_executor_service import PrismExecutorService

    monkeypatch.setenv("IRIDES_AGENT_MAX_STEPS_CEILING", "7")
    monkeypatch.delenv("IRIDES_AGENT_MODEL_ALLOWLIST", raising=False)
    store = MagicMock()
    with patch("worker_prism.irides_prism_worker.services.prism_executor_service.run_prism", return_value=PrismReport()) as run:
        PrismExecutorService(store).execute("j", PrismJobScope(paths=["/r"], agentic=True, agent_max_steps=40, agent_model="evil", ai_model="evil2"))
    o = run.call_args.args[0]
    assert o.agent_max_steps == 7 and o.agent_model is None and o.ai_model is None
    assert len(store.append_result.call_args.args[1]["job_warnings"]) == 3


def test_enrichment_worker_clamps_and_honours_allowlist(monkeypatch):
    from irides_enrichment.models import EnrichmentReport
    from worker_enrichment.irides_enrichment_worker.services.enrichment_executor_service import EnrichmentExecutorService

    monkeypatch.setenv("IRIDES_AGENT_TIMEOUT_CEILING", "30")
    monkeypatch.setenv("IRIDES_AGENT_MODEL_ALLOWLIST", "good")
    store = MagicMock()
    path = "worker_enrichment.irides_enrichment_worker.services.enrichment_executor_service._execute_enrichment_plugin"
    with patch(path, return_value=EnrichmentReport()) as run:
        EnrichmentExecutorService(store).execute("j", EnrichmentJobScope(agentic=True, agent_timeout=500, agent_model="good", ai_model="bad"))
    o = run.call_args.args[0]
    assert o.agent_timeout == 30 and o.agent_model == "good" and o.ai_model is None
    warns = store.append_result.call_args.args[1]["job_warnings"]
    assert len(warns) == 2


def test_new_env_keys_supported():
    from irides_core.config import SUPPORTED_ENV_KEYS

    for k in ("IRIDES_AGENT_MAX_STEPS_CEILING", "IRIDES_AGENT_TIMEOUT_CEILING", "IRIDES_AGENT_MAX_TOKENS_CEILING", "IRIDES_AGENT_MODEL_ALLOWLIST"):
        assert k in SUPPORTED_ENV_KEYS
