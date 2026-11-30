"""Static database instance, host, and table usage detector."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
import yaml

from irides_core import (
    ConfidenceLevel,
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DocEvidence,
    TableUsageType,
    TechnologyOverviewDoc,
)

from ..security import sanitize_connection_uri
from .base import ScanContext

_CONFIDENCE_RANK = {"low": 1, "medium": 2, "high": 3}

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

_SQLALCHEMY_TABLENAME_RE = re.compile(r"""__tablename__\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_SQLALCHEMY_SCHEMA_RE = re.compile(r"""['"]schema['"]\s*:\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_SQLALCHEMY_TABLE_CALL_RE = re.compile(r"""\bTable\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_DJANGO_DB_TABLE_RE = re.compile(r"""db_table\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_ALEMBIC_OP_RE = re.compile(
    r"""op\.(create_table|alter_table|drop_table)\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]"""
)
_DYNAMO_TABLE_RE = re.compile(
    r"""(?:\.Table\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]|TableName\s*=\s*['"]([A-Za-z0-9_.\-]+)['"])"""
)
_MONGO_COLL_RE = re.compile(
    r"""(?:get_collection\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]|\bdb\[['"]([A-Za-z0-9_.\-]+)['"]\])"""
)
_JPA_TABLE_RE = re.compile(r"""@Table\s*\([^)]*name\s*=\s*['"]([A-Za-z0-9_.\-]+)['"]""")
_TYPEORM_ENTITY_RE = re.compile(r"""@Entity\s*\(\s*(?:['"]([A-Za-z0-9_.\-]+)['"]|\{[^}]*name\s*:\s*['"]([A-Za-z0-9_.\-]+)['"])""")
_PRISMA_MODEL_RE = re.compile(r"""model\s+([A-Za-z0-9_]+)\s*\{([^}]*)\}""", re.DOTALL)
_PRISMA_MAP_RE = re.compile(r"""@@map\s*\(\s*['"]([A-Za-z0-9_.\-]+)['"]\s*\)""")
_DBT_SOURCE_RE = re.compile(r"""\{\{\s*source\s*\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\)\s*\}\}""")
_DBT_REF_RE = re.compile(r"""\{\{\s*ref\s*\(\s*['"]([^'"]+)['"]\s*\)\s*\}\}""")

_SQL_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_CTE_NAME_RE = re.compile(r"(?i)(?:\bWITH\s+|,\s*)([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(")
_SQL_READ_RE = re.compile(
    r"(?i)\b(?:FROM|JOIN)\s+([`\"\[]?[A-Za-z_][A-Za-z0-9_.\"`\[\]]*)"
)
_SQL_WRITE_RE = re.compile(
    r"(?i)\b(?:INSERT\s+(?:IGNORE\s+)?INTO|REPLACE\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\s+([`\"\[]?[A-Za-z_][A-Za-z0-9_.\"`\[\]]*)"
)
_SQL_DDL_RE = re.compile(
    r"(?i)\b(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(?:TABLE|VIEW)|ALTER\s+TABLE|DROP\s+(?:TABLE|VIEW)|TRUNCATE\s+TABLE)\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([`\"\[]?[A-Za-z_][A-Za-z0-9_.\"`\[\]]*)"
)
_EMBEDDED_SQL_STR_RE = re.compile(
    r"""(?s)(?:['\"]{3}|['\"])((?:SELECT|INSERT|UPDATE|DELETE|CREATE\s+TABLE|ALTER\s+TABLE|MERGE\s+INTO)\b.+?)(?:['\"]{3}|['\"])""",
    re.IGNORECASE,
)

_SQL_NOISE_WORDS = frozenset(
    {
        "select",
        "where",
        "set",
        "values",
        "dual",
        "unnest",
        "lateral",
        "json_table",
        "information_schema",
    }
)

_TECH_TO_DB_TYPE = {
    "postgresql": "postgres",
    "mysql": "mysql",
    "sqlite": "sqlite",
    "mongodb": "mongodb",
    "redis": "redis",
    "aws-dynamodb": "dynamodb",
    "aws-athena": "athena",
    "duckdb": "duckdb",
    "trino": "trino",
    "snowflake": "snowflake",
    "clickhouse": "clickhouse",
    "gcp-bigquery": "bigquery",
}


def _split_qualified_table(raw: str) -> Tuple[Optional[str], str]:
    cleaned = raw.strip().strip("`\"[](),;")
    if not cleaned:
        return None, ""
    parts = [p.strip("`\"[]") for p in cleaned.split(".") if p.strip("`\"[]")]
    if not parts:
        return None, ""
    if len(parts) == 1:
        return None, parts[0]
    if len(parts) == 2:
        return parts[0], parts[1]
    return parts[-2], parts[-1]


def _is_valid_table_name(name: str) -> bool:
    if not name or len(name) > 120:
        return False
    lower = name.lower()
    if lower in _SQL_NOISE_WORDS:
        return False
    if "{" in name or "}" in name or "$" in name:
        return False
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_\-]*$", name))


