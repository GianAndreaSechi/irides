from unittest.mock import MagicMock, patch

import pytest

from irides_core.config import SUPPORTED_ENV_KEYS
from irides_core.jobs.models.prism_job import PrismJobScope
from worker_prism.irides_prism_worker.services.prism_executor_service import PrismExecutorService


def test_supported_env_keys_include_prism_ai_and_llm_hardening_keys():
    for key in (
        "PRISM_AI_MAX_CHARS", "PRISM_AI_MAX_FILES", "PRISM_AI_FILE_CHARS", "PRISM_AI_STRATEGY", "PRISM_AI_MAX_CALLS",
        "PRISM_AI_KEEP_UNVERIFIED", "PRISM_AI_TEMPERATURE", "PRISM_AI_MAX_TOKENS", "LITELLM_MAX_TOKENS",
        "LITELLM_AGENT_MODEL", "IRIDES_LLM_API_BASE_ALLOWLIST",
    ):
        assert key in SUPPORTED_ENV_KEYS


def test_reexports():
    import core.db_connector as shim
    import irides_core
    import irides_prism
    from irides_core.contracts import Provenance

    assert irides_core.Provenance is Provenance and shim.Provenance is Provenance
    for name in ("AiRemoval", "AiSettings", "AiOutcome", "refine_with_ai_detailed"):
        assert hasattr(irides_prism, name) and name in irides_prism.__all__


def test_job_scope_has_optional_ai_fields_and_old_payloads_load():
    scope = PrismJobScope(paths=["/r"])
    assert scope.ai_strategy is None and scope.ai_max_tokens is None and scope.ai_keep_unverified is None
    full = PrismJobScope(paths=["/r"], ai_max_chars=10, ai_max_files=2, ai_file_chars=5, ai_strategy="map-reduce",
                         ai_max_calls=3, ai_keep_unverified=True, ai_temperature=0.1, ai_max_tokens=64)
    assert full.ai_strategy == "map-reduce" and full.ai_max_tokens == 64
    with pytest.raises(ValueError):
        PrismJobScope(paths=["/r"], ai_strategy="nope")
    with pytest.raises(ValueError):
        PrismJobScope(paths=["/r"], ai_max_files=0)


def test_api_and_mcp_request_models_accept_ai_fields():
    import importlib.util
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[2]
    for rel in ("services/api/irides_api/models/requests/prism_scan_request.py",
                "services/mcp/irides_mcp/models/requests/prism_scan_request.py"):
        spec = importlib.util.spec_from_file_location("req_" + rel.split("/")[1], root / rel)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        req = mod.PrismScanRequest(paths=["/r"], ai_strategy="single", ai_max_tokens=10, ai_keep_unverified=False)
        assert req.ai_max_tokens == 10 and req.ai_keep_unverified is False
        assert req.max_depth == 5
        assert PrismJobScope(**mod.PrismScanRequest(paths=["/r"], max_depth=7).model_dump()).max_depth == 7
        with pytest.raises(ValueError):
            mod.PrismScanRequest(paths=["/r"], max_depth=9)
        dumped = req.model_dump()
        assert PrismJobScope(**dumped).ai_max_tokens == 10 if "api" in rel else True


def test_executor_forwards_ai_options():
    from irides_prism.models import PrismReport

    svc = PrismExecutorService(MagicMock(), default_output_dir=None)
    scope = PrismJobScope(paths=["/r"], use_ai=True, ai_max_chars=1, ai_max_files=2, ai_file_chars=3, ai_strategy="map-reduce",
                          ai_max_calls=4, ai_keep_unverified=True, ai_temperature=0.5, ai_max_tokens=6)
    with patch("worker_prism.irides_prism_worker.services.prism_executor_service.run_prism", return_value=PrismReport()) as run:
        svc.execute("j", scope)
    o = run.call_args.args[0]
    assert (o.ai_max_chars, o.ai_max_files, o.ai_file_chars, o.ai_strategy, o.ai_max_calls, o.ai_keep_unverified,
            o.ai_temperature, o.ai_max_tokens) == (1, 2, 3, "map-reduce", 4, True, 0.5, 6)


