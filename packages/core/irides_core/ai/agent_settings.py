"""Generic resolution of the agentic-mode settings (flags / options > ``<PREFIX>_AGENT*`` env > defaults).

Used by ``irides-enrichment`` (prefix ``ENRICH``); ``irides-prism`` keeps its own equivalent resolver.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional

DEFAULT_AGENT_MAX_STEPS = 15
DEFAULT_AGENT_TIMEOUT = 300.0
DEFAULT_AGENT_MAX_TOKENS = 200_000


@dataclass(frozen=True)
class AgentSettings:
    """Resolved settings of an opt-in agentic mode (independent from ``--use-ai``)."""

    enabled: bool = False
    max_steps: int = DEFAULT_AGENT_MAX_STEPS
    timeout_seconds: float = DEFAULT_AGENT_TIMEOUT
    max_total_tokens: int = DEFAULT_AGENT_MAX_TOKENS
    model: Optional[str] = None
    """Explicit model; ``None`` means ``LITELLM_AGENT_MODEL`` then ``LITELLM_MODEL`` (resolved by the agent)."""
    keep_unverified: bool = False
    """Keep agent proposals whose evidence could not be verified (flagged ``ai-unverified``)."""


def parse_bool(source: str, raw: object) -> bool:
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{source} must be a boolean (true/false), got {raw!r}")


def parse_positive_int(source: str, raw: object) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{source} must be a positive integer (got {raw!r})") from None
    if value <= 0:
        raise ValueError(f"{source} must be a positive integer (got {raw!r})")
    return value


def resolve_agent_settings(
    env_prefix: str,
    *,
    agentic: Optional[bool] = None,
    max_steps: Optional[int] = None,
    timeout: Optional[float] = None,
    max_tokens: Optional[int] = None,
    model: Optional[str] = None,
    keep_unverified: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
) -> AgentSettings:
    """Resolve settings; option values win over ``<env_prefix>_AGENTIC`` / ``_AGENT_MAX_STEPS`` / ``_AGENT_TIMEOUT`` /
    ``_AGENT_MAX_TOKENS`` / ``_AI_KEEP_UNVERIFIED``. Raises ``ValueError`` on invalid values."""
    env = os.environ if env is None else env
    p = env_prefix

    enabled = bool(agentic) if agentic is not None else parse_bool(f"{p}_AGENTIC", env.get(f"{p}_AGENTIC", ""))
    keep = (
        bool(keep_unverified)
        if keep_unverified is not None
        else parse_bool(f"{p}_AI_KEEP_UNVERIFIED", env.get(f"{p}_AI_KEEP_UNVERIFIED", ""))
    )

    if timeout is not None:
        value, source, raw = float(timeout), "--agent-timeout", timeout
    else:
        value, source, raw = DEFAULT_AGENT_TIMEOUT, f"{p}_AGENT_TIMEOUT", env.get(f"{p}_AGENT_TIMEOUT")
    if raw is not None and str(raw).strip():
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{source} must be a positive number of seconds (got {raw!r})") from None
        if not value > 0 or value != value or value == float("inf"):
            raise ValueError(f"{source} must be a positive number of seconds (got {raw!r})")

    def _int(opt: Optional[int], opt_name: str, env_name: str, default: int) -> int:
        if opt is not None:
            return parse_positive_int(opt_name, opt)
        raw_env = env.get(env_name)
        if raw_env is not None and raw_env.strip():
            return parse_positive_int(env_name, raw_env)
        return default

    return AgentSettings(
        enabled=enabled,
        max_steps=_int(max_steps, "--max-steps", f"{p}_AGENT_MAX_STEPS", DEFAULT_AGENT_MAX_STEPS),
        timeout_seconds=value,
        max_total_tokens=_int(max_tokens, "--agent-max-tokens", f"{p}_AGENT_MAX_TOKENS", DEFAULT_AGENT_MAX_TOKENS),
        model=(model or "").strip() or None,
        keep_unverified=keep,
    )
