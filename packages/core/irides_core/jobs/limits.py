"""Server-side ceilings for options supplied by remote callers (API / MCP -> worker).

The request models cap every value with pydantic bounds; the worker additionally clamps them to operator-defined
ceilings (``IRIDES_AGENT_MAX_STEPS_CEILING``, ``IRIDES_AGENT_TIMEOUT_CEILING``, ``IRIDES_AGENT_MAX_TOKENS_CEILING``,
default = the pydantic caps) and honours a remotely requested model (``agent_model`` / ``ai_model``) only when it is
listed in ``IRIDES_AGENT_MODEL_ALLOWLIST`` (comma separated); otherwise the server's default model is used.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

#: field -> (env ceiling variable, pydantic cap, built-in default used when the request leaves the field unset)
_CEILINGS = {
    "agent_max_steps": ("IRIDES_AGENT_MAX_STEPS_CEILING", 50, 15),
    "agent_timeout": ("IRIDES_AGENT_TIMEOUT_CEILING", 900.0, 300.0),
    "agent_max_tokens": ("IRIDES_AGENT_MAX_TOKENS_CEILING", 1_000_000, 200_000),
}
_MODEL_FIELDS = ("agent_model", "ai_model")


def _ceiling(env: Mapping[str, str], name: str, cap: Any) -> Any:
    raw = (env.get(name) or "").strip()
    if not raw:
        return cap
    try:
        value = type(cap)(float(raw)) if isinstance(cap, float) else int(raw)
    except ValueError:
        return cap
    return value if value > 0 else cap


def apply_remote_limits(
    values: Dict[str, Any], env: Optional[Mapping[str, str]] = None
) -> Tuple[Dict[str, Any], List[str]]:
    """Return ``(values with clamped budgets / filtered models, warnings)``; ``values`` is not modified."""
    env = os.environ if env is None else env
    out = dict(values)
    warnings: List[str] = []
    for field, (env_name, cap, default) in _CEILINGS.items():
        if field not in out:
            continue
        ceiling = _ceiling(env, env_name, cap)
        requested = out.get(field)
        if requested is None:
            if (env.get(env_name) or "").strip() and default > ceiling:
                out[field] = ceiling  # the built-in default would exceed the operator's ceiling
            continue
        if requested > ceiling:
            out[field] = ceiling
            warnings.append(f"{field}={requested} exceeds the server ceiling {env_name}={ceiling}; clamped.")
    allowed = {m.strip() for m in (env.get("IRIDES_AGENT_MODEL_ALLOWLIST") or "").split(",") if m.strip()}
    for field in _MODEL_FIELDS:
        model = out.get(field)
        if model and model not in allowed:
            out[field] = None
            warnings.append(
                f"{field} '{model}' ignored: not listed in IRIDES_AGENT_MODEL_ALLOWLIST; the server default model is used."
            )
    return out, warnings
