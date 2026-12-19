# irides-prism: ignore-file
"""Infrastructure/config scanners: irides.yaml, docker-compose, Terraform, connection URIs and .env templates."""

from __future__ import annotations

import json
import re
from itertools import islice
from pathlib import Path
from typing import Optional

import yaml

from ...security import sanitize_connection_uri
from .athena import AthenaCollector
from ..context import AddInstanceFn, AddTableFn
from .paths import line_of


_DB_URI_RE = re.compile(
    r"""(?:jdbc:)?(?:postgresql(?:\+[a-z0-9]+)?|postgres|mysql(?:\+[a-z0-9]+)?|mariadb(?:\+[a-z0-9]+)?|mongodb(?:\+srv)?|rediss?|sqlite(?:\+[a-z0-9]+)?|duckdb|trino|presto|snowflake|clickhouse(?:\+[a-z0-9]+)?|mssql(?:\+[a-z0-9]+)?|oracle|cassandra)://[^\s'"`<>)]+""",
    re.IGNORECASE,
)

_COMPOSE_IMAGE_DB = {
    "postgres": ("postgres", 5432),
    "postgis/postgis": ("postgres", 5432),
    "timescale/timescaledb": ("postgres", 5432),
    "mysql": ("mysql", 3306),
    "mariadb": ("mysql", 3306),
    "mongo": ("mongodb", 27017),
    "redis": ("redis", 6379),
    "bitnami/redis": ("redis", 6379),
    "trinodb/trino": ("trino", 8080),
    "prestodb/presto": ("presto", 8080),
    "amazon/dynamodb-local": ("dynamodb", 8000),
    "clickhouse/clickhouse-server": ("clickhouse", 8123),
}

_TF_DB_RESOURCES = {
    "aws_db_instance": "postgres",
    "aws_rds_cluster": "postgres",
    "aws_dynamodb_table": "dynamodb",
    "aws_athena_database": "athena",
    "aws_athena_workgroup": "athena",
    "aws_redshift_cluster": "redshift",
    "aws_elasticache_cluster": "redis",
    "aws_elasticache_replication_group": "redis",
    "google_sql_database_instance": "postgres",
    "azurerm_postgresql_flexible_server": "postgres",
    "azurerm_mysql_flexible_server": "mysql",
}


def scan_irides_config(fpath: Path, text: str, rel: str, add_instance: AddInstanceFn) -> None:
    try:
        raw = json.loads(text) if fpath.suffix.lower() == ".json" else yaml.safe_load(text)
    except Exception:
        return
    if not isinstance(raw, dict):
        return
    targets = raw.get("targets", raw)
    if not isinstance(targets, dict):
        return
    for target_name, cfg in targets.items():
        if not isinstance(cfg, dict):
            continue
        db_type = str(cfg.get("type") or cfg.get("connector_type") or "").strip().lower()
        if not db_type:
            continue
        params = cfg.get("connection_params") if isinstance(cfg.get("connection_params"), dict) else cfg
        host = params.get("host")
        port = params.get("port")
        port_int = int(port) if isinstance(port, int) or (isinstance(port, str) and port.isdigit()) else None
        instance = params.get("database") or params.get("instance_name") or target_name
        add_instance(
            db_type,
            str(instance) if instance else None,
            str(host) if host else None,
            port_int,
            "high",
            rel,
            symbol=str(target_name),
            detail="irides config",
        )


def scan_compose(text: str, rel: str, add_instance: AddInstanceFn) -> None:
    try:
        data = yaml.safe_load(text)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    services = data.get("services")
    if not isinstance(services, dict):
        return
    for svc_name, cfg in services.items():
        if not isinstance(cfg, dict):
            continue
        image = str(cfg.get("image") or "").lower().split(":", 1)[0]
        matched = None
        for prefix, info in _COMPOSE_IMAGE_DB.items():
            if image == prefix or image.endswith(f"/{prefix}"):
                matched = info
                break
        if not matched:
            continue
        db_type, default_port = matched
        env_map = cfg.get("environment") or {}
        db_name = None
        if isinstance(env_map, dict):
            db_name = (
                env_map.get("POSTGRES_DB")
                or env_map.get("MYSQL_DATABASE")
                or env_map.get("MARIADB_DATABASE")
                or env_map.get("MONGO_INITDB_DATABASE")
            )
        elif isinstance(env_map, list):
            for item in env_map:
                if isinstance(item, str) and "=" in item:
                    k, v = item.split("=", 1)
                    if k.strip() in {"POSTGRES_DB", "MYSQL_DATABASE", "MARIADB_DATABASE", "MONGO_INITDB_DATABASE"}:
                        db_name = v.strip()
                        break
        add_instance(
            db_type,
            str(db_name) if db_name else str(svc_name),
            str(svc_name),
            default_port,
            "high",
            rel,
            symbol=str(svc_name),
            detail="docker-compose service",
        )


