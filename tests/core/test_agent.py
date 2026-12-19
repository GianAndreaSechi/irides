import json
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from irides_core.ai.agent import AgentBudget, ToolSpec, resolve_agent_model, run_agent

SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


def _call(name, args, cid="c1"):
    return SimpleNamespace(id=cid, type="function", function=SimpleNamespace(name=name, arguments=args if isinstance(args, str) else json.dumps(args)))


def _resp(tool_calls=None, content=None, tokens=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    usage = SimpleNamespace(prompt_tokens=tokens, completion_tokens=0) if tokens is not None else None
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in ("LITELLM_API_BASE", "IRIDES_LLM_API_BASE_ALLOWLIST", "LITELLM_AGENT_MODEL", "LITELLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test-key-not-real")


def _echo():
    return ToolSpec("echo", "echo", {"type": "object", "properties": {"text": {"type": "string"}}}, lambda a: a.get("text", ""))


def _run(responses, tools=None, **kw):
    calls = []

    def fake(**kwargs):
        calls.append({**kwargs, "messages": list(kwargs["messages"])})
        item = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    with patch("litellm.completion", side_effect=fake):
        result = run_agent("sys", "user", tools if tools is not None else [_echo()], result_schema=SCHEMA, **kw)
    return result, calls


def test_completes_via_submit_result():
    res, calls = _run([_resp([_call("echo", {"text": "hi"})]), _resp([_call("submit_result", {"answer": "42"})])])
    assert res.status == "completed" and res.result == {"answer": "42"}
    assert res.steps == 2 and [c["name"] for c in res.tool_calls] == ["echo", "submit_result"]
    assert all(c["ok"] for c in res.tool_calls)
    kw = calls[0]
    assert kw["tool_choice"] == "auto" and kw["temperature"] == 0.0
    assert {t["function"]["name"] for t in kw["tools"]} == {"echo", "submit_result"}
    assert calls[1]["messages"][-1]["role"] == "tool" and calls[1]["messages"][-1]["content"] == "hi"


def test_completes_via_json_content(monkeypatch):
    # injected completion_fn: no litellm patching, and no API key needed
    for k in ("LITELLM_API_KEY",):
        monkeypatch.delenv(k, raising=False)
    seen = []

    def fake(**kw):
        seen.append(kw)
        return _resp(content='```json\n{"answer": "x"}\n```')

    res = run_agent("sys", "user", [], result_schema=SCHEMA, completion_fn=fake)
    assert res.status == "completed" and res.result == {"answer": "x"} and seen[0]["tool_choice"] == "auto"


def test_non_json_content_is_nudged_then_budget():
    res, calls = _run([_resp(content="thinking...")], budget=AgentBudget(max_steps=2))
    assert res.status == "budget_exhausted" and res.steps == 2
    assert "submit_result" in calls[1]["messages"][-1]["content"]


def test_step_budget():
    res, _ = _run([_resp([_call("echo", {"text": "a"})])], budget=AgentBudget(max_steps=3))
    assert res.status == "budget_exhausted" and res.steps == 3 and len(res.tool_calls) == 3
    assert "step budget" in res.error and "echo" in res.transcript_summary


def test_token_budget_uses_usage():
    res, calls = _run([_resp([_call("echo", {})], tokens=600)], budget=AgentBudget(max_total_tokens=1000, max_steps=10))
    assert res.status == "budget_exhausted" and res.tokens_used == 1200 and len(calls) == 2
    assert "token budget" in res.error


def test_token_budget_estimates_without_usage():
    big = ToolSpec("big", "d", {"type": "object"}, lambda a: "x" * 4000)
    res, _ = _run([_resp([_call("big", {})])], tools=[big], budget=AgentBudget(max_total_tokens=1500, max_steps=50, max_tool_output_chars=8000))
    assert res.status == "budget_exhausted" and res.tokens_used >= 1500


def test_wall_clock_timeout():
    slow = ToolSpec("slow", "d", {"type": "object"}, lambda a: time.sleep(0.3) or "done")
    res, _ = _run([_resp([_call("slow", {})])], tools=[slow], budget=AgentBudget(timeout_seconds=0.2, max_steps=10))
    assert res.status == "timeout" and res.result is None


def test_model_call_timeout_exception():
    class Timeout(Exception):
        pass

    res, _ = _run([Timeout("request timed out")])
    assert res.status == "timeout"


def test_model_call_failure_is_redacted_and_not_raised():
    def boom(**kw):
        raise RuntimeError("boom password=hunter2hunter2")

    res = run_agent("sys", "user", [_echo()], result_schema=SCHEMA, completion_fn=boom)
    assert res.status == "failed" and "hunter2" not in res.error


def test_tool_error_is_returned_to_model():
    def bad(a):
        raise ValueError("kaput api_key=sk-abcdefghijklmnop1234")

    tool = ToolSpec("bad", "d", {"type": "object"}, bad)
    res, calls = _run([_resp([_call("bad", {})]), _resp([_call("submit_result", {"answer": "ok"})])], tools=[tool])
    assert res.status == "completed"
    assert res.tool_calls[0]["ok"] is False and "kaput" in res.tool_calls[0]["error"]
    sent = calls[1]["messages"][-1]["content"]
    assert sent.startswith("error:") and "sk-abcdefghijklmnop1234" not in sent


def test_unknown_tool_rejected():
    res, calls = _run([_resp([_call("rm_rf", {})]), _resp([_call("submit_result", {"answer": "ok"})])])
    assert res.status == "completed" and res.tool_calls[0]["ok"] is False
    assert "unknown tool" in calls[1]["messages"][-1]["content"]


@pytest.mark.parametrize("bad", ["{not json", "[1, 2]", '"str"'])
def test_malformed_arguments_rejected(bad):
    res, calls = _run([_resp([_call("echo", bad)]), _resp([_call("submit_result", {"answer": "ok"})])])
    assert res.status == "completed" and res.tool_calls[0]["ok"] is False
    assert calls[1]["messages"][-1]["content"].startswith("error:")


def test_submit_result_requires_schema_fields():
    res, _ = _run([_resp([_call("submit_result", {})]), _resp([_call("submit_result", {"answer": "ok"})])])
    assert res.status == "completed" and res.tool_calls[0]["ok"] is False and "answer" in res.tool_calls[0]["error"]


def test_tool_output_truncated():
    big = ToolSpec("big", "d", {"type": "object"}, lambda a: "y" * 50_000)
    res, calls = _run([_resp([_call("big", {})]), _resp([_call("submit_result", {"answer": "ok"})])], tools=[big], budget=AgentBudget(max_tool_output_chars=1000))
    out = calls[1]["messages"][-1]["content"]
    assert len(out) < 1100 and "truncated" in out


def test_tool_output_is_redacted():
    leaky = ToolSpec("leak", "d", {"type": "object"}, lambda a: "DB_PASSWORD=hunter2hunter2\nAKIAABCDEFGHIJKLMNOP\n-----BEGIN PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----")
    res, calls = _run([_resp([_call("leak", {})]), _resp([_call("submit_result", {"answer": "ok"})])], tools=[leaky])
    sent = calls[1]["messages"][-1]["content"]
    assert "hunter2" not in sent and "AKIAABCDEFGH" not in sent and "MIIabc" not in sent


def test_recorded_args_redacted_and_truncated():
    res, _ = _run([_resp([_call("echo", {"text": "password=hunter2hunter2 " + "z" * 2000})]), _resp([_call("submit_result", {"answer": "ok"})])])
    rec = res.tool_calls[0]["args"]
    assert "hunter2" not in rec and len(rec) <= 300


def test_max_tool_calls_per_step():
    many = [_call("echo", {"text": str(i)}, cid=f"c{i}") for i in range(5)]
    res, calls = _run([_resp(many), _resp([_call("submit_result", {"answer": "ok"})])], budget=AgentBudget(max_tool_calls_per_step=2))
    assert [c["ok"] for c in res.tool_calls[:5]] == [True, True, False, False, False]
    tool_msgs = [m for m in calls[1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 5  # every tool_call id is answered


def test_allowlist_fail_closed(monkeypatch):
    monkeypatch.setenv("IRIDES_LLM_API_BASE_ALLOWLIST", "llm.corp")
    monkeypatch.setenv("LITELLM_API_BASE", "http://evil.example/v1")
    res, calls = _run([_resp([_call("submit_result", {"answer": "x"})])])
    assert res.status == "skipped_untrusted_config" and "ALLOWLIST" in res.error and calls == []


def test_allowlist_set_without_api_base_fails_closed(monkeypatch):
    monkeypatch.setenv("IRIDES_LLM_API_BASE_ALLOWLIST", "llm.corp")
    res, calls = _run([_resp([_call("submit_result", {"answer": "x"})])])
    assert res.status == "skipped_untrusted_config" and calls == []


def test_allowlisted_base_is_used(monkeypatch):
    monkeypatch.setenv("IRIDES_LLM_API_BASE_ALLOWLIST", "llm.corp")
    monkeypatch.setenv("LITELLM_API_BASE", "https://llm.corp/v1")
    res, calls = _run([_resp([_call("submit_result", {"answer": "x"})])])
    assert res.status == "completed" and calls[0]["api_base"] == "https://llm.corp/v1"


def test_no_api_key_skipped(monkeypatch):
    for k in ("LITELLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "AZURE_API_KEY",
              "COHERE_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "TOGETHERAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    res, calls = _run([_resp([_call("submit_result", {"answer": "x"})])])
    assert res.status == "skipped_no_api_key" and calls == []


def test_model_resolution(monkeypatch):
    assert resolve_agent_model() == "gpt-4o-mini"
    monkeypatch.setenv("LITELLM_MODEL", "base-model")
    assert resolve_agent_model() == "base-model"
    monkeypatch.setenv("LITELLM_AGENT_MODEL", "agent-model")
    assert resolve_agent_model() == "agent-model"
    assert resolve_agent_model("explicit") == "explicit"
    _, calls = _run([_resp([_call("submit_result", {"answer": "x"})])], model_name="explicit")
    assert calls[0]["model"] == "explicit"


def test_stdout_is_kept_clean(capsys):
    def noisy(**kw):
        print("Give Feedback / Get Help")
        return _resp([_call("submit_result", {"answer": "x"})])

    with patch("litellm.completion", side_effect=noisy):
        run_agent("s", "u", [], result_schema=SCHEMA)
    assert "Give Feedback" not in capsys.readouterr().out


def test_completion_fn_still_enforces_the_allowlist(monkeypatch):
    monkeypatch.setenv("IRIDES_LLM_API_BASE_ALLOWLIST", "llm.corp")
    monkeypatch.setenv("LITELLM_API_BASE", "http://evil.example")
    called = []
    res = run_agent("s", "u", [], result_schema=SCHEMA, completion_fn=lambda **kw: called.append(kw))
    assert res.status == "skipped_untrusted_config" and called == []
