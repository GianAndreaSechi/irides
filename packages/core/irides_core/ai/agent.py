"""Bounded LiteLLM tool-calling agent loop.

``run_agent`` drives a tool-calling conversation with strict budgets (steps, tokens, wall clock, tool output size,
tool calls per step) and **never raises**: every failure is returned as an :class:`AgentResult` status so callers can
fall back to whatever they had before. Tool handlers are supplied by the caller; this module knows nothing about
files or repositories. All tool output is passed through :func:`redact_secrets` before it reaches the model.
"""

from __future__ import annotations

import inspect
import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from loguru import logger

from irides_core.ai.ai_service import (
    MAX_RESPONSE_CHARS,
    LLMJsonClient,
    call_litellm_completion,
    check_api_base_allowlist,
    llm_connection_kwargs,
    parse_json_object,
)
from irides_core.security.redaction import redact_secrets

SUBMIT_TOOL_NAME = "submit_result"

AGENT_STATUSES = (
    "completed",
    "budget_exhausted",
    "timeout",
    "failed",
    "skipped_no_api_key",
    "skipped_untrusted_config",
)

_MAX_RECORDED_ARGS_CHARS = 300
_MAX_ERROR_CHARS = 500


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call: JSON-schema ``parameters`` and a ``handler(args: dict) -> str | JSON-able``."""

    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[[Dict[str, Any]], Any]

    def to_litellm(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }


@dataclass(frozen=True)
class AgentBudget:
    """Limits of one agent run. Exhaustion stops the run with status ``budget_exhausted`` / ``timeout``."""

    max_steps: int = 15
    """Maximum model calls (tool-calling rounds)."""
    max_total_tokens: int = 200_000
    """Sum of prompt+completion tokens (usage when reported, else an estimate of chars/4)."""
    timeout_seconds: float = 300.0
    """Wall-clock limit of the whole run (monotonic clock); also caps each single model call."""
    call_timeout_seconds: Optional[float] = None
    """Per model call timeout (default ``LITELLM_TIMEOUT_SECONDS`` or 120)."""
    max_tool_output_chars: int = 8000
    """Tool results are truncated to this many characters before going back to the model."""
    max_tool_calls_per_step: int = 8
    """Tool calls beyond this many in a single model response are rejected (answered with an error)."""


@dataclass
class AgentResult:
    """Outcome of :func:`run_agent` (never an exception)."""

    status: str
    result: Optional[Dict[str, Any]] = None
    steps: int = 0
    tokens_used: int = 0
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    """``{"name", "args" (redacted, truncated), "ok", "error"}`` per tool call, in order."""
    error: Optional[str] = None
    transcript_summary: str = ""
    model: Optional[str] = None


def resolve_agent_model(model_name: Optional[str] = None) -> str:
    """Explicit model, else ``LITELLM_AGENT_MODEL``, else ``LITELLM_MODEL``, else ``gpt-4o-mini``."""
    from irides_core.config.configurations import ensure_dotenv_loaded

    ensure_dotenv_loaded()
    return (
        (model_name or "").strip()
        or (os.getenv("LITELLM_AGENT_MODEL") or "").strip()
        or (os.getenv("LITELLM_MODEL") or "").strip()
        or "gpt-4o-mini"
    )


def _safe(text: Any, cap: int = _MAX_ERROR_CHARS) -> str:
    return redact_secrets(" ".join(str(text).split()))[:cap]


def _record_args(raw: Any) -> str:
    try:
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
    except Exception:
        text = repr(raw)
    return redact_secrets(text)[:_MAX_RECORDED_ARGS_CHARS]


def _truncate(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    return text[:cap] + f"\n…[truncated {len(text) - cap} chars]"


def _tool_output(value: Any, cap: int) -> str:
    """Stringify, redact and truncate tool output (redaction first so secrets never survive truncation)."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            text = str(value)
    return _truncate(redact_secrets(text), cap)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _int_or_none(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _usage_tokens(response: Any) -> Optional[int]:
    usage = _get(response, "usage")
    if usage is None:
        return None
    total = _int_or_none(_get(usage, "total_tokens"))
    if total is not None:
        return total
    prompt, completion = _int_or_none(_get(usage, "prompt_tokens")), _int_or_none(_get(usage, "completion_tokens"))
    if prompt is not None and completion is not None:
        return prompt + completion
    return None


def _estimate_tokens(messages: List[Dict[str, Any]], assistant: Dict[str, Any]) -> int:
    try:
        chars = len(json.dumps(messages, default=str)) + len(json.dumps(assistant, default=str))
    except Exception:
        chars = 0
    return max(1, chars // 4)


def _submit_tool(schema: Dict[str, Any]) -> ToolSpec:
    return ToolSpec(
        name=SUBMIT_TOOL_NAME,
        description="Submit the final result and finish. Call this exactly once when you are done; the arguments are the result.",
        parameters=schema,
        handler=lambda args: "ok",
    )


def _missing_required(schema: Dict[str, Any], args: Dict[str, Any]) -> Optional[str]:
    required = schema.get("required") if isinstance(schema, dict) else None
    if isinstance(required, list):
        missing = [k for k in required if k not in args]
        if missing:
            return f"missing required field(s): {', '.join(str(m) for m in missing)}"
    return None


def _summary(steps: int, calls: List[Dict[str, Any]], reason: str) -> str:
    ok = sum(1 for c in calls if c.get("ok"))
    names: Dict[str, int] = {}
    for c in calls:
        key = str(c.get("name"))
        names[key] = names.get(key, 0) + 1
    by_name = ", ".join(f"{n}x{k}" for n, k in sorted(names.items())) or "none"
    return f"{reason}; {steps} step(s), {len(calls)} tool call(s) ({ok} ok): {by_name}"


class _ToolTimeout(Exception):
    """A tool handler did not finish before the agent's wall-clock deadline."""


_DEADLINE_GRACE_SECONDS = 0.25


def _accepts_deadline(handler: Callable[..., Any]) -> bool:
    try:
        return "deadline" in inspect.signature(handler).parameters
    except (TypeError, ValueError):
        return False


def _call_handler(handler: Callable[..., Any], args: Dict[str, Any], deadline: float) -> Any:
    """Run a tool handler with a hard wall-clock cap.

    Handlers that declare a ``deadline`` parameter receive the absolute ``time.monotonic()`` deadline and must check it
    (cooperative stop). Every handler additionally runs in a daemon thread that is abandoned when the deadline plus a
    short grace period passes, so a stuck handler can never keep the agent past its wall-clock budget.
    """
    holder: Dict[str, Any] = {}

    def target() -> None:
        try:
            holder["value"] = handler(args, deadline=deadline) if _accepts_deadline(handler) else handler(args)
        except BaseException as exc:  # reported to the model by the caller
            holder["error"] = exc

    worker = threading.Thread(target=target, name="irides-agent-tool", daemon=True)
    worker.start()
    worker.join(timeout=max(0.05, deadline - time.monotonic()) + _DEADLINE_GRACE_SECONDS)
    if worker.is_alive():
        raise _ToolTimeout("tool did not finish before the wall-clock deadline")
    if "error" in holder:
        err = holder["error"]
        if isinstance(err, Exception):
            raise err
        raise RuntimeError(f"tool aborted: {type(err).__name__}")
    return holder.get("value")


class _ToolRejected(Exception):
    """Tool call refused before/while executing (unknown tool, bad arguments, too many calls)."""


def _parse_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise _ToolRejected("arguments must be a JSON object")
    if not raw.strip():
        return {}
    if len(raw) > MAX_RESPONSE_CHARS:
        raise _ToolRejected(f"arguments too large ({len(raw)} chars)")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _ToolRejected(f"malformed JSON arguments: {exc.msg}") from None
    if not isinstance(parsed, dict):
        raise _ToolRejected("arguments must be a JSON object")
    return parsed


def run_agent(
    system_prompt: str,
    user_prompt: str,
    tools: List[ToolSpec],
    *,
    result_schema: Optional[Dict[str, Any]] = None,
    model_name: Optional[str] = None,
    budget: Optional[AgentBudget] = None,
    temperature: Optional[float] = 0.0,
    max_tokens: Optional[int] = None,
    context_label: str = "agent",
    completion_fn: Optional[Callable[..., Any]] = None,
) -> AgentResult:
    """Run a tool-calling loop until the model calls ``submit_result`` (or returns a JSON object) or a budget is hit.

    ``completion_fn(**kwargs)`` replaces ``litellm.completion`` (an injection seam for tests/alternative clients; it receives
    ``model``, ``messages``, ``tools``, ``tool_choice``, ``timeout`` plus connection/sampling kwargs and returns a LiteLLM-shaped
    response); the API-key and litellm checks are skipped for it, the base-URL allowlist still applies.
    ``result_schema`` is the JSON schema (``{"type": "object", ...}``) of the final answer; it becomes the parameters
    of the automatically added ``submit_result`` tool. Never raises.
    """
    try:
        return _run_agent(
            system_prompt,
            user_prompt,
            tools,
            result_schema,
            model_name,
            budget or AgentBudget(),
            temperature,
            max_tokens,
            context_label,
            completion_fn,
        )
    except Exception as exc:  # defensive: the contract is "never raises"
        return AgentResult(status="failed", error=_safe(f"unexpected agent error: {exc}"))


def _run_agent(
    system_prompt: str,
    user_prompt: str,
    tools: List[ToolSpec],
    result_schema: Optional[Dict[str, Any]],
    model_name: Optional[str],
    budget: AgentBudget,
    temperature: Optional[float],
    max_tokens: Optional[int],
    context_label: str,
    completion_fn: Optional[Callable[..., Any]] = None,
) -> AgentResult:
    started = time.monotonic()
    deadline = started + budget.timeout_seconds
    model = resolve_agent_model(model_name)
    out = AgentResult(status="failed", model=model)

    complete = completion_fn
    if complete is None:
        if not LLMJsonClient.has_api_key():
            out.status, out.error = "skipped_no_api_key", "No LLM API key configured."
            return out
        try:
            import litellm

            litellm.suppress_debug_info = True
        except ImportError:
            out.error = "litellm package is not installed"
            return out
        complete = lambda **kw: call_litellm_completion(litellm, **kw)  # noqa: E731

    conn = llm_connection_kwargs()
    blocked = check_api_base_allowlist(conn.get("api_base"))
    if blocked:  # fail closed: no request is made; the configuration (not the run) is what is refused
        out.status, out.error = "skipped_untrusted_config", _safe(blocked)
        logger.warning(f"agent: {blocked} ({context_label})")
        return out

    schema = result_schema if isinstance(result_schema, dict) and result_schema else {"type": "object", "properties": {}}
    registry: Dict[str, ToolSpec] = {t.name: t for t in tools if t.name != SUBMIT_TOOL_NAME}
    registry[SUBMIT_TOOL_NAME] = _submit_tool(schema)
    tool_defs = [t.to_litellm() for t in registry.values()]

    extra: Dict[str, Any] = {}
    if temperature is not None:
        extra["temperature"] = temperature
    if max_tokens is not None:
        extra["max_tokens"] = max_tokens
    default_call_timeout = float(budget.call_timeout_seconds or os.getenv("LITELLM_TIMEOUT_SECONDS") or 120)

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    logger.info(f"agent: starting '{context_label}' with model '{model}' (max_steps={budget.max_steps})")

    def finish(status: str, reason: str, result: Optional[Dict[str, Any]] = None) -> AgentResult:
        out.status, out.result = status, result
        out.error = None if status == "completed" else _safe(reason)
        out.transcript_summary = _summary(out.steps, out.tool_calls, reason)
        return out

    for _ in range(max(1, budget.max_steps)):
        remaining = budget.timeout_seconds - (time.monotonic() - started)
        if remaining <= 0:
            return finish("timeout", f"wall-clock timeout after {budget.timeout_seconds:g}s")
        if out.tokens_used >= budget.max_total_tokens:
            return finish("budget_exhausted", f"token budget exhausted ({out.tokens_used}/{budget.max_total_tokens})")

        try:
            response = complete(
                model=model,
                messages=messages,
                tools=tool_defs,
                tool_choice="auto",
                timeout=max(1.0, min(default_call_timeout, remaining)),
                **conn,
                **extra,
            )
            message = response.choices[0].message
        except Exception as exc:
            name = type(exc).__name__.lower()
            if "timeout" in name or "timed out" in str(exc).lower():
                return finish("timeout", f"model call timed out: {_safe(exc)}")
            return finish("failed", f"model call failed: {_safe(exc)}")
        out.steps += 1

        content = _get(message, "content")
        content = content if isinstance(content, str) else None
        raw_calls = _get(message, "tool_calls")
        raw_calls = raw_calls if isinstance(raw_calls, (list, tuple)) else []
        assistant: Dict[str, Any] = {"role": "assistant", "content": content}
        norm_calls: List[Dict[str, Any]] = []
        for i, tc in enumerate(raw_calls):
            fn = _get(tc, "function")
            norm_calls.append(
                {
                    "id": str(_get(tc, "id") or f"call_{out.steps}_{i}"),
                    "type": "function",
                    "function": {"name": str(_get(fn, "name") or ""), "arguments": _get(fn, "arguments") or ""},
                }
            )
        if norm_calls:
            assistant["tool_calls"] = norm_calls
        out.tokens_used += _usage_tokens(response) or _estimate_tokens(messages, assistant)
        messages.append(assistant)

        if not norm_calls:
            if content is not None and len(content) > MAX_RESPONSE_CHARS:
                return finish("failed", f"response too large ({len(content)} chars)")
            parsed, _err = parse_json_object(content, model) if content else (None, None)
            if parsed is not None:
                return finish("completed", "completed with a JSON answer", parsed)
            messages.append(
                {
                    "role": "user",
                    "content": f"Use the tools to investigate, then finish by calling `{SUBMIT_TOOL_NAME}` with the result.",
                }
            )
            continue

        submitted: Optional[Dict[str, Any]] = None
        for idx, call in enumerate(norm_calls):
            name = call["function"]["name"]
            raw_args = call["function"]["arguments"]
            record: Dict[str, Any] = {"name": _safe(name, 80), "args": _record_args(raw_args), "ok": False, "error": None}
            out.tool_calls.append(record)
            try:
                if idx >= budget.max_tool_calls_per_step:
                    raise _ToolRejected(f"too many tool calls in one step (max {budget.max_tool_calls_per_step})")
                spec = registry.get(name)
                if spec is None:
                    raise _ToolRejected(f"unknown tool {_safe(name, 80)!r}; available: {', '.join(sorted(registry))}")
                args = _parse_args(raw_args)
                if name == SUBMIT_TOOL_NAME:
                    problem = _missing_required(schema, args)
                    if problem:
                        raise _ToolRejected(problem)
                    submitted = args
                    output = "result received"
                else:
                    output = _tool_output(_call_handler(spec.handler, args, deadline), budget.max_tool_output_chars)
                record["ok"] = True
            except _ToolTimeout as exc:
                record["error"] = _safe(exc)
                return finish("timeout", f"wall-clock timeout after {budget.timeout_seconds:g}s (tool '{record['name']}')")
            except _ToolRejected as exc:
                record["error"] = _safe(exc)
                output = f"error: {record['error']}"
            except Exception as exc:  # handler failure is reported to the model, never raised
                record["error"] = _safe(f"{type(exc).__name__}: {exc}")
                output = f"error: {record['error']}"
            messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": _truncate(output, budget.max_tool_output_chars)}
            )

        if submitted is not None:
            return finish("completed", "completed via submit_result", submitted)

    return finish("budget_exhausted", f"step budget exhausted ({budget.max_steps} steps)")
