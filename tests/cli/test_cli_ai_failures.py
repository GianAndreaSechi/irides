"""CLI: AI failure summary on stderr and --fail-on-ai-error exit code (no network)."""

import json
import sqlite3

import pytest

from irides_cli.dto.reports import AIFailure, AIReport
from irides_cli.exit_codes import EXIT_AI_FAILURE
from irides_cli.main import main as cli_main
from irides_cli.presentation.ai_report import format_ai_report


class FakeAI:
    failing = {"bad"}

    def __init__(self, *a, **k):
        self.last_error = None

    def generate_table_documentation(self, schema_dict):
        name = schema_dict["table_name"]
        if name in self.failing:
            self.last_error = "LLM\nexploded"
            return None
        self.last_error = None
        return {"summary": name}


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = tmp_path / "d.sqlite"
    conn = sqlite3.connect(str(db))
    conn.executescript("CREATE TABLE good (id INTEGER); CREATE TABLE bad (id INTEGER);")
    conn.commit()
    conn.close()
    cfg = tmp_path / "irides.yaml"
    cfg.write_text(f"targets:\n  demo:\n    type: sqlite\n    database: {db}\n", encoding="utf-8")
    monkeypatch.setenv("STORAGE_METADATA_DIR", str(tmp_path / "meta"))
    monkeypatch.setenv("STORAGE_EXPORT_DIR", str(tmp_path / "exp"))
    monkeypatch.setenv("DB_TARGETS", "")
    monkeypatch.delenv("IRIDES_FAIL_ON_AI_ERROR", raising=False)
    monkeypatch.setattr("irides_core.db.catalog.AIDocumentationService", FakeAI)
    return ["-c", str(cfg), "describe", "--target", "demo", "--generate-ai-docs"]


def test_summary_on_stderr_and_stdout_json_unchanged(env, capsys):
    assert cli_main(env) == 0
    out, err = capsys.readouterr()
    docs = json.loads(out)  # stdout is still pure JSON
    assert {d["table_name"]: d["ai_generation_status"] for d in docs} == {
        "good": "generated",
        "bad": "failed",
    }
    assert "AI generated: 1, reused: 0, failed: 1 / 2 tables" in err
    assert "demo/" in err and ".bad: LLM exploded" in err


def test_no_summary_without_generate_ai_docs(env, capsys):
    env.remove("--generate-ai-docs")
    assert cli_main(env) == 0
    assert "AI generated" not in capsys.readouterr().err


def test_fail_on_ai_error_flag_exit_code_3_after_output(env, capsys):
    assert cli_main(env + ["--fail-on-ai-error"]) == 3
    out, err = capsys.readouterr()
    assert len(json.loads(out)) == 2
    assert "failed: 1" in err


@pytest.mark.parametrize("value", ["true", "1", "YES", "Yes"])
def test_fail_on_ai_error_env_var(env, monkeypatch, capsys, value):
    monkeypatch.setenv("IRIDES_FAIL_ON_AI_ERROR", value)
    assert cli_main(env) == 3


def test_env_var_falsey_keeps_exit_zero(env, monkeypatch):
    monkeypatch.setenv("IRIDES_FAIL_ON_AI_ERROR", "no")
    assert cli_main(env) == 0


def test_flag_exit_zero_when_nothing_failed(env, monkeypatch):
    monkeypatch.setattr(FakeAI, "failing", set())
    assert cli_main(env + ["--fail-on-ai-error"]) == 0


def test_only_if_changed_rerun_regenerates_failed_and_reports(env, monkeypatch, capsys):
    assert cli_main(env) == 0
    capsys.readouterr()
    monkeypatch.setattr(FakeAI, "failing", set())
    assert cli_main(env + ["--only-if-changed", "--fail-on-ai-error"]) == 0
    _, err = capsys.readouterr()
    assert "AI generated: 1, reused: 1, failed: 0 / 2 tables" in err


def test_exit_code_constant():
    assert EXIT_AI_FAILURE == 3


def test_report_truncates_after_ten_failures():
    report = AIReport(
        failed=12,
        failures=[AIFailure(table=f"c/i/s.t{i}", error="boom\n" + "x" * 500) for i in range(12)],
    )
    lines = format_ai_report(report)
    assert lines[0] == "irides: AI generated: 0, reused: 0, failed: 12 / 12 tables"
    assert len([l for l in lines if "AI failed:" in l]) == 10
    assert lines[-1] == "irides:   ... and 2 more"
    assert all(len(l) < 260 for l in lines)


def test_report_is_pure_data():
    assert not hasattr(AIReport(), "format_lines")
    assert AIReport(failed=1, fail_on_ai_error=True).should_fail
    assert not AIReport(failed=1).should_fail


def test_many_failures_summary_in_cli(env, monkeypatch, capsys):
    monkeypatch.setattr(FakeAI, "failing", {"good", "bad"})
    assert cli_main(env) == 0
    _, err = capsys.readouterr()
    assert "failed: 2 / 2 tables" in err


def test_litellm_stdout_noise_does_not_break_json(env, monkeypatch, capsys):
    import sys
    import types

    monkeypatch.undo()  # drop FakeAI patch; env vars re-set below
    stub = types.ModuleType("litellm")

    def completion(**kw):
        print("Give Feedback / Get Help: https://github.com/BerriAI/litellm/issues/new")
        print("LiteLLM.Info: If you need to debug this error, use `litellm._turn_on_debug()'.")
        raise RuntimeError("provider exploded")

    stub.completion = completion
    stub.suppress_debug_info = False
    monkeypatch.setitem(sys.modules, "litellm", stub)
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test")
    monkeypatch.setenv("LITELLM_MAX_RETRIES", "1")
    monkeypatch.setattr("time.sleep", lambda s: None)
    import sqlite3, pathlib
    # rebuild a minimal config since monkeypatch.undo() reverted fixture env
    argv = list(env)
    cfg = pathlib.Path(argv[1])
    monkeypatch.setenv("STORAGE_METADATA_DIR", str(cfg.parent / "meta2"))
    monkeypatch.setenv("STORAGE_EXPORT_DIR", str(cfg.parent / "exp2"))
    monkeypatch.setenv("DB_TARGETS", "")
    rc = cli_main(argv)
    out, err = capsys.readouterr()
    docs = json.loads(out)  # stdout must stay valid JSON
    assert rc == 0
    assert all(d["ai_generation_status"] == "failed" for d in docs)
    assert "Give Feedback" in err
    assert stub.suppress_debug_info is True


def test_set_env_accepts_fail_on_ai_error(tmp_path, capsys):
    env_file = tmp_path / ".env"
    assert cli_main(["-e", str(env_file), "config", "set-env", "IRIDES_FAIL_ON_AI_ERROR", "true"]) == 0
    capsys.readouterr()
    assert cli_main(["-e", str(env_file), "config", "list-env"]) == 0
    assert "IRIDES_FAIL_ON_AI_ERROR" in capsys.readouterr().out