class _InstanceBucket:
    def __init__(
        self,
        db_type: str,
        instance: Optional[str],
        host: Optional[str],
        port: Optional[int],
        environment: Optional[str],
    ):
        self.db_type = db_type
        self.instance = instance
        self.host = host
        self.port = port
        self.environment = environment
        self.confidence: ConfidenceLevel = "low"
        self.evidence: List[DocEvidence] = []
        self._seen: Set[Tuple[str, Optional[str], Optional[str]]] = set()

    def add(self, confidence: ConfidenceLevel, evidence: DocEvidence) -> None:
        if _CONFIDENCE_RANK[confidence] > _CONFIDENCE_RANK[self.confidence]:
            self.confidence = confidence
        key = (evidence.path, evidence.symbol, evidence.detail)
        if key not in self._seen and len(self.evidence) < 8:
            self._seen.add(key)
            self.evidence.append(evidence)

    def to_entry(self) -> DatabaseInstanceEntry:
        return DatabaseInstanceEntry(
            db_type=self.db_type,
            instance=self.instance,
            host=self.host,
            port=self.port,
            environment=self.environment,
            confidence=self.confidence,
            evidence=self.evidence,
        )


class _TableBucket:
    def __init__(
        self,
        table: str,
        schema_name: Optional[str],
        instance: Optional[str],
        db_type: Optional[str],
    ):
        self.table = table
        self.schema_name = schema_name
        self.instance = instance
        self.db_type = db_type
        self.usage: Set[TableUsageType] = set()
        self.confidence: ConfidenceLevel = "low"
        self.evidence: List[DocEvidence] = []
        self._seen: Set[Tuple[str, Optional[str], Optional[str]]] = set()

    def add(
        self,
        usages: Iterable[TableUsageType],
        confidence: ConfidenceLevel,
        evidence: DocEvidence,
    ) -> None:
        for u in usages:
            self.usage.add(u)
        if _CONFIDENCE_RANK[confidence] > _CONFIDENCE_RANK[self.confidence]:
            self.confidence = confidence
        key = (evidence.path, evidence.symbol, evidence.detail)
        if key not in self._seen and len(self.evidence) < 8:
            self._seen.add(key)
            self.evidence.append(evidence)

    def to_entry(self) -> DatabaseTableEntry:
        ordered_usage: List[TableUsageType] = [
            u for u in ("read", "write", "ddl", "unknown") if u in self.usage
        ]
        if not ordered_usage:
            ordered_usage = ["unknown"]
        return DatabaseTableEntry(
            table=self.table,
            schema_name=self.schema_name,
            instance=self.instance,
            db_type=self.db_type,
            usage=ordered_usage,
            confidence=self.confidence,
            evidence=self.evidence,
        )