def scan_terraform(text: str, rel: str, add_instance: AddInstanceFn, add_table: AddTableFn, athena: Optional[AthenaCollector] = None) -> None:
    block_re = re.compile(r'resource\s+"([A-Za-z0-9_]+)"\s+"([A-Za-z0-9_\-]+)"\s*\{([^}]*)\}', re.DOTALL)
    for m in block_re.finditer(text):
        res_type, res_name, body = m.group(1).lower(), m.group(2), m.group(3)
        if res_type not in _TF_DB_RESOURCES:
            continue
        db_type = _TF_DB_RESOURCES[res_type]
        engine_m = re.search(r'engine\s*=\s*"([^"]+)"', body)
        if engine_m:
            eng = engine_m.group(1).lower()
            if "mysql" in eng or "mariadb" in eng:
                db_type = "mysql"
            elif "postgres" in eng:
                db_type = "postgres"
        name_m = re.search(r'(?:db_name|database_name|name|cluster_identifier)\s*=\s*"([^"]+)"', body)
        inst_name = name_m.group(1) if name_m else res_name
        line = line_of(text, m.start())
        if res_type == "aws_athena_database" and athena is not None:
            athena.database(inst_name, rel, line)
            athena.marker("high", rel, line, f"terraform {res_type}.{res_name}")
            continue
        add_instance(
            db_type,
            inst_name,
            None,
            None,
            "high",
            rel,
            symbol=f"{res_type}.{res_name}",
            detail="terraform resource",
            line=line,
        )
        if res_type == "aws_dynamodb_table":
            add_table(
                inst_name,
                instance=inst_name,
                db_type="dynamodb",
                usage=("ddl",),
                confidence="high",
                path=rel,
                symbol=f"{res_type}.{res_name}",
                detail="terraform dynamodb table",
            )


def scan_uris_and_env(text: str, rel: str, add_instance: AddInstanceFn) -> None:
    for m in _DB_URI_RE.finditer(text):
        info = sanitize_connection_uri(m.group(0))
        if info:
            add_instance(
                info["db_type"],
                info["instance"],
                info["host"],
                info["port"],
                "high",
                rel,
                detail="connection URI",
            )

    # Look for env-style host hints in .env.example or config files
    if Path(rel).name.lower().startswith(".env"):
        env_kv = dict(
            re.findall(r"^\s*([A-Z0-9_]+)\s*=\s*([^\s#]+)", text, re.MULTILINE)
        )
        targets_raw = env_kv.get("DB_TARGETS", "")
        for target_name in [t.strip() for t in targets_raw.split(",") if t.strip()]:
            tkey = re.sub(r"[^A-Za-z0-9]", "_", target_name).upper()
            db_type = env_kv.get(f"DB_TARGET_{tkey}_TYPE", "").lower()
            host = env_kv.get(f"DB_TARGET_{tkey}_HOST")
            db_name = env_kv.get(f"DB_TARGET_{tkey}_DATABASE") or env_kv.get(f"DB_TARGET_{tkey}_DB") or target_name
            port_raw = env_kv.get(f"DB_TARGET_{tkey}_PORT", "")
            port_int = int(port_raw) if port_raw.isdigit() else None
            if db_type:
                add_instance(db_type, db_name, host, port_int, "high", rel, symbol=target_name, detail="DB_TARGETS env template")

        laravel_conn = env_kv.get("DB_CONNECTION", "").strip("'\"").lower()
        if laravel_conn:
            l_type = _PHP_DRIVER_MAP.get(laravel_conn)
            if l_type:
                l_port = env_kv.get("DB_PORT", "")
                add_instance(
                    l_type,
                    env_kv.get("DB_DATABASE"),
                    env_kv.get("DB_HOST"),
                    int(l_port) if l_port.isdigit() else None,
                    "medium",
                    rel,
                    symbol="DB_CONNECTION",
                    detail="Laravel env template",
                )

        for host_key, db_type in (("PGHOST", "postgres"), ("MYSQL_HOST", "mysql"), ("MONGO_HOST", "mongodb"), ("REDIS_HOST", "redis")):
            if host_key in env_kv:
                add_instance(db_type, None, env_kv[host_key], None, "medium", rel, symbol=host_key, detail="env template")


