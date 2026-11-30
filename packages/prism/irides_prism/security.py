"""Security guards: file exclusion, URI credential stripping, and secret redaction."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse


EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        ".terraform",
        ".idea",
        ".vscode",
        ".eggs",
        "vendor",
        "coverage",
        ".next",
        ".nuxt",
        ".tox",
    }
)

ALLOWED_ENV_TEMPLATES = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
    }
)

SENSITIVE_FILE_PATTERNS = (
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "id_rsa*",
    "id_ed25519*",
    "*credentials*.json",
    "*service-account*.json",
    "*secret*.yaml",
    "*secret*.yml",
)

MAX_SCAN_FILE_BYTES = 512 * 1024

_SCHEME_TO_DB_TYPE = {
    "postgres": "postgres",
    "postgresql": "postgres",
    "postgresql+psycopg2": "postgres",
    "postgresql+asyncpg": "postgres",
    "postgresql+psycopg": "postgres",
    "mysql": "mysql",
    "mysql+pymysql": "mysql",
    "mysql+mysqlconnector": "mysql",
    "mariadb": "mysql",
    "mariadb+mariadbconnector": "mysql",
    "mongodb": "mongodb",
    "mongodb+srv": "mongodb",
    "redis": "redis",
    "rediss": "redis",
    "sqlite": "sqlite",
    "sqlite+aiosqlite": "sqlite",
    "duckdb": "duckdb",
    "trino": "trino",
    "presto": "presto",
    "snowflake": "snowflake",
    "clickhouse": "clickhouse",
    "clickhouse+http": "clickhouse",
    "mssql": "mssql",
    "mssql+pyodbc": "mssql",
    "oracle": "oracle",
    "cassandra": "cassandra",
}

_SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|secret|api_key|apikey|access_key|secret_key|token|auth_token|private_key)\b\s*[:=]\s*['\"]?)([^\s'\",;}{]+)(['\"]?)"
)
_URI_CREDS_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*://)([^/\s:@]+):([^/\s@]+)@")
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}")
_TOKEN_PATTERNS = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
)


def is_excluded_dir(name: str) -> bool:
    """Return True if a directory should never be walked during repository scanning."""
    if name in EXCLUDED_DIRS:
        return True
    return name.endswith(".egg-info")


def is_sensitive_file(path: Path) -> bool:
    """Return True if a file is an unredacted env/key/credential file that must be skipped."""
    lower = path.name.lower()
    if lower == ".env" or lower.startswith(".env."):
        return lower not in ALLOWED_ENV_TEMPLATES
    return any(fnmatch.fnmatch(lower, pattern) for pattern in SENSITIVE_FILE_PATTERNS)


def is_binary_file(path: Path) -> bool:
    """Sniff the first 4KB of a file to reject binary blobs."""
    try:
        with open(path, "rb") as handle:
            chunk = handle.read(4096)
        return b"\x00" in chunk
    except OSError:
        return True


def is_allowed_scan_file(path: Path) -> bool:
    """Return True if a file is safe and bounded in size for text scanning."""
    if is_sensitive_file(path):
        return False
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size > MAX_SCAN_FILE_BYTES:
        return False
    return not is_binary_file(path)


def redact_secrets(text: str) -> str:
    """Mask passwords, tokens, API keys, and URI credentials in arbitrary text."""
    redacted = _URI_CREDS_RE.sub(r"\1***:***@", text)
    redacted = _BEARER_RE.sub(r"\1***", redacted)
    for pattern in _TOKEN_PATTERNS:
        redacted = pattern.sub("***", redacted)

    def _mask_assignment(match: re.Match[str]) -> str:
        prefix, value, suffix = match.group(1), match.group(2), match.group(3)
        if value.startswith("${") or value.startswith("$"):
            return match.group(0)
        if value.lower() in {"none", "null", "true", "false", "changeme", "example", "xxx", "***"}:
            return match.group(0)
        return f"{prefix}***{suffix}"

    return _SENSITIVE_ASSIGNMENT_RE.sub(_mask_assignment, redacted)


def sanitize_connection_uri(uri: str) -> Optional[Dict[str, Any]]:
    """Parse a database connection URI, strip credentials, and return sanitized metadata."""
    if not uri or not isinstance(uri, str):
        return None
    raw = uri.strip().strip("'\"")
    if raw.lower().startswith("jdbc:"):
        raw = raw[5:]

    if "://" not in raw:
        return None

    try:
        parsed = urlparse(raw)
    except ValueError:
        return None

    scheme = (parsed.scheme or "").lower()
    db_type = _SCHEME_TO_DB_TYPE.get(scheme)
    if not db_type:
        return None

    if db_type == "sqlite":
        db_path = parsed.path.lstrip("/") if parsed.netloc == "" else f"{parsed.netloc}{parsed.path}"
        if not db_path and raw.lower().startswith("sqlite:///"):
            db_path = raw[len("sqlite:///") :]
        return {
            "db_type": "sqlite",
            "host": None,
            "port": None,
            "instance": db_path or ":memory:",
        }

    # Extract host & port cleanly even when placeholders like ${DB_HOST} are present
    netloc = parsed.netloc
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[1]

    host: Optional[str] = None
    port: Optional[int] = None
    if netloc:
        if netloc.startswith("[") and "]" in netloc:
            host_part, _, rest = netloc.partition("]")
            host = f"{host_part}]"
            if rest.startswith(":"):
                port_str = rest[1:]
                if port_str.isdigit():
                    port = int(port_str)
        elif ":" in netloc and not netloc.startswith("${"):
            host_part, port_str = netloc.rsplit(":", 1)
            host = host_part or None
            if port_str.isdigit():
                port = int(port_str)
        else:
            host = netloc

    db_name = parsed.path.strip("/").split("/")[0] if parsed.path and parsed.path != "/" else None
    if db_name and "?" in db_name:
        db_name = db_name.split("?", 1)[0]

    return {
        "db_type": db_type,
        "host": host,
        "port": port,
        "instance": db_name or None,
    }