def test_agent_fields_are_plumbed_through_job_scope_mcp_and_worker(monkeypatch):
    monkeypatch.setenv("IRIDES_AGENT_MODEL_ALLOWLIST", "m")  # remote models are honoured only when allow-listed
    import importlib.util
    import pathlib
    import sys

    from irides_core.config import SUPPORTED_ENV_KEYS as keys
    from irides_prism.models import PrismReport

    for key in ("PRISM_AGENTIC", "PRISM_AGENT_MAX_STEPS", "PRISM_AGENT_TIMEOUT", "PRISM_AGENT_MAX_TOKENS"):
        assert key in keys
    scope = PrismJobScope(paths=["/r"])
    assert scope.agentic is None and scope.agent_max_steps is None and scope.agent_model is None
    with pytest.raises(ValueError):
        PrismJobScope(paths=["/r"], agent_max_steps=0)

    root = pathlib.Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("req_mcp_agent", root / "services/mcp/irides_mcp/models/requests/prism_scan_request.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    req = mod.PrismScanRequest(paths=["/r"], agentic=True, agent_max_steps=3, agent_timeout=9.5, agent_max_tokens=100, agent_model="m")
    assert PrismJobScope(**req.model_dump()).agent_timeout == 9.5

    svc = PrismExecutorService(MagicMock(), default_output_dir=None)
    scope = PrismJobScope(paths=["/r"], agentic=True, agent_max_steps=3, agent_timeout=9.5, agent_max_tokens=100, agent_model="m")
    with patch("worker_prism.irides_prism_worker.services.prism_executor_service.run_prism", return_value=PrismReport()) as run:
        svc.execute("j", scope)
    o = run.call_args.args[0]
    assert (o.agentic, o.agent_max_steps, o.agent_timeout, o.agent_max_tokens, o.agent_model) == (True, 3, 9.5, 100, "m")


def test_prism_options_and_scope_share_the_mixin_definition():
    from irides_core import PrismAiOptionsMixin
    from irides_prism import PrismOptions

    assert issubclass(PrismOptions, PrismAiOptionsMixin) and issubclass(PrismJobScope, PrismAiOptionsMixin)
    for name, field in PrismAiOptionsMixin.model_fields.items():
        assert PrismOptions.model_fields[name].annotation == field.annotation and PrismJobScope.model_fields[name].annotation == field.annotation
    assert set(PrismOptions.model_fields) >= set(PrismJobScope.model_fields) - {"paths"} | {"paths"}


def test_mcp_request_schema_parity_with_the_mixin():
    """MCP does not depend on core: its request model duplicates the AI/agent fields; keep names, types, defaults and bounds equal."""
    import importlib.util
    import pathlib
    import sys

    from irides_core import PrismAiOptionsMixin

    root = pathlib.Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("req_mcp_parity", root / "services/mcp/irides_mcp/models/requests/prism_scan_request.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    mcp_fields = mod.PrismScanRequest.model_fields

    def constraints(field):
        return sorted((type(m).__name__, getattr(m, k)) for m in field.metadata for k in ("gt", "ge", "le", "lt") if hasattr(m, k) and getattr(m, k) is not None)

    for name, field in PrismAiOptionsMixin.model_fields.items():
        assert name in mcp_fields, f"MCP request model is missing {name}"
        assert mcp_fields[name].annotation == field.annotation, name
        assert mcp_fields[name].default == field.default, name
        assert constraints(mcp_fields[name]) == constraints(field), name


def test_mcp_and_api_scan_request_discovery_fields_match_job_scope():
    """MCP/API requests must match PrismJobScope on annotation, default and bounds for the shared non-mixin fields."""
    import importlib.util
    import pathlib
    import sys

    from irides_core import (
        PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
        PRISM_DISCOVERY_MAX_MAX_DEPTH,
        PRISM_DISCOVERY_MIN_MAX_DEPTH,
    )

    root = pathlib.Path(__file__).resolve().parents[2]

    def load(alias, rel):
        spec = importlib.util.spec_from_file_location(alias, root / rel)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod.PrismScanRequest

    models = {
        "mcp": load("req_mcp_discovery_parity", "services/mcp/irides_mcp/models/requests/prism_scan_request.py"),
        "api": load("req_api_discovery_parity", "services/api/irides_api/models/requests/prism_scan_request.py"),
    }

    def bounds(field):
        return {k: getattr(m, k) for m in field.metadata for k in ("ge", "le") if getattr(m, k, None) is not None}

    scope_fields = PrismJobScope.model_fields
    canonical = {
        "ge": PRISM_DISCOVERY_MIN_MAX_DEPTH,
        "le": PRISM_DISCOVERY_MAX_MAX_DEPTH,
    }
    assert scope_fields["max_depth"].default == PRISM_DISCOVERY_DEFAULT_MAX_DEPTH
    assert bounds(scope_fields["max_depth"]) == canonical

    for label, model in models.items():
        for name in ("max_depth", "mode", "only", "git_provider"):
            field, ref = model.model_fields[name], scope_fields[name]
            assert field.annotation == ref.annotation, f"{label}.{name} annotation"
            assert field.default == ref.default, f"{label}.{name} default"
            assert bounds(field) == bounds(ref), f"{label}.{name} bounds"
        assert model.model_fields["max_depth"].default == PRISM_DISCOVERY_DEFAULT_MAX_DEPTH
        assert bounds(model.model_fields["max_depth"]) == canonical
