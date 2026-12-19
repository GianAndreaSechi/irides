import json
from unittest.mock import MagicMock, patch

from irides_core import LLMJsonClient
from irides_prism import PrismOptions, run_prism


def test_ai_refiner_skipped_when_no_api_key(tmp_path, monkeypatch):
    for key in (
        "LITELLM_API_KEY",
        "LITELLM_API_BASE",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "AZURE_API_KEY",
        "COHERE_API_KEY",
        "MISTRAL_API_KEY",
        "GROQ_API_KEY",
        "TOGETHERAI_API_KEY",
        "OPENROUTER_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    (tmp_path / "requirements.txt").write_text("boto3\n", encoding="utf-8")

    report = run_prism(PrismOptions(paths=[str(tmp_path)], use_ai=True))
    assert report.ok is True
    assert report.targets[0].mode == "static"
    assert report.targets[0].ai_status == "skipped_no_api_key"
    assert (tmp_path / "technology.md").exists()


def test_ai_refiner_applies_refinements_with_mock_litellm(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-demo-key")
    (tmp_path / "requirements.txt").write_text("psycopg2-binary\nboto3\n", encoding="utf-8")
    (tmp_path / "repository.py").write_text("def fetch(table): return f'SELECT * FROM {table}'  # public.ledger_entries\n", encoding="utf-8")

    ai_payload = {
        "database_summary": "Stores dynamic ledger entries in PostgreSQL.",
        "technology_summary": "Python service backed by PostgreSQL and AWS S3.",
        "additional_tables": [
            {
                "table": "ledger_entries",
                "schema_name": "public",
                "db_type": "postgres",
                "usage": ["read"],
                "path": "repository.py",
                "line": 1,
                "quote": "# public.ledger_entries",
            }
        ],
    }

    mock_msg = MagicMock()
    mock_msg.content = json.dumps(ai_payload)
    mock_choice = MagicMock()
    mock_choice.message = mock_msg
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]

    with patch.dict("sys.modules", {"litellm": MagicMock(completion=MagicMock(return_value=mock_resp))}):
        report = run_prism(PrismOptions(paths=[str(tmp_path)], use_ai=True))

    assert report.ok is True
    assert report.targets[0].mode == "ai"
    assert report.targets[0].ai_status == "applied"
    assert "ledger_entries" in {t.table for t in report.targets[0].database_doc.tables}
    assert "mode: ai" in (tmp_path / "database.md").read_text(encoding="utf-8")


def test_ai_refiner_falls_back_cleanly_on_error(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-demo-key")
    (tmp_path / "requirements.txt").write_text("boto3\n", encoding="utf-8")

    mock_litellm = MagicMock()
    mock_litellm.completion.side_effect = RuntimeError("timeout")

    with patch.object(LLMJsonClient, "complete_json", return_value=None):
        report = run_prism(PrismOptions(paths=[str(tmp_path)], use_ai=True))

    assert report.ok is True
    assert report.targets[0].mode == "static"
    assert report.targets[0].ai_status == "failed"
    assert (tmp_path / "technology.md").exists()


def test_ai_refiner_reports_counts_and_uses_temperature_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-demo-key")
    monkeypatch.setenv("LITELLM_JSON_MODE", "off")
    (tmp_path / "repository.py").write_text("import psycopg2\nq = 'SELECT a FROM real_tbl'  # extra_tbl\n", encoding="utf-8")
    payload = {
        "additional_tables": [
            {"table": "extra_tbl", "path": "repository.py", "line": 2, "quote": "# extra_tbl"},
            {"table": "forged", "path": "repository.py", "line": 2, "quote": "FROM forged"},
        ],
        "remove_tables": [{"table": "real_tbl", "reason": "not a real table"}],
    }
    msg = MagicMock()
    msg.content = json.dumps(payload)
    resp = MagicMock()
    resp.choices = [MagicMock(message=msg)]
    litellm = MagicMock(completion=MagicMock(return_value=resp))
    with patch.dict("sys.modules", {"litellm": litellm}):
        report = run_prism(PrismOptions(paths=[str(tmp_path)], use_ai=True, dry_run=True))
    res = report.targets[0]
    assert litellm.completion.call_args.kwargs["temperature"] == 0.0
    assert (res.ai_verified, res.ai_unverified, res.ai_dropped) == (1, 0, 1)
    assert [(r.name, r.reason) for r in res.ai_removed] == [("real_tbl", "not a real table")]
