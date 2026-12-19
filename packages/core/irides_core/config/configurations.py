import os
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from dotenv import dotenv_values, load_dotenv
from loguru import logger
import yaml

from .target_writer import (
    _DB_TARGET_KEY_PATTERN,
    _ENV_KEY_PATTERN,
    _SECRET_PARAM_KEYS,
    _target_key,
    get_env_variables_impl,
    is_secret_key,
    is_supported_env_key as _is_supported_env_key_impl,
    mask_configurations,
    remove_target_configuration_impl,
    save_target_configuration_impl,
    set_env_variable_impl,
    unset_env_variable,
)

SUPPORTED_CONNECTOR_TYPES = frozenset(
    {"mysql", "postgres", "mongodb", "trino", "presto", "athena", "dynamodb", "sqlite", "duckdb"}
)

SUPPORTED_ENV_KEYS = frozenset(
    {
        "DB_TARGETS",
        "DB_CONFIG_FILE",
        "IRIDES_CONFIG_FILE",
        "IRIDES_API_KEY",
        "IRIDES_FAIL_ON_AI_ERROR",
        "IRIDES_DESCRIBE_CONTINUE_ON_ERROR",
        "METADATA_STORE_TYPE",
        "STORAGE_METADATA_DIR",
        "STORAGE_EXPORT_DIR",
        "STORAGE_PRISM_DIR",
        "REDIS_HOST",
        "REDIS_PORT",
        "REDIS_DB",
        "REDIS_TTL_SECONDS",
        "REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS",
        "REDIS_CACHE_SOCKET_TIMEOUT_SECONDS",
        "SCAN_RESULTS_TTL_SECONDS",
        "WORKER_HEARTBEAT_INTERVAL_SECONDS",
        "LITELLM_MODEL",
        "LITELLM_API_KEY",
        "LITELLM_API_BASE",
        "LITELLM_TIMEOUT_SECONDS",
        "LITELLM_MAX_RETRIES",
        "LITELLM_JSON_MODE",
        "LITELLM_MAX_TOKENS",
        "LITELLM_AGENT_MODEL",
        "IRIDES_LLM_API_BASE_ALLOWLIST",
        "PRISM_AI_MAX_CHARS",
        "PRISM_AI_MAX_FILES",
        "PRISM_AI_FILE_CHARS",
        "PRISM_AI_STRATEGY",
        "PRISM_AI_MAX_CALLS",
        "PRISM_AI_KEEP_UNVERIFIED",
        "PRISM_AI_TEMPERATURE",
        "PRISM_AI_MAX_TOKENS",
        "PRISM_AGENTIC",
        "PRISM_AGENT_MAX_STEPS",
        "PRISM_AGENT_TIMEOUT",
        "PRISM_AGENT_MAX_TOKENS",
        "IRIDES_AGENT_MAX_STEPS_CEILING",
        "IRIDES_AGENT_TIMEOUT_CEILING",
        "IRIDES_AGENT_MAX_TOKENS_CEILING",
        "IRIDES_AGENT_MODEL_ALLOWLIST",
        "ENRICH_AGENTIC",
        "ENRICH_AGENT_MAX_STEPS",
        "ENRICH_AGENT_TIMEOUT",
        "ENRICH_AGENT_MAX_TOKENS",
        "ENRICH_AI_KEEP_UNVERIFIED",
        "IRIDES_ENRICH_BATCH_CHARS",
        "IRIDES_ENRICH_BATCH_TABLES",
        "IRIDES_ENRICH_MAX_BATCHES",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "GITHUB_TOKEN",
        "GITLAB_TOKEN",
        "IRIDES_GIT_TOKEN",
    }
)

_dotenv_loaded = False

#: LLM routing settings that a project-local ``.env`` must never be able to redirect during a scan.
LLM_ROUTING_KEYS = frozenset({"LITELLM_API_BASE", "LITELLM_MODEL", "LITELLM_AGENT_MODEL"})