# --- PHP / Doctrine DBAL configuration ----------------------------------------
# Doctrine DBAL / Laravel `driver` values mapped to the connector type names used by irides.
_PHP_DRIVER_MAP = {
    "pdo_mysql": "mysql",
    "pdo_pgsql": "postgres",
    "pdo_sqlite": "sqlite",
    "pdo_sqlsrv": "mssql",
    "sqlsrv": "mssql",
    "oci8": "oracle",
    "mysqli": "mysql",
    "pgsql": "postgres",
    "postgres": "postgres",
    "mysql": "mysql",
    "mariadb": "mysql",
    "sqlite": "sqlite",
}
_PHP_DRIVER_RE = re.compile(r"""['"]driver['"]\s*(?:=>|=)\s*['"]([A-Za-z0-9_]+)['"]""", re.IGNORECASE)
# A PHP value: 'literal', getenv('X'), env('X'[, 'default'[, ...]]) or env('X', database_path('f.sqlite')).
_PHP_VALUE = (
    r"""(?:(getenv|env)\(\s*['"]([^'"]{1,200})['"]\s*(?:,\s*(?:['"]([^'"]{0,200})['"]|database_path\(\s*['"]([^'"]{1,200})['"]\s*\)))?"""
    r"""|['"]([^'"]{1,200})['"]"""
    r"""|(?:database_path|storage_path)\(\s*['"]([^'"]{1,200})['"]\s*\))"""
)
_PHP_DBNAME_RE = re.compile(r"""['"](?:dbname|database)['"]\s*(?:=>|=)\s*""" + _PHP_VALUE, re.IGNORECASE)
_PHP_HOST_RE = re.compile(r"""['"]host(?:name)?['"]\s*(?:=>|=)\s*""" + _PHP_VALUE, re.IGNORECASE)
_PHP_PORT_RE = re.compile(
    r"""['"]port['"]\s*(?:=>|=)\s*(?:(?:env|getenv)\(\s*['"][^'"]{1,200}['"]\s*,\s*)?['"]?(\d{1,5})['"]?""",
    re.IGNORECASE,
)
_PHP_WINDOW = 2000
_PHP_MAX_MATCHES = 200  # per file and per pattern: bounds the work on pathological/generated files


class _LineCounter:
    """Incremental line numbers for monotonically increasing indexes (avoids counting from 0 each time)."""

    def __init__(self, text: str) -> None:
        self._text, self._pos, self._line = text, 0, 1

    def at(self, index: int) -> int:
        if index < self._pos:
            return line_of(self._text, index)
        self._line += self._text.count("\n", self._pos, index)
        self._pos = index
        return self._line


def _php_value(m: "re.Match[str] | None") -> Optional[str]:
    """Resolve a _PHP_VALUE match: literal > env default > env var name (getenv keeps the name)."""
    if not m:
        return None
    fn, env_name, default, db_path, literal, bare_path = (m.group(i) for i in range(1, 7))
    if literal:
        return literal
    if db_path:
        return db_path
    if bare_path:
        return bare_path
    if fn and fn.lower() == "env" and default:
        return default
    return env_name


def is_php_config_path(rel: str) -> bool:
    """True for PHP files that hold configuration (Doctrine/DBAL arrays, DI config), not application code."""
    lower = rel.lower()
    name = Path(lower).name
    if "config" in lower or "/autoload/" in lower:
        return True
    return any(token in name for token in ("config", "doctrine", "database", "settings", "parameters", "di.global"))


