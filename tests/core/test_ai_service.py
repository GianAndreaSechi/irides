import json
import pytest
from unittest.mock import MagicMock, patch
from core.db_connector.ai_service import AIDocumentationService
from irides_core.ai.ai_service import LLMJsonClient
from irides_core.config.configurations import SUPPORTED_ENV_KEYS

TABLE_DESC = {
    "instance_name": "db.host.local",
    "schema_name": "mydb",
    "table_name": "users",
    "columns": [{"name": "id", "data_type": "int"}, {"name": "email", "data_type": "varchar"}],
    "primary_key": {"column_names": ["id"]},
    "foreign_keys": [],
}

AI_RESPONSE = {
    "summary": "Stores user accounts.",
    "column_descriptions": {"id": "Primary key", "email": "User email address"},
}


class TestAIDocumentationServiceInit:
    def test_default_model_from_env(self, monkeypatch):
        monkeypatch.setenv("LITELLM_MODEL", "claude-3-haiku")
        svc = AIDocumentationService()
        assert svc.model_name == "claude-3-haiku"

    def test_default_model_fallback(self, monkeypatch):
        monkeypatch.delenv("LITELLM_MODEL", raising=False)
        svc = AIDocumentationService()
        assert svc.model_name == "gpt-4o-mini"

    def test_explicit_model_overrides_env(self, monkeypatch):
        monkeypatch.setenv("LITELLM_MODEL", "ignored")
        svc = AIDocumentationService(model_name="my-model")
        assert svc.model_name == "my-model"


class TestAIDocumentationServiceGenerate:
    def _make_mock_response(self, content: dict):
        mock_msg = MagicMock()
        mock_msg.content = json.dumps(content)
        mock_choice = MagicMock()
        mock_choice.message = mock_msg
        mock_resp = MagicMock()
        mock_resp.choices = [mock_choice]
        return mock_resp

    def test_returns_documentation_on_success(self):
        svc = AIDocumentationService()
        mock_resp = self._make_mock_response(AI_RESPONSE)

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=MagicMock(return_value=mock_resp))}):
            result = svc.generate_table_documentation(TABLE_DESC)

        assert result is not None
        assert result["summary"] == "Stores user accounts."
        assert result["column_descriptions"]["id"] == "Primary key"
        assert "generated_at" in result
        assert result["model"] == svc.model_name

    def test_returns_none_when_litellm_not_installed(self):
        svc = AIDocumentationService()
        with patch.dict("sys.modules", {"litellm": None}):
            result = svc.generate_table_documentation(TABLE_DESC)
        assert result is None
        assert svc.last_error is not None

    def test_returns_none_on_api_error(self):
        svc = AIDocumentationService()
        mock_litellm = MagicMock()
        mock_litellm.completion.side_effect = RuntimeError("API unavailable")

        with patch.dict("sys.modules", {"litellm": mock_litellm}):
            result = svc.generate_table_documentation(TABLE_DESC)

        assert result is None
        assert "API unavailable" in svc.last_error

    def test_last_error_cleared_on_success(self):
        svc = AIDocumentationService()
        svc.last_error = "previous error"
        mock_resp = self._make_mock_response(AI_RESPONSE)

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=MagicMock(return_value=mock_resp))}):
            result = svc.generate_table_documentation(TABLE_DESC)

        assert result is not None
        assert svc.last_error is None

    def test_passes_api_key_from_env(self, monkeypatch):
        monkeypatch.setenv("LITELLM_API_KEY", "test-key")
        monkeypatch.setenv("LITELLM_API_BASE", "http://custom-base")
        svc = AIDocumentationService()
        mock_resp = self._make_mock_response(AI_RESPONSE)
        mock_completion = MagicMock(return_value=mock_resp)

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            svc.generate_table_documentation(TABLE_DESC)

        call_kwargs = mock_completion.call_args.kwargs
        assert call_kwargs.get("api_key") == "test-key"
        assert call_kwargs.get("api_base") == "http://custom-base"

    def test_does_not_pass_api_key_when_not_set(self, monkeypatch):
        monkeypatch.delenv("LITELLM_API_KEY", raising=False)
        monkeypatch.delenv("LITELLM_API_BASE", raising=False)
        svc = AIDocumentationService()
        mock_resp = self._make_mock_response(AI_RESPONSE)
        mock_completion = MagicMock(return_value=mock_resp)

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            svc.generate_table_documentation(TABLE_DESC)

        call_kwargs = mock_completion.call_args.kwargs
        assert "api_key" not in call_kwargs
        assert "api_base" not in call_kwargs