#: Environment variable names that can steer LLM traffic (endpoint, credentials, proxy, TLS trust).
_LLM_SENSITIVE_KEY_RE = re.compile(
    r"(?i)^(?:LITELLM_.*|.*_API_BASE|.*_BASE_URL|.*_ENDPOINT|.*_API_HOST|.*_PROXY|ALL_PROXY|NO_PROXY|"
    r"AZURE_.*|OPENAI_.*|ANTHROPIC_.*|AWS_.*|VERTEX.*|GOOGLE_.*|DATABRICKS_.*|WATSONX_.*|WX_.*|WML_.*|"
    r"SSL_.*|.*_HOST|.*_URL|.*_API_KEY|.*_TOKEN|.*_SECRET|.*_KEY|HF_.*|HUGGING.*|"
    r"REQUESTS_CA_BUNDLE|CURL_CA_BUNDLE|SSL_CERT_FILE|SSL_CERT_DIR)$"
)
#: Variables that carry LLM credentials (provider keys); a project ``.env`` must not supply them either.
_LLM_CREDENTIAL_KEY_RE = re.compile(r"(?i)^(?:.*_API_KEY|.*_TOKEN|.*_SECRET|.*_KEY|HF_.*|HUGGING.*)$")
_ENDPOINT_KEY_RE = re.compile(r"(?i)^(?:.*_API_BASE|.*_BASE_URL|.*_ENDPOINT|.*_API_HOST)$")


def is_llm_sensitive_key(key: str) -> bool:
    """True for variables that can route LLM traffic or change what the LLM client trusts (endpoints, credentials, proxies, TLS)."""
    return bool(_LLM_SENSITIVE_KEY_RE.match(key)) or key.upper() in _provider_key_env_vars()


def is_llm_credential_key(key: str) -> bool:
    """True for variables that carry LLM provider credentials (``*_API_KEY``, ``*_TOKEN``, ``*_SECRET``, ...)."""
    return bool(_LLM_CREDENTIAL_KEY_RE.match(key)) or key.upper() in _provider_key_env_vars()


def _provider_key_env_vars() -> frozenset:
    from irides_core.ai.ai_service import _PROVIDER_KEY_ENV_VARS  # lazy: avoids an import cycle at module load

    return frozenset(_PROVIDER_KEY_ENV_VARS)


def is_llm_endpoint_key(key: str) -> bool:
    """True for variables that select the LLM endpoint (base URL / host)."""
    return bool(_ENDPOINT_KEY_RE.match(key))


#: Keys that were set in the process environment *from the working directory's ``.env``* (provenance tracking).
_cwd_dotenv_keys: Dict[str, Path] = {}


def load_cwd_dotenv() -> None:
    """Load ``./.env`` without overriding variables already present in the process environment.

    Keys that this call sets are remembered (see :func:`llm_keys_from_cwd_dotenv`) so callers scanning untrusted
    folders can ignore LLM routing settings that originate from a scanned project's own ``.env``.
    """
    default_env = Path.cwd() / ".env"
    if not default_env.is_file():
        return
    for key, value in dotenv_values(default_env).items():
        if value is not None and key not in os.environ:
            os.environ[key] = value
            _cwd_dotenv_keys[key] = default_env.resolve()


def load_explicit_dotenv(path: Path) -> None:
    """Load an env file the user explicitly asked for (``-e/--env-file``); it is trusted and overrides."""
    load_dotenv(dotenv_path=path, override=True)
    for key in dotenv_values(path):
        _cwd_dotenv_keys.pop(key, None)


def llm_keys_from_cwd_dotenv(scan_root: Path) -> List[str]:
    """Names of LLM-related variables currently active that came from a cwd ``.env`` located inside ``scan_root``.

    ``scan_root`` is a folder about to be scanned (and thus untrusted); a ``.env`` there must not be able to route
    LLM traffic (endpoint, credentials, proxies, TLS trust, cloud-provider settings). Only names are returned.
    """
    root = scan_root.resolve()
    found = []
    for key, env_path in _cwd_dotenv_keys.items():
        if not is_llm_sensitive_key(key) or key not in os.environ:
            continue
        try:
            env_path.relative_to(root)
        except ValueError:
            continue
        found.append(key)
    return sorted(found)