class DatabaseDetector:
    """Detects database types, instances, sanitized hosts, and involved tables."""

    def detect(
        self,
        ctx: ScanContext,
        *,
        project_id: str,
        repository: Optional[str] = None,
        project_path: Optional[str] = None,
        technology_doc: Optional[TechnologyOverviewDoc] = None,
    ) -> DatabaseOverviewDoc:
        instances: Dict[Tuple[str, Optional[str], Optional[str]], _InstanceBucket] = {}
        tables: Dict[Tuple[str, Optional[str], Optional[str], Optional[str]], _TableBucket] = {}

        def add_instance(
            db_type: str,
            instance: Optional[str],
            host: Optional[str],
            port: Optional[int],
            confidence: ConfidenceLevel,
            path: str,
            *,
            environment: Optional[str] = None,
            symbol: Optional[str] = None,
            detail: Optional[str] = None,
        ) -> None:
            norm_type = db_type.strip().lower()
            key = (norm_type, instance or None, host or None)
            if key not in instances:
                instances[key] = _InstanceBucket(
                    db_type=norm_type,
                    instance=instance or None,
                    host=host or None,
                    port=port,
                    environment=environment,
                )
            elif port and instances[key].port is None:
                instances[key].port = port
            instances[key].add(confidence, DocEvidence(path=path, symbol=symbol, detail=detail))

        def add_table(
            table: str,
            *,
            schema_name: Optional[str] = None,
            instance: Optional[str] = None,
            db_type: Optional[str] = None,
            usage: Iterable[TableUsageType] = ("unknown",),
            confidence: ConfidenceLevel = "medium",
            path: str,
            symbol: Optional[str] = None,
            detail: Optional[str] = None,
        ) -> None:
            if not _is_valid_table_name(table):
                return
            key = (table.lower(), (schema_name or "").lower() or None, instance or None, db_type or None)
            if key not in tables:
                tables[key] = _TableBucket(
                    table=table,
                    schema_name=schema_name or None,
                    instance=instance or None,
                    db_type=db_type or None,
                )
            tables[key].add(usage, confidence, DocEvidence(path=path, symbol=symbol, detail=detail))

        # 1. Inspect irides.yaml / irides.yml / irides.json
        for fpath in ctx.files_named("irides.yaml", "irides.yml", "irides.json"):
            text = ctx.read_text(fpath)
            if text:
                self._scan_irides_config(fpath, text, ctx.rel_path(fpath), add_instance)

        # 2. Inspect docker-compose*.yml
        for fpath in ctx.files:
            fname = fpath.name.lower()
            if fname in {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"} or (
                fname.startswith("docker-compose.") and fname.endswith((".yml", ".yaml"))
            ):
                text = ctx.read_text(fpath)
                if text:
                    self._scan_compose(text, ctx.rel_path(fpath), add_instance)

        # 3. Inspect Terraform (*.tf)
        for fpath in ctx.files_with_suffix(".tf"):
            text = ctx.read_text(fpath)
            if text:
                self._scan_terraform(text, ctx.rel_path(fpath), add_instance, add_table)

        # 4. Inspect .env.example / config / source files for sanitized DB URIs & host env keys
        for fpath in ctx.files:
            if fpath.suffix.lower() not in {
                ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".conf", ".properties", ".example", ".sample", ".template", ".dist",
            } and not fpath.name.lower().startswith(".env"):
                continue
            text = ctx.read_text(fpath)
            if not text:
                continue
            rel = ctx.rel_path(fpath)
            self._scan_uris_and_env(text, rel, add_instance)

        # 5. Inspect SQL / dbt files
        for fpath in ctx.files_with_suffix(".sql"):
            text = ctx.read_text(fpath)
            if text:
                self._scan_sql_file(text, ctx.rel_path(fpath), add_table)

        # 6. Inspect ORM models, migrations, and embedded SQL in code
        for fpath in ctx.files:
            suffix = fpath.suffix.lower()
            rel = ctx.rel_path(fpath)
            if fpath.name.lower() == "schema.prisma":
                text = ctx.read_text(fpath)
                if text:
                    self._scan_prisma(text, rel, add_table)
            elif suffix == ".py":
                text = ctx.read_text(fpath)
                if text:
                    self._scan_python_code(text, rel, add_table)
            elif suffix in {".js", ".ts", ".jsx", ".tsx"}:
                text = ctx.read_text(fpath)
                if text:
                    self._scan_js_ts_code(text, rel, add_table)
            elif suffix == ".java":
                text = ctx.read_text(fpath)
                if text:
                    self._scan_java_code(text, rel, add_table)

        # 7. Supplement missing DB types from technology_doc if no concrete instance was discovered
        if technology_doc is not None:
            known_types = {bucket.db_type for bucket in instances.values()}
            for tech in technology_doc.technologies:
                mapped = _TECH_TO_DB_TYPE.get(tech.canonical_id)
                if mapped and mapped not in known_types:
                    ev_path = tech.evidence[0].path if tech.evidence else "."
                    add_instance(
                        mapped,
                        None,
                        None,
                        None,
                        "medium" if tech.confidence == "high" else "low",
                        ev_path,
                        detail="inferred from technology stack",
                    )

        # Infer default db_type on tables if project uses a single concrete DB type
        distinct_types = {b.db_type for b in instances.values()}
        default_db_type = next(iter(distinct_types)) if len(distinct_types) == 1 else None
        if default_db_type:
            for bucket in tables.values():
                if bucket.db_type is None:
                    bucket.db_type = default_db_type

        sorted_instances = sorted(
            (b.to_entry() for b in instances.values()),
            key=lambda i: (i.db_type, i.instance or "", i.host or ""),
        )
        sorted_tables = sorted(
            (b.to_entry() for b in tables.values()),
            key=lambda t: (t.db_type or "", t.instance or "", t.schema_name or "", t.table),
        )

        return DatabaseOverviewDoc(
            project=project_id,
            repository=repository,
            project_path=project_path,
            mode="static",
            instances=sorted_instances,
            tables=sorted_tables,
        )

    @staticmethod
    def _scan_irides_config(fpath: Path, text: str, rel: str, add_instance: Any) -> None:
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

    @staticmethod
    def _scan_compose(text: str, rel: str, add_instance: Any) -> None:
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

    @staticmethod
    def _scan_terraform(text: str, rel: str, add_instance: Any, add_table: Any) -> None:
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
            add_instance(
                db_type,
                inst_name,
                None,
                None,
                "high",
                rel,
                symbol=f"{res_type}.{res_name}",
                detail="terraform resource",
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

    @staticmethod
    def _scan_uris_and_env(text: str, rel: str, add_instance: Any) -> None:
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

            for host_key, db_type in (("PGHOST", "postgres"), ("MYSQL_HOST", "mysql"), ("MONGO_HOST", "mongodb"), ("REDIS_HOST", "redis")):
                if host_key in env_kv:
                    add_instance(db_type, None, env_kv[host_key], None, "medium", rel, symbol=host_key, detail="env template")

    def _scan_sql_file(self, text: str, rel: str, add_table: Any) -> None:
        # Handle dbt jinja refs/sources first before stripping comments/templates
        for m in _DBT_SOURCE_RE.finditer(text):
            add_table(
                m.group(2),
                schema_name=m.group(1),
                usage=("read",),
                confidence="high",
                path=rel,
                symbol="dbt source()",
                detail="dbt source",
            )
        for m in _DBT_REF_RE.finditer(text):
            add_table(
                m.group(1),
                usage=("read",),
                confidence="medium",
                path=rel,
                symbol="dbt ref()",
                detail="dbt ref",
            )

        cleaned = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " __dbt_expr__ ", text, flags=re.DOTALL)
        extracted = self._extract_tables_from_sql(cleaned)
        for (schema_name, table_name), usages in extracted.items():
            if table_name == "__dbt_expr__":
                continue
            add_table(
                table_name,
                schema_name=schema_name,
                usage=usages,
                confidence="high",
                path=rel,
                detail="SQL statement",
            )

    @staticmethod
    def _extract_tables_from_sql(sql_text: str) -> Dict[Tuple[Optional[str], str], Set[TableUsageType]]:
        result: Dict[Tuple[Optional[str], str], Set[TableUsageType]] = {}

        # Prefer sqlglot AST parsing when installed
        try:
            import sqlglot
            from sqlglot import exp

            expressions = sqlglot.parse(sql_text)
            for tree in expressions:
                if tree is None:
                    continue
                cte_names = {
                    cte.alias_or_name.lower()
                    for cte in tree.find_all(exp.CTE)
                    if cte.alias_or_name
                }
                write_targets: Set[Tuple[Optional[str], str]] = set()
                ddl_targets: Set[Tuple[Optional[str], str]] = set()

                for node_cls, target_set in (
                    (exp.Insert, write_targets),
                    (exp.Update, write_targets),
                    (exp.Delete, write_targets),
                    (exp.Merge, write_targets),
                    (exp.Create, ddl_targets),
                    (exp.Alter, ddl_targets),
                    (exp.Drop, ddl_targets),
                ):
                    for stmt in tree.find_all(node_cls):
                        tbl = stmt.this
                        if isinstance(tbl, exp.Schema):
                            tbl = tbl.this
                        if isinstance(tbl, exp.Table) and tbl.name:
                            sch = tbl.db or None
                            target_set.add((sch, tbl.name))

                for tbl in tree.find_all(exp.Table):
                    if not tbl.name:
                        continue
                    if not tbl.db and tbl.name.lower() in cte_names:
                        continue
                    key = (tbl.db or None, tbl.name)
                    usages = result.setdefault(key, set())
                    if key in ddl_targets:
                        usages.add("ddl")
                    elif key in write_targets:
                        usages.add("write")
                    else:
                        usages.add("read")
            if result:
                return result
        except Exception:
            pass

        # Regex fallback (strips comments and ignores CTE names)
        stripped = _SQL_COMMENT_RE.sub(" ", sql_text)
        cte_names = {m.group(1).lower() for m in _CTE_NAME_RE.finditer(stripped)}

        for regex, usage_type in (
            (_SQL_DDL_RE, "ddl"),
            (_SQL_WRITE_RE, "write"),
            (_SQL_READ_RE, "read"),
        ):
            for m in regex.finditer(stripped):
                schema_name, table_name = _split_qualified_table(m.group(1))
                if not _is_valid_table_name(table_name):
                    continue
                if schema_name is None and table_name.lower() in cte_names:
                    continue
                result.setdefault((schema_name, table_name), set()).add(usage_type)  # type: ignore[arg-type]
        return result

    def _scan_python_code(self, text: str, rel: str, add_table: Any) -> None:
        schema_hint_m = _SQLALCHEMY_SCHEMA_RE.search(text)
        schema_hint = schema_hint_m.group(1) if schema_hint_m else None

        for m in _SQLALCHEMY_TABLENAME_RE.finditer(text):
            sch, tbl = _split_qualified_table(m.group(1))
            add_table(tbl, schema_name=sch or schema_hint, usage=("read", "write"), confidence="high", path=rel, symbol="__tablename__", detail="SQLAlchemy model")

        for m in _SQLALCHEMY_TABLE_CALL_RE.finditer(text):
            sch, tbl = _split_qualified_table(m.group(1))
            add_table(tbl, schema_name=sch or schema_hint, usage=("read", "write"), confidence="high", path=rel, symbol="Table()", detail="SQLAlchemy Table")

        for m in _DJANGO_DB_TABLE_RE.finditer(text):
            sch, tbl = _split_qualified_table(m.group(1))
            add_table(tbl, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="db_table", detail="Django model")

        for m in _ALEMBIC_OP_RE.finditer(text):
            sch, tbl = _split_qualified_table(m.group(2))
            add_table(tbl, schema_name=sch, usage=("ddl",), confidence="high", path=rel, symbol=f"op.{m.group(1)}", detail="Alembic migration")

        for m in _DYNAMO_TABLE_RE.finditer(text):
            tbl = m.group(1) or m.group(2)
            if tbl:
                add_table(tbl, db_type="dynamodb", usage=("read", "write"), confidence="high", path=rel, symbol="DynamoDB", detail="boto3 DynamoDB")

        for m in _MONGO_COLL_RE.finditer(text):
            coll = m.group(1) or m.group(2)
            if coll:
                add_table(coll, db_type="mongodb", usage=("read", "write"), confidence="medium", path=rel, symbol="Mongo collection", detail="MongoDB collection")

        self._scan_embedded_sql(text, rel, add_table)

    def _scan_js_ts_code(self, text: str, rel: str, add_table: Any) -> None:
        for m in _TYPEORM_ENTITY_RE.finditer(text):
            tbl = m.group(1) or m.group(2)
            if tbl:
                sch, name = _split_qualified_table(tbl)
                add_table(name, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="@Entity", detail="TypeORM entity")
        self._scan_embedded_sql(text, rel, add_table)

    def _scan_java_code(self, text: str, rel: str, add_table: Any) -> None:
        for m in _JPA_TABLE_RE.finditer(text):
            sch, name = _split_qualified_table(m.group(1))
            add_table(name, schema_name=sch, usage=("read", "write"), confidence="high", path=rel, symbol="@Table", detail="JPA entity")
        self._scan_embedded_sql(text, rel, add_table)

    @staticmethod
    def _scan_prisma(text: str, rel: str, add_table: Any) -> None:
        for m in _PRISMA_MODEL_RE.finditer(text):
            model_name, body = m.group(1), m.group(2)
            map_m = _PRISMA_MAP_RE.search(body)
            table_name = map_m.group(1) if map_m else model_name
            add_table(table_name, usage=("read", "write", "ddl"), confidence="high", path=rel, symbol=f"model {model_name}", detail="Prisma schema")

    def _scan_embedded_sql(self, text: str, rel: str, add_table: Any) -> None:
        for m in _EMBEDDED_SQL_STR_RE.finditer(text):
            snippet = m.group(1)
            extracted = self._extract_tables_from_sql(snippet)
            for (schema_name, table_name), usages in extracted.items():
                add_table(
                    table_name,
                    schema_name=schema_name,
                    usage=usages,
                    confidence="medium",
                    path=rel,
                    detail="embedded SQL",
                )