def scan_php_config(text: str, rel: str, add_instance: AddInstanceFn) -> None:
    """PHP configuration arrays (Doctrine DBAL, Laravel): every `driver` -> db type, dbname/host/port."""
    drivers = list(islice(_PHP_DRIVER_RE.finditer(text), _PHP_MAX_MATCHES))
    counter = _LineCounter(text)
    for i, driver_m in enumerate(drivers):
        db_type = _PHP_DRIVER_MAP.get(driver_m.group(1).lower())
        if not db_type:
            continue
        end = drivers[i + 1].start() if i + 1 < len(drivers) else len(text)
        # The connection array may list keys before `driver`: look a little back, but never into the previous block.
        floor = max(driver_m.start() - 400, drivers[i - 1].end() if i else 0)
        open_at = max(text.rfind("[", floor, driver_m.start()), text.rfind("array(", floor, driver_m.start()))
        start = open_at + 1 if open_at >= 0 else driver_m.start()
        block = text[start : min(end, driver_m.end() + _PHP_WINDOW)]
        name = _php_value(_PHP_DBNAME_RE.search(block))
        host = _php_value(_PHP_HOST_RE.search(block))
        port_m = _PHP_PORT_RE.search(block)
        add_instance(
            db_type,
            name,
            host,
            int(port_m.group(1)) if port_m else None,
            "high",
            rel,
            detail="PHP/Doctrine DB config",
            line=counter.at(driver_m.start()),
        )


_PDO_DSN_RE = re.compile(
    r"""['"](mysql|pgsql|sqlite|sqlsrv|oci|dblib):([^'"\n]{1,300})['"]""", re.IGNORECASE
)
_DSN_PAIR_RE = re.compile(r"([A-Za-z_]{1,20})\s*=\s*([^;'\"\s]{1,200})")
_MYSQLI_RE = re.compile(
    r"""(?:\bmysqli_connect|\bnew\s+(?:\\?mysqli))\(\s*"""
    r"""(?:['"]([^'"$]{1,200})['"])?\s*,\s*(?:['"][^'"]{0,200}['"]|[^,)]{0,100})\s*,\s*(?:['"][^'"]{0,200}['"]|[^,)]{0,100})\s*,\s*"""
    r"""(?:['"]([^'"$]{1,200})['"])?(?:\s*,\s*(\d{1,5}))?""",
    re.IGNORECASE,
)
_PDO_TYPE_MAP = {
    "mysql": "mysql",
    "pgsql": "postgres",
    "sqlite": "sqlite",
    "sqlsrv": "mssql",
    "dblib": "mssql",
    "oci": "oracle",
}


def scan_php_connections(text: str, rel: str, add_instance: AddInstanceFn) -> None:
    """PDO DSN strings and mysqli connections in PHP code. Only host/db/port are used, never credentials."""
    counter = _LineCounter(text)
    for m in islice(_PDO_DSN_RE.finditer(text), _PHP_MAX_MATCHES):
        db_type = _PDO_TYPE_MAP[m.group(1).lower()]
        rest = m.group(2)
        line = counter.at(m.start())
        if db_type == "sqlite":
            path = rest.strip()
            if path and "$" not in path and "{" not in path:
                add_instance(db_type, path, None, None, "medium", rel, detail="PHP PDO DSN", line=line)
            continue
        pairs = {k.lower(): v for k, v in _DSN_PAIR_RE.findall(rest)}
        host = pairs.get("host") or pairs.get("server")
        name = pairs.get("dbname") or pairs.get("database")
        port_raw = pairs.get("port", "")
        dynamic = lambda v: v is None or "$" in v or "{" in v  # noqa: E731
        host = None if dynamic(host) else host
        name = None if dynamic(name) else name
        if host is None and name is None:
            continue
        add_instance(
            db_type,
            name,
            host,
            int(port_raw) if port_raw.isdigit() else None,
            "high" if host and name else "medium",
            rel,
            detail="PHP PDO DSN",
            line=line,
        )
    counter = _LineCounter(text)
    for m in islice(_MYSQLI_RE.finditer(text), _PHP_MAX_MATCHES):
        host, name, port = m.group(1), m.group(2), m.group(3)
        if not host and not name:
            continue
        add_instance(
            "mysql",
            name,
            host,
            int(port) if port else None,
            "high" if host and name else "medium",
            rel,
            detail="PHP mysqli connection",
            line=counter.at(m.start()),
        )