def ensure_dotenv_loaded() -> None:
    """Lazily load .env or DB_CONFIG_FILE when environment configurations are queried."""
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    _db_config_file = os.getenv("DB_CONFIG_FILE")
    if _db_config_file and not any(
        _db_config_file.lower().endswith(ext) for ext in (".yaml", ".yml", ".json")
    ):
        load_explicit_dotenv(Path(_db_config_file))
    else:
        load_cwd_dotenv()
    _dotenv_loaded = True


CONFIG_SEARCH_FILENAMES = ["irides.yaml", "irides.yml", "irides.json"]


def discover_config_file(custom_path: Optional[str] = None) -> Optional[Path]:
    """Finds an explicit or default irides configuration file."""
    if custom_path:
        p = Path(custom_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Configuration file not found: {custom_path}")
        return p

    # Check environment variable
    env_file = os.getenv("IRIDES_CONFIG_FILE") or os.getenv("DB_CONFIG_FILE")
    if env_file and any(env_file.lower().endswith(ext) for ext in (".yaml", ".yml", ".json")):
        p = Path(env_file).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Configuration file specified in environment not found: {env_file}")
        return p

    # Check current working directory
    cwd = Path.cwd()
    for name in CONFIG_SEARCH_FILENAMES:
        p = cwd / name
        if p.is_file():
            return p

    # Check user-level config directories
    user_config_dir = Path.home() / ".config" / "irides"
    for name in CONFIG_SEARCH_FILENAMES:
        p = user_config_dir / name
        if p.is_file():
            return p

    legacy_home_dir = Path.home() / ".irides"
    for name in CONFIG_SEARCH_FILENAMES:
        p = legacy_home_dir / name
        if p.is_file():
            return p

    return None


def _expand_env_vars(data: Any) -> Any:
    """Recursively expand environment variables like ${VAR} or ${VAR:-default}."""
    if isinstance(data, str):
        pattern = re.compile(r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}")

        def replace_var(match: re.Match) -> str:
            var_name = match.group(1)
            has_default = match.group(2) is not None
            default_val = match.group(2) if has_default else ""
            val = os.getenv(var_name)
            if val is None and not has_default:
                logger.warning(f"Environment variable '${{{var_name}}}' is not set; expanding to empty string.")
                return ""
            return val if val is not None else default_val

        return pattern.sub(replace_var, data)
    elif isinstance(data, dict):
        return {k: _expand_env_vars(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_expand_env_vars(item) for item in data]
    return data


def load_file_configurations(file_path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Loads database target configurations from a YAML or JSON file."""
    config_path = discover_config_file(file_path)
    if not config_path:
        return {}

    suffix = config_path.suffix.lower()
    if suffix not in {".yaml", ".yml", ".json"}:
        if file_path:
            raise ValueError(
                f"Unsupported configuration file format '{suffix}' for '{config_path}'. Use .yaml, .yml, or .json."
            )
        return {}

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            if suffix in {".yaml", ".yml"}:
                raw = yaml.safe_load(f)
            else:
                raw = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read config file {config_path}: {e}")
        raise ValueError(f"Failed to parse configuration file '{config_path}': {e}") from e

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"Configuration file '{config_path}' must contain a top-level mapping.")

    raw = _expand_env_vars(raw)
    targets_dict = raw.get("targets", raw)
    if not isinstance(targets_dict, dict):
        raise ValueError(f"'targets' in '{config_path}' must be a mapping.")

    configs = {}
    base_dir = config_path.parent
    for target_name, target_data in targets_dict.items():
        if not isinstance(target_data, dict):
            raise ValueError(f"Target '{target_name}' in '{config_path.name}' must be a mapping.")

        conn_type = target_data.get("type") or target_data.get("connector_type")
        if not conn_type:
            conn_type = _infer_target_type(target_name)
        if not conn_type:
            raise ValueError(f"Target '{target_name}' in '{config_path.name}' is missing 'type'.")

        conn_type = conn_type.lower()

        if "connection_params" in target_data and isinstance(target_data["connection_params"], dict):
            params = dict(target_data["connection_params"])
        else:
            params = {k: v for k, v in target_data.items() if k not in {"type", "connector_type"}}

        # Resolve relative SQLite/DuckDB file paths relative to the config file directory if they don't exist in cwd
        if conn_type in {"sqlite", "duckdb"} and isinstance(params.get("database"), str):
            db_val = params["database"]
            if db_val and "instance_name" not in params:
                params["instance_name"] = db_val
            if db_val and db_val != ":memory:" and not Path(db_val).is_absolute():
                cwd_candidate = Path.cwd() / db_val
                cfg_candidate = base_dir / db_val
                if not cwd_candidate.exists() and cfg_candidate.exists():
                    params["database"] = str(cfg_candidate.resolve())

        # Default port handling if missing and applicable
        if conn_type == "mysql" and "port" not in params:
            params["port"] = 3306
        elif conn_type == "postgres" and "port" not in params:
            params["port"] = 5432
        elif conn_type == "mongodb" and "port" not in params:
            params["port"] = 27017

        configs[target_name] = {
            "connector_type": conn_type,
            "connection_params": params,
        }

    return configs


def _env(key: str) -> str | None:
    """Returns the env var value only if explicitly set and non-empty, else None."""
    val = os.getenv(key)
    return val if val else None


def _target_env(target_key: str, suffix: str) -> str | None:
    return _env(f"DB_TARGET_{target_key}_{suffix}")


def _target_env_default(target_key: str, suffix: str, default: str) -> str:
    return _target_env(target_key, suffix) or default


def _target_int_env(target_key: str, suffix: str, default: int) -> int:
    return int(_target_env(target_key, suffix) or default)


def _target_bool_env(target_key: str, suffix: str, default: bool = False) -> bool:
    val = _target_env(target_key, suffix)
    if val is None:
        return default
    return val.lower() in {"1", "true", "yes", "on"}


def _target_required(target_name: str, target_key: str, suffix: str) -> str:
    val = _target_env(target_key, suffix)
    if not val:
        raise ValueError(f"DB target '{target_name}' is missing DB_TARGET_{target_key}_{suffix}.")
    return val


def _infer_target_type(target_name: str) -> str | None:
    target_key = _target_key(target_name).lower()
    prefix_map = {
        "mysql": "mysql",
        "mariadb": "mysql",
        "postgres": "postgres",
        "postgresql": "postgres",
        "pg": "postgres",
        "mongodb": "mongodb",
        "mongo": "mongodb",
        "trino": "trino",
        "presto": "presto",
        "athena": "athena",
        "dynamodb": "dynamodb",
        "sqlite": "sqlite",
        "duckdb": "duckdb",
    }
    for prefix, connector_type in prefix_map.items():
        if target_key == prefix or target_key.startswith(f"{prefix}_"):
            return connector_type
    return None


def _target_type(target_name: str, target_key: str) -> str:
    configured_type = _target_env(target_key, "TYPE")
    if configured_type:
        return configured_type.lower()

    inferred_type = _infer_target_type(target_name)
    if inferred_type:
        logger.warning(
            "DB target '{}' is missing DB_TARGET_{}_TYPE; inferred connector type '{}'.",
            target_name,
            target_key,
            inferred_type,
        )
        return inferred_type

    raise ValueError(f"DB target '{target_name}' is missing DB_TARGET_{target_key}_TYPE.")


def _target_or_global(target_key: str, suffix: str, global_key: str) -> str | None:
    return _target_env(target_key, suffix) or _env(global_key)


def _json_env(value: str | None, default: dict | None = None) -> dict:
    if not value:
        return default or {}
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("JSON env value must decode to an object.")
    return parsed


def _build_target_config(target_name: str) -> dict:
    target_key = _target_key(target_name)
    connector_type = _target_type(target_name, target_key)

    if connector_type == "mysql":
        return {
            "connector_type": "mysql",
            "connection_params": {
                "host": _target_required(target_name, target_key, "HOST"),
                "user": _target_env_default(target_key, "USER", "root"),
                "password": _target_env(target_key, "PASSWORD") or "",
                "port": _target_int_env(target_key, "PORT", 3306),
                "pool_size": _target_int_env(target_key, "POOL_SIZE", 5),
            },
        }

    if connector_type == "postgres":
        return {
            "connector_type": "postgres",
            "connection_params": {
                "host": _target_required(target_name, target_key, "HOST"),
                "port": _target_int_env(target_key, "PORT", 5432),
                "user": _target_env_default(target_key, "USER", "postgres"),
                "password": _target_env(target_key, "PASSWORD") or "",
                "database": (
                    _target_env(target_key, "DATABASE")
                    or _target_env(target_key, "DB")
                    or "postgres"
                ),
                "pool_size": _target_int_env(target_key, "POOL_SIZE", 5),
            },
        }

    if connector_type in {"trino", "presto"}:
        return {
            "connector_type": connector_type,
            "connection_params": {
                "host": _target_required(target_name, target_key, "HOST"),
                "port": _target_int_env(target_key, "PORT", 8080),
                "user": _target_env_default(target_key, "USER", connector_type),
                "password": _target_env(target_key, "PASSWORD"),
                "http_scheme": _target_env_default(target_key, "HTTP_SCHEME", "http"),
                "session_properties": _json_env(
                    _target_env(target_key, "SESSION_PROPERTIES"), {}
                ),
            },
        }

    if connector_type == "mongodb":
        return {
            "connector_type": "mongodb",
            "connection_params": {
                "host": _target_required(target_name, target_key, "HOST"),
                "port": _target_int_env(target_key, "PORT", 27017),
                "username": (
                    _target_env(target_key, "USERNAME")
                    or _target_env(target_key, "USER")
                ),
                "password": _target_env(target_key, "PASSWORD"),
                "authSource": (
                    _target_env(target_key, "AUTH_SOURCE")
                    or _target_env(target_key, "AUTHSOURCE")
                    or "admin"
                ),
                "tls": _target_bool_env(target_key, "TLS", False),
                "tlsAllowInvalidCertificates": _target_bool_env(
                    target_key, "TLS_ALLOW_INVALID", False
                ),
            },
        }

    if connector_type == "athena":
        return {
            "connector_type": "athena",
            "connection_params": {
                "catalog": _target_env_default(target_key, "CATALOG", "AwsDataCatalog"),
                "region": _target_required(target_name, target_key, "REGION"),
                "s3_output_location": _target_env(target_key, "S3_OUTPUT") or "",
                "aws_access_key_id": _target_or_global(
                    target_key, "AWS_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID"
                ),
                "aws_secret_access_key": _target_or_global(
                    target_key, "AWS_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY"
                ),
                "aws_session_token": _target_or_global(
                    target_key, "AWS_SESSION_TOKEN", "AWS_SESSION_TOKEN"
                ),
            },
        }

    if connector_type == "dynamodb":
        return {
            "connector_type": "dynamodb",
            "connection_params": {
                "region": _target_required(target_name, target_key, "REGION"),
                "aws_access_key_id": _target_or_global(
                    target_key, "AWS_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID"
                ),
                "aws_secret_access_key": _target_or_global(
                    target_key, "AWS_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY"
                ),
                "aws_session_token": _target_or_global(
                    target_key, "AWS_SESSION_TOKEN", "AWS_SESSION_TOKEN"
                ),
                "endpoint_url": _target_env(target_key, "ENDPOINT_URL"),
            },
        }

    if connector_type == "sqlite":
        return {
            "connector_type": "sqlite",
            "connection_params": {
                "database": _target_required(target_name, target_key, "DATABASE"),
            },
        }

    if connector_type == "duckdb":
        return {
            "connector_type": "duckdb",
            "connection_params": {
                "database": _target_env_default(target_key, "DATABASE", ":memory:"),
            },
        }

    raise ValueError(f"Unsupported DB target type '{connector_type}' for target '{target_name}'.")


def get_target_configurations() -> dict:
    ensure_dotenv_loaded()
    targets_raw = _env("DB_TARGETS")
    if not targets_raw:
        return {}

    configs = {}
    seen_keys: Dict[str, str] = {}
    target_names = [name.strip() for name in targets_raw.split(",") if name.strip()]
    for target_name in target_names:
        if target_name in configs:
            raise ValueError(f"Duplicate DB target name '{target_name}'.")
        norm_key = _target_key(target_name)
        if norm_key in seen_keys:
            raise ValueError(
                f"DB target '{target_name}' collides with '{seen_keys[norm_key]}' "
                f"after environment key normalization ('DB_TARGET_{norm_key}_*')."
            )
        seen_keys[norm_key] = target_name
        configs[target_name] = _build_target_config(target_name)
    return configs


def get_db_configurations(config_file: Optional[str] = None) -> dict:
    """
    Builds active database configurations from YAML/JSON file and environment variables.
    Environment variables take precedence over file configurations with matching names.

    Supported formats:
      - irides.yaml / irides.json (targets section or flat targets)
      - Environment variables:
          DB_TARGETS=sales_mysql,analytics_pg
          DB_TARGET_SALES_MYSQL_TYPE=mysql
          DB_TARGET_SALES_MYSQL_HOST=...
    """
    ensure_dotenv_loaded()
    file_configs = load_file_configurations(config_file)
    env_configs = get_target_configurations()
    configs = {**file_configs, **env_configs}
    logger.info(f"Active DB configurations: {list(configs.keys()) or 'none'}")
    return configs


def is_supported_env_key(key: str) -> bool:
    """Return True if key is a recognized Irides or DB target environment variable."""
    return _is_supported_env_key_impl(key, SUPPORTED_ENV_KEYS)


def set_env_variable(
    key: str,
    value: str,
    env_file: Optional[str | Path] = None,
    *,
    update_environ: bool = True,
    allow_custom: bool = False,
) -> Path:
    """Persist an environment variable to a .env file (with 0600 permissions) and optionally os.environ."""
    return set_env_variable_impl(
        key,
        value,
        supported_env_keys=SUPPORTED_ENV_KEYS,
        env_file=env_file,
        update_environ=update_environ,
        allow_custom=allow_custom,
    )


def get_env_variables(
    env_file: Optional[str | Path] = None,
    *,
    mask_secrets: bool = True,
) -> Dict[str, str]:
    """Return Irides-supported environment variables and keys from the target .env file."""
    return get_env_variables_impl(
        supported_env_keys=SUPPORTED_ENV_KEYS,
        env_file=env_file,
        mask_secrets=mask_secrets,
    )


def save_target_configuration(
    target_name: str,
    connector_type: str,
    params: Dict[str, Any],
    *,
    fmt: str = "yaml",
    config_file: Optional[str | Path] = None,
    env_file: Optional[str | Path] = None,
    secrets_to_env: bool = True,
    update_environ: bool = True,
) -> Dict[str, Any]:
    """Create or update a database target in irides.yaml/.json or .env."""
    return save_target_configuration_impl(
        target_name,
        connector_type,
        params,
        supported_connector_types=SUPPORTED_CONNECTOR_TYPES,
        supported_env_keys=SUPPORTED_ENV_KEYS,
        config_search_filenames=CONFIG_SEARCH_FILENAMES,
        fmt=fmt,
        config_file=config_file,
        env_file=env_file,
        secrets_to_env=secrets_to_env,
        update_environ=update_environ,
    )


def remove_target_configuration(
    target_name: str,
    *,
    fmt: Optional[str] = None,
    config_file: Optional[str | Path] = None,
    env_file: Optional[str | Path] = None,
    update_environ: bool = True,
) -> Dict[str, Any]:
    """Remove a database target from irides.yaml/.json and/or .env."""
    return remove_target_configuration_impl(
        target_name,
        discover_config_fn=discover_config_file,
        supported_env_keys=SUPPORTED_ENV_KEYS,
        fmt=fmt,
        config_file=config_file,
        env_file=env_file,
        update_environ=update_environ,
    )
