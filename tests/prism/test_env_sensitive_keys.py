import os

import pytest

from irides_core.config import is_llm_sensitive_key
from irides_core.config import configurations as cfg


@pytest.mark.parametrize(
    "key",
    ["SSL_CERT_FILE", "SSL_KEYLOG_FILE", "DATABRICKS_HOST", "DATABRICKS_TOKEN", "WATSONX_URL", "WX_PROJECT_ID",
     "WML_ENDPOINT", "SOME_SERVICE_HOST", "OLLAMA_URL", "DB_TARGET_PROD_HOST", "litellm_model"],
)
def test_extended_llm_sensitive_keys(key):
    assert is_llm_sensitive_key(key)


@pytest.mark.parametrize("key", ["DB_TARGET_PROD_USER", "PRISM_AI_MAX_FILES", "HOSTNAME_X", "MY_OTHER_SETTING"])
def test_unrelated_keys_not_sensitive(key):
    assert not is_llm_sensitive_key(key)


def test_describe_keys_only_hidden_when_from_scanned_dotenv(tmp_path, monkeypatch):
    """DB_TARGET_*_HOST from the process env (or a .env outside the scan root) is never reported/hidden."""
    monkeypatch.setattr(cfg, "_cwd_dotenv_keys", {})
    monkeypatch.setattr(cfg, "_dotenv_loaded", False)
    monkeypatch.delenv("DB_TARGET_X_HOST", raising=False)
    monkeypatch.setenv("DB_TARGET_PROC_HOST", "h1")  # process env: untracked
    (tmp_path / ".env").write_text("DB_TARGET_X_HOST=h2\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cfg.load_cwd_dotenv()
    assert cfg.llm_keys_from_cwd_dotenv(tmp_path) == ["DB_TARGET_X_HOST"]
    assert cfg.llm_keys_from_cwd_dotenv(tmp_path / "elsewhere") == []
    assert os.environ["DB_TARGET_X_HOST"] == "h2"  # filter only reports names; nothing is removed globally
    os.environ.pop("DB_TARGET_X_HOST")


@pytest.mark.parametrize("key", ["GEMINI_API_KEY", "OPENROUTER_API_KEY", "HF_TOKEN", "MY_VENDOR_SECRET", "SIGNING_KEY", "MISTRAL_API_KEY"])
def test_provider_credentials_are_llm_sensitive(key):
    assert is_llm_sensitive_key(key)
    from irides_core.config import is_llm_credential_key

    assert is_llm_credential_key(key)


def _scan_with_env(tmp_path, monkeypatch, env_text, **opts):
    from unittest.mock import patch

    from irides_prism import PrismOptions, run_prism

    monkeypatch.setattr(cfg, "_cwd_dotenv_keys", {})
    monkeypatch.setattr(cfg, "_dotenv_loaded", False)
    for k in ("LITELLM_API_KEY", "LITELLM_API_BASE", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "SSL_FOO", "ANTHROPIC_API_KEY",
              "GOOGLE_API_KEY", "AZURE_API_KEY", "COHERE_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "TOGETHERAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".env").write_text(env_text, encoding="utf-8")
    (tmp_path / "app.py").write_text("import psycopg2\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with patch("litellm.completion", side_effect=AssertionError("must not call the LLM")):
        report = run_prism(PrismOptions(paths=["."], dry_run=True, **opts))
    for k in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "SSL_FOO"):
        os.environ.pop(k, None)
    return report


@pytest.mark.parametrize("key", ["GEMINI_API_KEY", "OPENROUTER_API_KEY"])
def test_untrusted_provider_key_in_tree_env_skips_ai_and_agent(tmp_path, monkeypatch, key):
    report = _scan_with_env(tmp_path, monkeypatch, f"{key}=abcdef\n", use_ai=True, agentic=True)
    res = report.targets[0]
    assert res.ai_status == "skipped_untrusted_config" and res.agent_status == "skipped_untrusted_config"
    assert key in " ".join(report.warnings) and "abcdef" not in " ".join(report.warnings)


def test_untrusted_non_credential_key_does_not_claim_untrusted_credentials(tmp_path, monkeypatch):
    report = _scan_with_env(tmp_path, monkeypatch, "SSL_FOO=1\n", use_ai=True)
    assert report.targets[0].ai_status == "skipped_no_api_key"
