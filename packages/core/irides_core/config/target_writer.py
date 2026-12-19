"""Persistence, mutation, validation, and secret masking for Irides target configurations and `.env` files."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional

from dotenv import dotenv_values, set_key, unset_key
import yaml

_ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DB_TARGET_KEY_PATTERN = re.compile(r"^DB_TARGET_[A-Z0-9_]+$")

_SECRET_PARAM_KEYS = {
    "password": "PASSWORD",
    "aws_secret_access_key": "AWS_SECRET_ACCESS_KEY",
    "aws_session_token": "AWS_SESSION_TOKEN",
}

_PARAM_TO_ENV_SUFFIX = {
    "host": "HOST",
    "port": "PORT",
    "user": "USER",
    "username": "USERNAME",
    "password": "PASSWORD",
    "database": "DATABASE",
    "db": "DB",
    "pool_size": "POOL_SIZE",
    "region": "REGION",
    "catalog": "CATALOG",
    "s3_output": "S3_OUTPUT",
    "s3_output_location": "S3_OUTPUT",
    "endpoint_url": "ENDPOINT_URL",
    "authSource": "AUTH_SOURCE",
    "auth_source": "AUTH_SOURCE",
    "tls": "TLS",
    "tlsAllowInvalidCertificates": "TLS_ALLOW_INVALID",
    "tls_allow_invalid": "TLS_ALLOW_INVALID",
    "http_scheme": "HTTP_SCHEME",
    "session_properties": "SESSION_PROPERTIES",
    "aws_access_key_id": "AWS_ACCESS_KEY_ID",
    "aws_secret_access_key": "AWS_SECRET_ACCESS_KEY",
    "aws_session_token": "AWS_SESSION_TOKEN",
}


def _target_key(target_name: str) -> str:
    """Convert a target name into its DB_TARGET_<KEY> env segment."""
    return re.sub(r"[^A-Za-z0-9]", "_", target_name).upper()


def is_supported_env_key(key: str, supported_env_keys: FrozenSet[str]) -> bool:
    """Return True if key is a recognized Irides or DB target environment variable."""
    return key in supported_env_keys or bool(_DB_TARGET_KEY_PATTERN.match(key))


def is_secret_key(key: str) -> bool:
    """Return True if key appears to hold a password, secret, token, or API key."""
    upper = key.upper()
    return any(token in upper for token in ("PASSWORD", "SECRET", "TOKEN", "API_KEY"))


def _resolve_env_path(env_file: Optional[str | Path] = None) -> Path:
    return Path(env_file).expanduser().resolve() if env_file else (Path.cwd() / ".env")


def _ensure_private_env_file(env_path: Path) -> None:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    if not env_path.exists():
        env_path.touch()
    try:
        env_path.chmod(0o600)
    except OSError:
        pass


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_path = Path(tmp.name)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def set_env_variable_impl(
    key: str,
    value: str,
    *,
    supported_env_keys: FrozenSet[str],
    env_file: Optional[str | Path] = None,
    update_environ: bool = True,
    allow_custom: bool = False,
) -> Path:
    """Persist an environment variable to a .env file (with 0600 permissions) and optionally os.environ."""
    if not _ENV_KEY_PATTERN.match(key):
        raise ValueError(f"Invalid environment variable name '{key}'.")
    if not allow_custom and not is_supported_env_key(key, supported_env_keys):
        raise ValueError(
            f"Unsupported Irides environment variable '{key}'. "
            "Pass allow_custom=True (or --allow-custom) to set custom variables."
        )
    env_path = _resolve_env_path(env_file)
    _ensure_private_env_file(env_path)
    set_key(str(env_path), key, str(value), quote_mode="auto")
    _ensure_private_env_file(env_path)
    if update_environ:
        os.environ[key] = str(value)
    return env_path


def unset_env_variable(
    key: str,
    env_file: Optional[str | Path] = None,
    *,
    update_environ: bool = True,
) -> Path:
    """Remove an environment variable from a .env file and optionally os.environ."""
    if not _ENV_KEY_PATTERN.match(key):
        raise ValueError(f"Invalid environment variable name '{key}'.")
    env_path = _resolve_env_path(env_file)
    if env_path.is_file():
        unset_key(str(env_path), key)
        _ensure_private_env_file(env_path)
    if update_environ:
        os.environ.pop(key, None)
    return env_path


def get_env_variables_impl(
    *,
    supported_env_keys: FrozenSet[str],
    env_file: Optional[str | Path] = None,
    mask_secrets: bool = True,
) -> Dict[str, str]:
    """Return Irides-supported environment variables and keys from the target .env file."""
    env_path = _resolve_env_path(env_file)
    file_vals = dotenv_values(env_path) if env_path.is_file() else {}
    merged: Dict[str, str] = {
        k: v for k, v in os.environ.items() if is_supported_env_key(k, supported_env_keys)
    }
    for k, v in file_vals.items():
        if v is not None:
            merged[k] = os.environ.get(k, v)

    result: Dict[str, str] = {}
    for k in sorted(merged.keys()):
        val = merged[k]
        if mask_secrets and is_secret_key(k) and val != "":
            result[k] = "***"
        else:
            result[k] = val
    return result


def _validate_target_params(
    target_name: str,
    connector_type: str,
    params: Dict[str, Any],
    supported_connector_types: FrozenSet[str],
) -> Dict[str, Any]:
    if connector_type not in supported_connector_types:
        raise ValueError(
            f"Unsupported DB target type '{connector_type}' for target '{target_name}'."
        )
    clean_params = {k: v for k, v in params.items() if v is not None and v != ""}
    if connector_type in {"mysql", "postgres", "mongodb", "trino", "presto"}:
        if "host" not in clean_params:
            raise ValueError(
                f"DB target '{target_name}' ({connector_type}) requires parameter 'host'."
            )
    elif connector_type in {"athena", "dynamodb"}:
        if "region" not in clean_params:
            raise ValueError(
                f"DB target '{target_name}' ({connector_type}) requires parameter 'region'."
            )
    elif connector_type == "sqlite":
        if "database" not in clean_params:
            raise ValueError(
                f"DB target '{target_name}' (sqlite) requires parameter 'database'."
            )
    elif connector_type == "duckdb":
        clean_params.setdefault("database", ":memory:")

    if "port" in clean_params:
        clean_params["port"] = int(clean_params["port"])
    if "pool_size" in clean_params:
        clean_params["pool_size"] = int(clean_params["pool_size"])
    return clean_params


def _resolve_writable_config_path(
    config_file: Optional[str | Path], fmt: str, config_search_filenames: List[str]
) -> Path:
    if config_file:
        return Path(config_file).expanduser().resolve()
    cwd = Path.cwd()
    for name in config_search_filenames:
        candidate = cwd / name
        if candidate.is_file():
            return candidate
    return cwd / ("irides.json" if fmt == "json" else "irides.yaml")


def _load_raw_config_doc(cfg_path: Path) -> Dict[str, Any]:
    if not cfg_path.is_file():
        return {"targets": {}}
    suffix = cfg_path.suffix.lower()
    with open(cfg_path, "r", encoding="utf-8") as f:
        if suffix == ".json":
            raw = json.load(f)
        elif suffix in {".yaml", ".yml"}:
            raw = yaml.safe_load(f)
        else:
            raise ValueError(
                f"Unsupported configuration file format '{suffix}' for '{cfg_path}'. Use .yaml, .yml, or .json."
            )
    if raw is None:
        return {"targets": {}}
    if not isinstance(raw, dict):
        raise ValueError(f"Configuration file '{cfg_path}' must contain a top-level mapping.")
    if "targets" in raw:
        if not isinstance(raw["targets"], dict):
            raise ValueError(f"'targets' in '{cfg_path}' must be a mapping.")
        return raw
    return {"targets": dict(raw)}


def _dump_raw_config_doc(cfg_path: Path, data: Dict[str, Any]) -> None:
    if cfg_path.suffix.lower() == ".json":
        content = json.dumps(data, indent=2) + "\n"
    else:
        content = yaml.safe_dump(data, sort_keys=False)
    _atomic_write_text(cfg_path, content)


def save_target_configuration_impl(
    target_name: str,
    connector_type: str,
    params: Dict[str, Any],
    *,
    supported_connector_types: FrozenSet[str],
    supported_env_keys: FrozenSet[str],
    config_search_filenames: List[str],
    fmt: str = "yaml",
    config_file: Optional[str | Path] = None,
    env_file: Optional[str | Path] = None,
    secrets_to_env: bool = True,
    update_environ: bool = True,
) -> Dict[str, Any]:
    """Create or update a database target in irides.yaml/.json or .env."""
    if not isinstance(target_name, str) or not target_name.strip() or "," in target_name:
        raise ValueError(
            "Target name must be a non-empty string without commas."
        )
    norm_type = connector_type.strip().lower()
    norm_fmt = fmt.strip().lower()
    if norm_fmt not in {"yaml", "json", "env"}:
        raise ValueError(f"Unsupported format '{fmt}'. Expected 'yaml', 'json', or 'env'.")

    clean_params = _validate_target_params(
        target_name, norm_type, params, supported_connector_types
    )
    env_path = _resolve_env_path(env_file)
    target_key = _target_key(target_name)
    written_env_keys: List[str] = []

    if norm_fmt == "env":
        existing_raw = (
            dotenv_values(env_path).get("DB_TARGETS") if env_path.is_file() else None
        ) or os.getenv("DB_TARGETS", "")
        existing_targets = [t.strip() for t in existing_raw.split(",") if t.strip()]
        for other in existing_targets:
            if other != target_name and _target_key(other) == target_key:
                raise ValueError(
                    f"DB target '{target_name}' collides with '{other}' "
                    f"after environment key normalization ('DB_TARGET_{target_key}_*')."
                )
        if target_name not in existing_targets:
            existing_targets.append(target_name)

        set_env_variable_impl(
            "DB_TARGETS",
            ",".join(existing_targets),
            supported_env_keys=supported_env_keys,
            env_file=env_path,
            update_environ=update_environ,
        )
        written_env_keys.append("DB_TARGETS")

        type_var = f"DB_TARGET_{target_key}_TYPE"
        set_env_variable_impl(
            type_var,
            norm_type,
            supported_env_keys=supported_env_keys,
            env_file=env_path,
            update_environ=update_environ,
        )
        written_env_keys.append(type_var)

        for k, v in clean_params.items():
            suffix = _PARAM_TO_ENV_SUFFIX.get(k, _target_key(k))
            env_var = f"DB_TARGET_{target_key}_{suffix}"
            if isinstance(v, dict):
                str_val = json.dumps(v)
            elif v is True:
                str_val = "true"
            elif v is False:
                str_val = "false"
            else:
                str_val = str(v)
            set_env_variable_impl(
                env_var,
                str_val,
                supported_env_keys=supported_env_keys,
                env_file=env_path,
                update_environ=update_environ,
            )
            written_env_keys.append(env_var)

        return {
            "status": "saved",
            "target": target_name,
            "format": "env",
            "config_file": None,
            "env_file": str(env_path),
            "env_keys": written_env_keys,
        }

    cfg_path = _resolve_writable_config_path(config_file, norm_fmt, config_search_filenames)
    data = _load_raw_config_doc(cfg_path)

    entry: Dict[str, Any] = {"type": norm_type}
    for k, v in clean_params.items():
        if (
            secrets_to_env
            and k in _SECRET_PARAM_KEYS
            and isinstance(v, str)
            and not (v.startswith("${") and v.endswith("}"))
        ):
            env_var = f"DB_TARGET_{target_key}_{_SECRET_PARAM_KEYS[k]}"
            set_env_variable_impl(
                env_var,
                v,
                supported_env_keys=supported_env_keys,
                env_file=env_path,
                update_environ=update_environ,
            )
            written_env_keys.append(env_var)
            entry[k] = f"${{{env_var}}}"
        else:
            entry[k] = v

    data["targets"][target_name] = entry
    _dump_raw_config_doc(cfg_path, data)
    actual_fmt = "json" if cfg_path.suffix.lower() == ".json" else "yaml"
    return {
        "status": "saved",
        "target": target_name,
        "format": actual_fmt,
        "config_file": str(cfg_path),
        "env_file": str(env_path) if written_env_keys else None,
        "env_keys": written_env_keys,
    }


def remove_target_configuration_impl(
    target_name: str,
    *,
    discover_config_fn: Callable[[Optional[str]], Optional[Path]],
    supported_env_keys: FrozenSet[str],
    fmt: Optional[str] = None,
    config_file: Optional[str | Path] = None,
    env_file: Optional[str | Path] = None,
    update_environ: bool = True,
) -> Dict[str, Any]:
    """Remove a database target from irides.yaml/.json and/or .env."""
    if fmt is not None:
        norm_fmt = fmt.strip().lower()
        if norm_fmt not in {"yaml", "json", "env"}:
            raise ValueError(f"Unsupported format '{fmt}'. Expected 'yaml', 'json', or 'env'.")
    else:
        norm_fmt = None

    removed_from: List[str] = []

    if norm_fmt in (None, "yaml", "json"):
        cfg_path = discover_config_fn(str(config_file) if config_file else None)
        if cfg_path and cfg_path.is_file():
            data = _load_raw_config_doc(cfg_path)
            if target_name in data["targets"]:
                del data["targets"][target_name]
                _dump_raw_config_doc(cfg_path, data)
                removed_from.append(str(cfg_path))

    if norm_fmt in (None, "env"):
        env_path = _resolve_env_path(env_file)
        target_key = _target_key(target_name)
        prefix = f"DB_TARGET_{target_key}_"

        if env_path.is_file():
            file_vals = dotenv_values(env_path)
            file_targets_raw = file_vals.get("DB_TARGETS") or ""
            file_targets = [t.strip() for t in file_targets_raw.split(",") if t.strip()]
            file_matching = [k for k in file_vals.keys() if k.startswith(prefix)]
            if target_name in file_targets or file_matching:
                remaining = [t for t in file_targets if t != target_name]
                if remaining:
                    set_env_variable_impl(
                        "DB_TARGETS",
                        ",".join(remaining),
                        supported_env_keys=supported_env_keys,
                        env_file=env_path,
                        update_environ=update_environ,
                    )
                elif "DB_TARGETS" in file_vals:
                    unset_env_variable("DB_TARGETS", env_path, update_environ=update_environ)
                for k in file_matching:
                    unset_env_variable(k, env_path, update_environ=update_environ)
                removed_from.append(str(env_path))

        if update_environ:
            env_targets_raw = os.getenv("DB_TARGETS", "")
            env_targets = [t.strip() for t in env_targets_raw.split(",") if t.strip()]
            env_matching = [k for k in list(os.environ.keys()) if k.startswith(prefix)]
            if target_name in env_targets or env_matching:
                remaining_env = [t for t in env_targets if t != target_name]
                if remaining_env:
                    os.environ["DB_TARGETS"] = ",".join(remaining_env)
                elif "DB_TARGETS" in os.environ and target_name in env_targets:
                    os.environ.pop("DB_TARGETS", None)
                for k in env_matching:
                    os.environ.pop(k, None)
                if str(env_path) not in removed_from:
                    removed_from.append("environ")

    if not removed_from:
        raise ValueError(f"Target '{target_name}' not found.")

    return {
        "status": "removed",
        "target": target_name,
        "removed_from": removed_from,
    }


def mask_configurations(configs: Dict[str, Any]) -> Dict[str, Any]:
    """Return a deep copy of resolved configurations with secret fields masked."""
    masked = copy.deepcopy(configs)
    for target_cfg in masked.values():
        if not isinstance(target_cfg, dict):
            continue
        params = target_cfg.get("connection_params")
        if not isinstance(params, dict):
            continue
        for key, val in list(params.items()):
            if (key in _SECRET_PARAM_KEYS or is_secret_key(key)) and val not in (None, ""):
                params[key] = "***"
        hosts = params.get("hosts")
        if isinstance(hosts, list):
            for host_cfg in hosts:
                if not isinstance(host_cfg, dict):
                    continue
                for key, val in list(host_cfg.items()):
                    if (key in _SECRET_PARAM_KEYS or is_secret_key(key)) and val not in (None, ""):
                        host_cfg[key] = "***"
    return masked
