"""AI refinement settings: CLI/option values, ``PRISM_AI_*`` environment fallbacks, defaults and validation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional

from .models import PrismOptions

DEFAULT_MAX_CHARS = 16000
DEFAULT_MAX_FILES = 12
DEFAULT_FILE_CHARS = 2500
DEFAULT_MAX_CALLS = 8
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 4096
STRATEGIES = ("single", "map-reduce")
DEFAULT_AGENT_MAX_STEPS = 15
DEFAULT_AGENT_TIMEOUT = 300.0
DEFAULT_AGENT_MAX_TOKENS = 200_000


@dataclass(frozen=True)
class AiSettings:
    """Resolved limits and behaviour of the AI refiner."""

    max_chars: int = DEFAULT_MAX_CHARS
    max_files: int = DEFAULT_MAX_FILES
    file_chars: int = DEFAULT_FILE_CHARS
    strategy: str = "single"
    max_calls: int = DEFAULT_MAX_CALLS
    keep_unverified: bool = False
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS


def _positive_int(source: str, raw: object) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{source} must be a positive integer (got {raw!r})") from None
    if value <= 0:
        raise ValueError(f"{source} must be a positive integer (got {raw!r})")
    return value


def _bool(source: str, raw: object) -> bool:
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{source} must be a boolean (true/false), got {raw!r}")


def _int_setting(opt_value: Optional[int], opt_name: str, env: Mapping[str, str], env_name: str, default: int) -> int:
    if opt_value is not None:
        return _positive_int(opt_name, opt_value)
    raw = env.get(env_name)
    if raw is not None and raw.strip():
        return _positive_int(env_name, raw)
    return default


def resolve_ai_settings(
    options: Optional[PrismOptions] = None, env: Optional[Mapping[str, str]] = None
) -> AiSettings:
    """Resolve settings with precedence option/CLI > ``PRISM_AI_*`` env > defaults. Raises ``ValueError``."""
    opts = options or PrismOptions()
    env = os.environ if env is None else env

    if opts.ai_strategy is not None:
        strategy, source = opts.ai_strategy, "--ai-strategy"
    else:
        strategy, source = (env.get("PRISM_AI_STRATEGY") or "").strip().lower() or "single", "PRISM_AI_STRATEGY"
    if strategy not in STRATEGIES:  # validated unconditionally, whatever its source
        raise ValueError(f"{source} must be one of {', '.join(STRATEGIES)} (got {strategy!r})")

    if opts.ai_keep_unverified is not None:
        keep = bool(opts.ai_keep_unverified)
    else:
        keep = _bool("PRISM_AI_KEEP_UNVERIFIED", env.get("PRISM_AI_KEEP_UNVERIFIED", ""))

    temperature = DEFAULT_TEMPERATURE
    if opts.ai_temperature is not None:
        temperature, temp_source, raw_temp = opts.ai_temperature, "--ai-temperature", opts.ai_temperature
    else:
        temp_source, raw_temp = "PRISM_AI_TEMPERATURE", env.get("PRISM_AI_TEMPERATURE")
    if raw_temp is not None and str(raw_temp).strip():
        try:
            temperature = float(raw_temp)
        except ValueError:
            raise ValueError(f"{temp_source} must be a number between 0 and 2 (got {raw_temp!r})") from None
        if not 0.0 <= temperature <= 2.0:
            raise ValueError(f"{temp_source} must be a number between 0 and 2 (got {raw_temp!r})")

    if opts.ai_max_tokens is not None:
        max_tokens = _positive_int("--ai-max-tokens", opts.ai_max_tokens)
    elif (env.get("PRISM_AI_MAX_TOKENS") or "").strip():
        max_tokens = _positive_int("PRISM_AI_MAX_TOKENS", env["PRISM_AI_MAX_TOKENS"])
    elif (env.get("LITELLM_MAX_TOKENS") or "").strip():
        max_tokens = _positive_int("LITELLM_MAX_TOKENS", env["LITELLM_MAX_TOKENS"])
    else:
        max_tokens = DEFAULT_MAX_TOKENS

    return AiSettings(
        max_chars=_int_setting(opts.ai_max_chars, "--ai-max-chars", env, "PRISM_AI_MAX_CHARS", DEFAULT_MAX_CHARS),
        max_files=_int_setting(opts.ai_max_files, "--ai-max-files", env, "PRISM_AI_MAX_FILES", DEFAULT_MAX_FILES),
        file_chars=_int_setting(opts.ai_file_chars, "--ai-file-chars", env, "PRISM_AI_FILE_CHARS", DEFAULT_FILE_CHARS),
        strategy=strategy,
        max_calls=_int_setting(opts.ai_max_calls, "--ai-max-calls", env, "PRISM_AI_MAX_CALLS", DEFAULT_MAX_CALLS),
        keep_unverified=keep,
        temperature=temperature,
        max_tokens=max_tokens,
    )


@dataclass(frozen=True)
class AgentSettings:
    """Resolved settings of the opt-in agentic mode (independent from ``--use-ai``)."""

    enabled: bool = False
    max_steps: int = DEFAULT_AGENT_MAX_STEPS
    timeout_seconds: float = DEFAULT_AGENT_TIMEOUT
    max_total_tokens: int = DEFAULT_AGENT_MAX_TOKENS
    model: Optional[str] = None
    """Explicit model; ``None`` means ``LITELLM_AGENT_MODEL`` then ``LITELLM_MODEL`` (resolved by the agent)."""


def resolve_agent_settings(
    options: Optional[PrismOptions] = None, env: Optional[Mapping[str, str]] = None
) -> AgentSettings:
    """Resolve agent settings with precedence option/CLI > ``PRISM_AGENT*`` env > defaults. Raises ``ValueError``."""
    opts = options or PrismOptions()
    env = os.environ if env is None else env

    if opts.agentic is not None:
        enabled = bool(opts.agentic)
    else:
        enabled = _bool("PRISM_AGENTIC", env.get("PRISM_AGENTIC", ""))

    if opts.agent_timeout is not None:
        timeout, source, raw = float(opts.agent_timeout), "--agent-timeout", opts.agent_timeout
    else:
        timeout, source, raw = DEFAULT_AGENT_TIMEOUT, "PRISM_AGENT_TIMEOUT", env.get("PRISM_AGENT_TIMEOUT")
    if raw is not None and str(raw).strip():
        try:
            timeout = float(raw)
        except ValueError:
            raise ValueError(f"{source} must be a positive number of seconds (got {raw!r})") from None
        if not timeout > 0 or timeout != timeout or timeout == float("inf"):
            raise ValueError(f"{source} must be a positive number of seconds (got {raw!r})")

    model = (opts.agent_model or "").strip() or None
    return AgentSettings(
        enabled=enabled,
        max_steps=_int_setting(
            opts.agent_max_steps, "--max-steps", env, "PRISM_AGENT_MAX_STEPS", DEFAULT_AGENT_MAX_STEPS
        ),
        timeout_seconds=timeout,
        max_total_tokens=_int_setting(
            opts.agent_max_tokens, "--agent-max-tokens", env, "PRISM_AGENT_MAX_TOKENS", DEFAULT_AGENT_MAX_TOKENS
        ),
        model=model,
    )