def _make_raw_response(text: str):
    mock_msg = MagicMock()
    mock_msg.content = text
    mock_choice = MagicMock()
    mock_choice.message = mock_msg
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]
    return mock_resp


class TestLLMJsonModeAndParsing:
    def test_json_mode_supported_env_key_registered(self):
        assert "LITELLM_JSON_MODE" in SUPPORTED_ENV_KEYS

    def test_json_mode_defaults_and_normalization(self, monkeypatch):
        monkeypatch.delenv("LITELLM_JSON_MODE", raising=False)
        assert LLMJsonClient().json_mode == "auto"

        for raw, expected in [
            ("on", "on"),
            ("TRUE", "on"),
            ("1", "on"),
            ("yes", "on"),
            ("off", "off"),
            ("False", "off"),
            ("0", "off"),
            ("no", "off"),
            ("AUTO", "auto"),
            ("invalid-value", "auto"),
        ]:
            monkeypatch.setenv("LITELLM_JSON_MODE", raw)
            assert LLMJsonClient().json_mode == expected

        monkeypatch.setenv("LITELLM_JSON_MODE", "off")
        assert LLMJsonClient(json_mode="on").json_mode == "on"
        assert AIDocumentationService(json_mode="off").json_mode == "off"

    def test_json_mode_off_omits_response_format(self, monkeypatch):
        monkeypatch.setenv("LITELLM_JSON_MODE", "off")
        client = LLMJsonClient(model_name="local-model")
        mock_completion = MagicMock(return_value=_make_raw_response('{"ok": true}'))

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            res = client.complete_json("sys", "usr", context_label="off-test")

        assert res == {"ok": True}
        assert "response_format" not in mock_completion.call_args.kwargs

    def test_json_mode_on_always_sends_response_format_and_does_not_fallback(self, monkeypatch):
        monkeypatch.setenv("LITELLM_JSON_MODE", "on")
        monkeypatch.setattr("irides_core.ai.ai_service.time.sleep", lambda *_: None)
        client = LLMJsonClient(model_name="strict-model")

        # 1) Unsupported param error in "on" mode does NOT fallback without response_format
        mock_completion = MagicMock(
            side_effect=RuntimeError("response_format json_object is not supported")
        )
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            res = client.complete_json("sys", "usr", context_label="on-err")

        assert res is None
        assert client.last_error is not None
        assert mock_completion.call_count == client.max_retries
        for call in mock_completion.call_args_list:
            assert call.kwargs.get("response_format") == {"type": "json_object"}

        # 2) Unparseable output in "on" mode does NOT retry without response_format
        mock_completion_bad = MagicMock(return_value=_make_raw_response("not json at all"))
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion_bad)}):
            res_bad = client.complete_json("sys", "usr", context_label="on-bad")

        assert res_bad is None
        assert mock_completion_bad.call_count == 1
        assert mock_completion_bad.call_args.kwargs.get("response_format") == {
            "type": "json_object"
        }

    def test_json_mode_auto_success_single_call(self, monkeypatch):
        monkeypatch.delenv("LITELLM_JSON_MODE", raising=False)
        client = LLMJsonClient(model_name="gpt-4o-mini")
        mock_completion = MagicMock(return_value=_make_raw_response('{"ok": true}'))

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            res = client.complete_json("sys", "usr", context_label="auto-ok")

        assert res == {"ok": True}
        assert mock_completion.call_count == 1
        assert mock_completion.call_args.kwargs.get("response_format") == {
            "type": "json_object"
        }

    def test_json_mode_auto_fallbacks_on_unsupported_error_and_remembers(self, monkeypatch):
        monkeypatch.delenv("LITELLM_JSON_MODE", raising=False)
        monkeypatch.setattr("irides_core.ai.ai_service.time.sleep", lambda *_: None)
        client = LLMJsonClient(model_name="ollama/llama3")

        def side_effect(**kwargs):
            if "response_format" in kwargs:
                raise RuntimeError("response_format json_object is not supported")
            return _make_raw_response('{"ok": true}')

        mock_completion = MagicMock(side_effect=side_effect)
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            res1 = client.complete_json("sys", "usr", context_label="auto-fallback-1")
            res2 = client.complete_json("sys", "usr", context_label="auto-fallback-2")

        assert res1 == {"ok": True}
        assert res2 == {"ok": True}
        assert mock_completion.call_count == 3
        assert mock_completion.call_args_list[0].kwargs.get("response_format") == {
            "type": "json_object"
        }
        assert "response_format" not in mock_completion.call_args_list[1].kwargs
        assert "response_format" not in mock_completion.call_args_list[2].kwargs

    def test_json_mode_auto_fallbacks_on_empty_or_non_json_and_remembers(self, monkeypatch):
        monkeypatch.delenv("LITELLM_JSON_MODE", raising=False)
        client = LLMJsonClient(model_name="custom-proxy-model")

        responses = [
            _make_raw_response(""),
            _make_raw_response('Here is the JSON:\n```json\n{"ok": "from-fallback"}\n```'),
            _make_raw_response('{"ok": "cached-skip"}'),
        ]
        mock_completion = MagicMock(side_effect=responses)
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            res1 = client.complete_json("sys", "usr", context_label="auto-empty-1")
            res2 = client.complete_json("sys", "usr", context_label="auto-empty-2")

        assert res1 == {"ok": "from-fallback"}
        assert res2 == {"ok": "cached-skip"}
        assert mock_completion.call_count == 3
        assert mock_completion.call_args_list[0].kwargs.get("response_format") == {
            "type": "json_object"
        }
        assert "response_format" not in mock_completion.call_args_list[1].kwargs
        assert "response_format" not in mock_completion.call_args_list[2].kwargs

    def test_json_mode_auto_does_not_downgrade_on_unrelated_error(self, monkeypatch):
        monkeypatch.delenv("LITELLM_JSON_MODE", raising=False)
        monkeypatch.setattr("irides_core.ai.ai_service.time.sleep", lambda *_: None)
        client = LLMJsonClient(model_name="gpt-4o-mini")
        mock_completion = MagicMock(side_effect=RuntimeError("API unavailable"))

        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
            res = client.complete_json("sys", "usr", context_label="auto-unrelated")

        assert res is None
        assert "API unavailable" in (client.last_error or "")
        assert mock_completion.call_count == client.max_retries
        for call in mock_completion.call_args_list:
            assert call.kwargs.get("response_format") == {"type": "json_object"}
        assert "gpt-4o-mini" not in client._json_mode_disabled_models

    def test_resilient_json_extraction_variants(self, monkeypatch):
        monkeypatch.setenv("LITELLM_JSON_MODE", "off")
        client = LLMJsonClient(model_name="reasoning-model")

        cases = [
            (
                'Sure, here is the output:\n```json\n{"summary": "fenced"}\n```\nHope that helps!',
                {"summary": "fenced"},
            ),
            (
                '<think>Let me analyze {some: brace} carefully.</think>\n{"summary": "after-think"}',
                {"summary": "after-think"},
            ),
            (
                'Note on {placeholder} before output: {"summary": "raw-decode", "count": 2} trailing text',
                {"summary": "raw-decode", "count": 2},
            ),
        ]

        for raw_text, expected in cases:
            mock_completion = MagicMock(return_value=_make_raw_response(raw_text))
            with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_completion)}):
                res = client.complete_json("sys", "usr", context_label="parse-variant")
            assert res == expected
            assert client.last_error is None

        mock_list_completion = MagicMock(return_value=_make_raw_response("[1, 2, 3]"))
        with patch.dict("sys.modules", {"litellm": MagicMock(completion=mock_list_completion)}):
            res_list = client.complete_json("sys", "usr", context_label="parse-list")
        assert res_list is None
        assert "Expected JSON object" in (client.last_error or "")
