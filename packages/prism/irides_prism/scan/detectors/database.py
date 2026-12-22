# irides-prism: ignore-file
"""Static database instance, host, and table usage detector (orchestrator)."""

from __future__ import annotations

from typing import Dict, Iterable, Optional, Tuple

from irides_core import (
    ConfidenceLevel,
    DatabaseOverviewDoc,
    DocEvidence,
    TableUsageType,
    TechnologyOverviewDoc,
)

from .athena import ATHENA_SUFFIXES, AthenaCollector, scan_athena_code, scan_athena_env
from ..context import ScanContext
from .buckets import InstanceBucket, TableBucket
from .doubts import JS_ORM_TECH_IDS, build_doubts
from .infra import (
    is_php_config_path,
    scan_compose,
    scan_irides_config,
    scan_php_config,
    scan_php_connections,
    scan_terraform,
    scan_uris_and_env,
)
from .orm import scan_java_code, scan_js_ts_code, scan_php_code, scan_prisma, scan_python_code
from .sql import has_placeholder, is_system_catalog, is_valid_table_name, scan_sql_file
from .paths import JS_TS_SUFFIXES


_URI_ENV_SUFFIXES = frozenset(
    {".py", ".php", ".java", ".go", ".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".conf", ".properties", ".example", ".sample", ".template", ".dist"}
    | JS_TS_SUFFIXES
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
        instances: Dict[Tuple[str, Optional[str], Optional[str]], InstanceBucket] = {}
        tables: Dict[Tuple[str, Optional[str], Optional[str], Optional[str]], TableBucket] = {}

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
            line: Optional[int] = None,
            dependency: bool = False,
        ) -> None:
            norm_type = db_type.strip().lower()
            key = (norm_type, instance or None, host or None)
            if key not in instances:
                instances[key] = InstanceBucket(
                    db_type=norm_type,
                    instance=instance or None,
                    host=host or None,
                    port=port,
                    environment=environment,
                )
            elif port and instances[key].port is None:
                instances[key].port = port
            if environment and instances[key].environment is None:
                instances[key].environment = environment
            instances[key].add(
                confidence,
                DocEvidence(path=path, line=line, symbol=symbol, detail=detail),
                dependency=dependency,
            )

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
            line: Optional[int] = None,
        ) -> None:
            if is_system_catalog(schema_name, table):
                system_access.setdefault((path, line or 0), True)
                return
            if schema_name and has_placeholder(schema_name):
                # templated qualifier: keep the whole qualified template as ONE dynamic table name
                table, schema_name = f"{schema_name}.{table}", None
            if not is_valid_table_name(table):
                return
            key = (table.lower(), (schema_name or "").lower() or None, instance or None, db_type or None)
            if key not in tables:
                tables[key] = TableBucket(
                    table=table,
                    schema_name=schema_name or None,
                    instance=instance or None,
                    db_type=db_type or None,
                )
            tables[key].add(usage, confidence, DocEvidence(path=path, line=line, symbol=symbol, detail=detail))

        athena = AthenaCollector(add_instance)
        system_access: Dict[Tuple[str, int], bool] = {}
        unparsed: Dict[Tuple[str, int], str] = {}

        def note_unparsed(path: str, line: int, snippet: str) -> None:
            unparsed.setdefault((path, line), snippet)

        # 1. Inspect irides.yaml / irides.yml / irides.json
        for fpath in ctx.files_named("irides.yaml", "irides.yml", "irides.json"):
            text = ctx.read_text(fpath)
            if text:
                scan_irides_config(fpath, text, ctx.rel_path(fpath), add_instance)

        # 2. Inspect docker-compose*.yml
        for fpath in ctx.files:
            fname = fpath.name.lower()
            if fname in {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"} or (
                fname.startswith("docker-compose.") and fname.endswith((".yml", ".yaml"))
            ):
                text = ctx.read_text(fpath)
                if text:
                    scan_compose(text, ctx.rel_path(fpath), add_instance)

        # 3. Inspect Terraform (*.tf)
        for fpath in ctx.files_with_suffix(".tf"):
            text = ctx.read_text(fpath)
            if text:
                scan_terraform(text, ctx.rel_path(fpath), add_instance, add_table, athena)

        # 4. Inspect .env.example / config / source files for sanitized DB URIs & host env keys
        for fpath in ctx.files:
            suffix = fpath.suffix.lower()
            rel = ctx.rel_path(fpath)
            if suffix not in _URI_ENV_SUFFIXES and not fpath.name.lower().startswith(".env"):
                continue
            text = ctx.read_text(fpath)
            if not text:
                continue
            scan_uris_and_env(text, rel, add_instance)
            scan_athena_env(text, rel, athena)
            if suffix == ".php":
                # every .php: connections; only config files (config/database.php, ...) are parsed as DBAL/Laravel config
                scan_php_connections(text, rel, add_instance)
                if is_php_config_path(rel):
                    scan_php_config(text, rel, add_instance)

        # 5. Inspect SQL / dbt files
        for fpath in ctx.files_with_suffix(".sql"):
            text = ctx.read_text(fpath)
            if text:
                scan_sql_file(text, ctx.rel_path(fpath), add_table)

        # 6. Inspect ORM models, migrations, and embedded SQL in code
        for fpath in ctx.files:
            suffix = fpath.suffix.lower()
            rel = ctx.rel_path(fpath)
            if fpath.name.lower() == "schema.prisma":
                text = ctx.read_text(fpath)
                if text:
                    scan_prisma(text, rel, add_table)
            elif suffix == ".py":
                text = ctx.read_text(fpath)
                if text:
                    scan_python_code(text, rel, add_table, note_unparsed)
            elif suffix in JS_TS_SUFFIXES:
                text = ctx.read_text(fpath)
                if text:
                    scan_js_ts_code(text, rel, add_table, note_unparsed)
            elif suffix == ".java":
                text = ctx.read_text(fpath)
                if text:
                    scan_java_code(text, rel, add_table, note_unparsed)
            elif suffix == ".php":
                text = ctx.read_text(fpath)
                if text:
                    scan_php_code(text, rel, add_table, note_unparsed)
            if suffix in ATHENA_SUFFIXES:
                text = ctx.read_text(fpath)
                if text:
                    scan_athena_code(text, rel, athena)

        athena.finalize(instances)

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
                        dependency=True,
                    )

        # Infer default db_type on tables only from instances with concrete usage evidence
        # (dependency-only instances are never used for inference)
        distinct_types = {b.db_type for b in instances.values() if b.has_usage}
        default_db_type = next(iter(distinct_types)) if len(distinct_types) == 1 else None
        if default_db_type:
            for bucket in tables.values():
                if bucket.db_type is None:
                    bucket.db_type = default_db_type
                    bucket.type_inferred = True
            # An inferred type can now collide with the same table found with that explicit type (e.g. Drizzle `pgTable`
            # + embedded SQL): fold the inferred bucket into the explicit one so the table is reported once.
            for key in [k for k, b in tables.items() if b.type_inferred]:
                explicit = tables.get((key[0], key[1], key[2], default_db_type))
                if explicit is not None and explicit is not tables[key]:
                    explicit.merge(tables.pop(key))

        sorted_instances = sorted(
            (b.to_entry() for b in instances.values()),
            key=lambda i: (i.db_type, i.instance or "", i.host or ""),
        )
        sorted_tables = sorted(
            (b.to_entry() for b in tables.values()),
            key=lambda t: (t.db_type or "", t.instance or "", t.schema_name or "", t.table),
        )

        php_project: Optional[DocEvidence] = None
        composer = ctx.files_named("composer.json")
        if composer:
            php_project = DocEvidence(path=ctx.rel_path(composer[0]), detail="composer.json")
        else:
            php_files = ctx.files_with_suffix(".php")
            if php_files:
                php_project = DocEvidence(path=ctx.rel_path(php_files[0]), detail="php source")
        php_orm_techs: Dict[str, Optional[DocEvidence]] = {}
        if php_project is not None and technology_doc is not None:
            for tech in technology_doc.technologies:
                if tech.canonical_id in {"doctrine", "laravel"}:
                    php_orm_techs[tech.canonical_id] = tech.evidence[0] if tech.evidence else None

        js_project: Optional[DocEvidence] = None
        pkg_json = ctx.files_named("package.json")
        if pkg_json:
            js_project = DocEvidence(path=ctx.rel_path(pkg_json[0]), detail="package.json")
        else:
            js_files = [f for f in ctx.files if f.suffix.lower() in JS_TS_SUFFIXES]
            if js_files:
                js_project = DocEvidence(path=ctx.rel_path(js_files[0]), detail="js/ts source")
        js_orm_techs: Dict[str, Optional[DocEvidence]] = {}
        if js_project is not None and technology_doc is not None:
            for tech in technology_doc.technologies:
                if tech.canonical_id in JS_ORM_TECH_IDS:
                    js_orm_techs[tech.canonical_id] = tech.evidence[0] if tech.evidence else None

        doubts = build_doubts(
            sorted_instances,
            sorted_tables,
            inferred_type=default_db_type,
            inferred_tables=sorted(
                (b.to_entry() for b in tables.values() if b.type_inferred),
                key=lambda t: (t.instance or "", t.schema_name or "", t.table),
            ),
            unparsed=unparsed,
            system_access=sorted(system_access),
            php_project=php_project,
            php_orm_techs=php_orm_techs,
            js_project=js_project,
            js_orm_techs=js_orm_techs,
        )

        return DatabaseOverviewDoc(
            project=project_id,
            repository=repository,
            project_path=project_path,
            mode="static",
            instances=sorted_instances,
            tables=sorted_tables,
            doubts=doubts,
        )
