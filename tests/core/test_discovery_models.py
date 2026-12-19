from unittest.mock import MagicMock, patch

from irides_core.ai.ai_service import AIDocumentationService, LLMJsonClient
from irides_core.contracts.discovery_models import (
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DocEvidence,
    TechnologyEntry,
    TechnologyOverviewDoc,
    is_irides_managed_markdown,
)


def test_discovery_models_roundtrip():
    db_doc = DatabaseOverviewDoc(
        project="checkout",
        instances=[
            DatabaseInstanceEntry(
                db_type="postgres",
                instance="orders_db",
                host="pg.internal",
                port=5432,
                confidence="high",
                evidence=[DocEvidence(path="docker-compose.yml", symbol="postgres")],
            )
        ],
        tables=[
            DatabaseTableEntry(
                table="orders",
                schema_name="public",
                db_type="postgres",
                usage=["read", "write"],
                confidence="high",
                evidence=[DocEvidence(path="src/repo.py")],
            )
        ],
    )
    assert db_doc.managed_by == "irides"
    assert db_doc.doc_type == "database"
    assert db_doc.instances[0].host == "pg.internal"
    assert db_doc.tables[0].usage == ["read", "write"]

    tech_doc = TechnologyOverviewDoc(
        project="checkout",
        technologies=[
            TechnologyEntry(
                canonical_id="aws-s3",
                name="AWS S3",
                category="Cloud & Storage",
                confidence="high",
            )
        ],
    )
    assert tech_doc.doc_type == "technology"
    assert tech_doc.technologies[0].canonical_id == "aws-s3"


def test_is_irides_managed_markdown():
    managed = "---\nmanaged_by: irides\ndoc_type: database\n---\n\n# DB\n"
    unmanaged_fm = "---\ntitle: Database\n---\n\n# DB\n"
    plain_md = "# Database\n\nManual notes.\n"

    assert is_irides_managed_markdown(managed) is True
    assert is_irides_managed_markdown(unmanaged_fm) is False
    assert is_irides_managed_markdown(plain_md) is False


def test_llm_json_client_has_api_key(monkeypatch):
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

    assert LLMJsonClient.has_api_key() is False
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test-123")
    assert LLMJsonClient.has_api_key() is True


def test_llm_json_client_strips_fences_and_parses_json():
    client = LLMJsonClient(model_name="gpt-4o-mini")
    mock_msg = MagicMock()
    mock_msg.content = '```json\n{"ok": true, "summary": "hi"}\n```'
    mock_choice = MagicMock()
    mock_choice.message = mock_msg
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]

    with patch.dict("sys.modules", {"litellm": MagicMock(completion=MagicMock(return_value=mock_resp))}):
        res = client.complete_json("sys", "usr", context_label="test")

    assert res == {"ok": True, "summary": "hi"}
    assert client.last_error is None
    assert isinstance(AIDocumentationService().client, LLMJsonClient)


def test_new_optional_fields_have_backwards_compatible_defaults():
    from irides_core import DatabaseInstanceEntry, DatabaseOverviewDoc, DatabaseTableEntry, DoubtEntry

    assert DatabaseInstanceEntry(db_type="postgres").dependency_only is False
    tbl = DatabaseTableEntry(table="t")
    assert tbl.from_fixtures is False and tbl.dynamic is False
    doc = DatabaseOverviewDoc.model_validate({"project": "p", "instances": [{"db_type": "x"}], "tables": [{"table": "t"}]})
    assert doc.doubts == []
    d = DoubtEntry(kind="dynamic_table", subject="s", reason="r")
    assert d.evidence == []
