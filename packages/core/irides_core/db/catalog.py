"""Public Catalog facade and shared introspection use cases for Irides Core."""

from __future__ import annotations

from dataclasses import dataclass
import inspect
from unittest.mock import NonCallableMock
from typing import TYPE_CHECKING, Any, Dict, Iterable, Iterator, List, Optional, Sequence
from loguru import logger

from irides_core.ai.ai_service import AIDocumentationService
from irides_core.config.cache_manager import CacheManager, NullCacheManager
from irides_core.config.storage import BaseMetadataStore, FileMetadataStore, get_metadata_store
from irides_core.contracts.exporting import ExportFormat, ExportOptions
from irides_core.security.redaction import redact_secrets
from .manager import ConnectorManager
from .models import Instance, Schema, Table, TableDescription

if TYPE_CHECKING:
    from irides_core.config.config_service import ConfigService


def _safe_exc(exc: BaseException) -> str:
    """Exception text with credentials masked (safe for outcomes, logs, job stores)."""
    return redact_secrets(str(exc))


@dataclass(frozen=True)
class DescribeOutcome:
    """Result of describing, persisting, and exporting a single table resource."""

    config_name: str
    instance_name: str
    schema_name: str
    table_name: str
    description: Optional[TableDescription] = None
    document: Optional[Dict[str, Any]] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.description is not None

    @property
    def table(self) -> Optional[TableDescription]:
        return self.description


_SAVE_PARAMS_CACHE: Dict[type, Any] = {}


def _store_accepts(store: Any, param: str) -> bool:
    """True if ``store.save_table_metadata`` takes ``param`` (named or via **kwargs).

    Keeps third-party stores written against the older signature working.
    """
    cls = type(store)
    # Only cache for real classes whose method lives on the type; mocks, proxies and
    # instances with an overridden attribute are inspected every time.
    cacheable = (
        not isinstance(store, NonCallableMock)
        and inspect.isfunction(getattr(cls, "save_table_metadata", None))
        and "save_table_metadata" not in getattr(store, "__dict__", {})
    )
    accepted = _SAVE_PARAMS_CACHE.get(cls) if cacheable else None
    if accepted is None:
        try:
            params = inspect.signature(store.save_table_metadata).parameters
            accepted = (
                frozenset(params),
                any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()),
            )
        except (TypeError, ValueError):
            accepted = (frozenset(), True)
        if cacheable:
            _SAVE_PARAMS_CACHE[cls] = accepted
    names, has_var_kw = accepted
    return has_var_kw or param in names


def build_schema_description(desc: TableDescription) -> Dict[str, Any]:
    """Serialize a TableDescription into the canonical schema_description dictionary."""
    return desc.model_dump(
        exclude={
            "config_name",
            "ai_documentation",
            "ai_generation_status",
            "ai_generation_error",
        }
    )



class Catalog:
    """High-level public entrypoint for inspecting databases and exporting catalogs."""

    def __init__(
        self,
        config_service: Optional[ConfigService] = None,
        metadata_store: Optional[BaseMetadataStore] = None,
        *,
        config_file: Optional[str] = None,
        cache: Optional[CacheManager] = None,
    ):
        if config_service is None:
            from irides_core.config.config_service import ConfigService

            cache_mgr = cache if cache is not None else NullCacheManager()
            manager = ConnectorManager(cache_mgr)
            config_service = ConfigService(manager, config_file=config_file)
        self.config_service = config_service
        self.metadata_store = metadata_store

    @classmethod
    def from_config(
        cls,
        config_file: Optional[str] = None,
        *,
        cache: Optional[CacheManager] = None,
        metadata_store: Optional[BaseMetadataStore] = None,
    ) -> "Catalog":
        from irides_core.config.config_service import ConfigService

        cache_mgr = cache if cache is not None else NullCacheManager()
        manager = ConnectorManager(cache_mgr)
        config_service = ConfigService(manager, config_file=config_file)
        return cls(config_service=config_service, metadata_store=metadata_store)

    def __enter__(self) -> "Catalog":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close underlying cache connections if active."""
        cache = getattr(self.config_service.connector_manager, "cache_manager", None)
        client = getattr(cache, "redis_client", None)
        if client is not None and hasattr(client, "close"):
            try:
                client.close()
            except Exception:
                pass

    def reload(self) -> None:
        """Reload target configurations from disk and environment."""
        self.config_service.reload()

    def configurations(self) -> List[str]:
        return self.config_service.get_available_configurations()

    def connect(self, target: str) -> Dict[str, Any]:
        return self.config_service.test_connection(target)

    def resolve_scope(
        self,
        target: Optional[str] = None,
        instance: Optional[str] = None,
        *,
        no_cache: bool = False,
    ) -> Iterable[tuple[str, str, Any]]:
        if target:
            configs = [target]
        elif instance:
            configs = [
                c
                for c in self.configurations()
                if self.config_service.configuration_matches_instance(c, instance, no_cache)
            ]
        else:
            configs = self.configurations()

        for cfg in configs:
            for inst in self.config_service.resolve_instance_names(cfg, instance, no_cache):
                connector = self.config_service._get_connector_for_host(cfg, inst)
                yield cfg, inst, connector

    def instances(
        self,
        target: Optional[str | Sequence[str]] = None,
        *,
        config_name: Optional[str] = None,
        no_cache: bool = False,
    ) -> List[Instance]:
        effective_target = target if target is not None else config_name
        if isinstance(effective_target, str):
            names = [effective_target]
        elif effective_target is not None:
            names = list(effective_target)
        else:
            names = self.configurations()
        return [
            inst
            for name in names
            for inst in self.config_service.list_instances(name, no_cache=no_cache)
        ]

    def schemas(
        self,
        target: Optional[str] = None,
        instance: Optional[str] = None,
        *,
        config_name: Optional[str] = None,
        instance_name: Optional[str] = None,
        no_cache: bool = False,
    ) -> List[Schema]:
        effective_target = target or config_name
        effective_instance = instance or instance_name
        found: List[Schema] = []
        for _, inst, connector in self.resolve_scope(
            effective_target, effective_instance, no_cache=no_cache
        ):
            found.extend(connector.list_schemas(instance_name=inst, no_cache=no_cache))
        return found

    def tables(
        self,
        target: Optional[str] = None,
        instance: Optional[str] = None,
        schema: Optional[str] = None,
        *,
        config_name: Optional[str] = None,
        instance_name: Optional[str] = None,
        schema_name: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        no_cache: bool = False,
    ) -> List[Table]:
        effective_target = target or config_name
        effective_instance = instance or instance_name
        effective_schema = schema or schema_name
        found: List[Table] = []
        for _, inst, connector in self.resolve_scope(
            effective_target, effective_instance, no_cache=no_cache
        ):
            schemas = (
                [Schema(name=effective_schema)]
                if effective_schema
                else connector.list_schemas(instance_name=inst, no_cache=no_cache)
            )
            for sch in schemas:
                found.extend(
                    connector.list_tables(
                        instance_name=inst,
                        schema_name=sch.name,
                        limit=limit,
                        offset=offset,
                        no_cache=no_cache,
                    )
                )
        return found

    def iter_describe(
        self,
        target: Optional[str] = None,
        instance: Optional[str] = None,
        schema: Optional[str] = None,
        table: Optional[str] = None,
        *,
        config_name: Optional[str] = None,
        instance_name: Optional[str] = None,
        schema_name: Optional[str] = None,
        table_name: Optional[str] = None,
        no_cache: bool = False,
        generate_ai_docs: bool = False,
        save_metadata: bool = False,
        only_if_changed: bool = False,
        export_options: Optional[ExportOptions] = None,
        fail_fast: bool = False,
        ai_service: Optional[AIDocumentationService] = None,
        metadata_store: Optional[BaseMetadataStore] = None,
    ) -> Iterator[DescribeOutcome]:
        effective_target = target or config_name
        effective_instance = instance or instance_name
        effective_schema = schema or schema_name
        effective_table = table or table_name
        options = export_options if export_options is not None else ExportOptions(formats=[])
        store = metadata_store if metadata_store is not None else self.metadata_store
        if store is None and (save_metadata or options.formats):
            store = get_metadata_store()
        active_ai = (
            ai_service
            if ai_service is not None
            else (AIDocumentationService() if generate_ai_docs else None)
        )

        configs = [effective_target] if effective_target else self.configurations()
        match_instance = bool(effective_instance) and not effective_target

        saved_count = 0
        try:
            for cfg in configs:
                try:
                    if match_instance and not self.config_service.configuration_matches_instance(
                        cfg, effective_instance, no_cache
                    ):
                        continue
                    hosts = self.config_service.resolve_instance_names(
                        cfg, effective_instance, no_cache
                    )
                    for inst in hosts:
                        try:
                            connector = self.config_service._get_connector_for_host(cfg, inst)
                            schemas = (
                                [Schema(name=effective_schema)]
                                if effective_schema
                                else list(
                                    connector.list_schemas(instance_name=inst, no_cache=no_cache)
                                )
                            )
                        except Exception as exc:
                            if fail_fast:
                                raise
                            logger.warning(
                                "Catalog: failed to list schemas for {}/{}: {}", cfg, inst, _safe_exc(exc)
                            )
                            yield DescribeOutcome(
                                config_name=cfg,
                                instance_name=inst,
                                schema_name=effective_schema or "",
                                table_name="",
                                error=f"{cfg}/{inst}: {_safe_exc(exc)}",
                            )
                            continue
                        for sch in schemas:
                            try:
                                tables = (
                                    [Table(name=effective_table, schema_name=sch.name)]
                                    if effective_table
                                    else list(
                                        connector.list_tables(
                                            instance_name=inst,
                                            schema_name=sch.name,
                                            no_cache=no_cache,
                                        )
                                    )
                                )
                            except Exception as exc:
                                if fail_fast:
                                    raise
                                logger.warning(
                                    "Catalog: failed to list tables for {}/{}/{}: {}",
                                    cfg,
                                    inst,
                                    sch.name,
                                    _safe_exc(exc),
                                )
                                yield DescribeOutcome(
                                    config_name=cfg,
                                    instance_name=inst,
                                    schema_name=sch.name,
                                    table_name="",
                                    error=f"{cfg}/{inst}/{sch.name}: {_safe_exc(exc)}",
                                )
                                continue
                            for tbl in tables:
                                try:
                                    desc = connector.describe_table(
                                        instance_name=inst,
                                        schema_name=sch.name,
                                        table_name=tbl.name,
                                        no_cache=no_cache,
                                    ).model_copy(update={"config_name": cfg})
                                    schema_dict = build_schema_description(desc)
                                    ai_doc = None
                                    persist_status = None
                                    persist_error = None
                                    if active_ai:
                                        existing = (
                                            store.get_table_metadata(cfg, inst, sch.name, tbl.name)
                                            if (store is not None and only_if_changed)
                                            else None
                                        )
                                        if (
                                            only_if_changed
                                            and isinstance(existing, dict)
                                            and existing.get("schema_description") == schema_dict
                                            and existing.get("ai_documentation") is not None
                                            and existing.get("ai_generation_status") != "stale"
                                        ):
                                            ai_doc = existing["ai_documentation"]
                                            desc = desc.model_copy(
                                                update={
                                                    "ai_documentation": ai_doc,
                                                    "ai_generation_status": "reused",
                                                    "ai_generation_error": None,
                                                }
                                            )
                                        else:
                                            if not isinstance(active_ai, NonCallableMock) and callable(
                                                getattr(type(active_ai), "generate_with_outcome", None)
                                            ):
                                                gen = active_ai.generate_with_outcome(schema_dict)
                                                ai_doc = gen.documentation
                                                ai_status = "generated" if ai_doc else "failed"
                                                ai_error = None if ai_doc else gen.error
                                            else:  # duck-typed service (no generate_with_outcome)
                                                ai_doc = active_ai.generate_table_documentation(
                                                    schema_dict
                                                )
                                                ai_status = "generated" if ai_doc else "failed"
                                                ai_error = (
                                                    None
                                                    if ai_doc
                                                    else getattr(active_ai, "last_error", None)
                                                )
                                            persist_status = ai_status
                                            persist_error = ai_error
                                            desc = desc.model_copy(
                                                update={
                                                    "ai_documentation": ai_doc,
                                                    "ai_generation_status": ai_status,
                                                    "ai_generation_error": ai_error,
                                                }
                                            )
                                    doc_record = None
                                    if store is not None and (save_metadata or options.formats):
                                        save_kwargs: Dict[str, Any] = dict(
                                            config_name=cfg,
                                            instance_name=inst,
                                            schema_name=sch.name,
                                            table_name=tbl.name,
                                            schema_description=schema_dict,
                                            ai_documentation=ai_doc,
                                            only_if_changed=only_if_changed,
                                            export_options=options,
                                            save_metadata=save_metadata,
                                        )
                                        if persist_status is not None:
                                            if _store_accepts(store, "ai_generation_status"):
                                                save_kwargs["ai_generation_status"] = persist_status
                                            if _store_accepts(store, "ai_generation_error"):
                                                save_kwargs["ai_generation_error"] = persist_error
                                        if isinstance(store, FileMetadataStore):
                                            save_kwargs["rebuild_index"] = False
                                        doc_record = store.save_table_metadata(**save_kwargs)
                                        saved_count += 1
                                    yield DescribeOutcome(
                                        config_name=cfg,
                                        instance_name=inst,
                                        schema_name=sch.name,
                                        table_name=tbl.name,
                                        description=desc,
                                        document=doc_record,
                                    )
                                except Exception as exc:
                                    if fail_fast:
                                        raise
                                    error_msg = f"{cfg}/{inst}/{sch.name}/{tbl.name}: {_safe_exc(exc)}"
                                    logger.warning(
                                        "Catalog: failed to describe {}.{}: {}",
                                        sch.name,
                                        tbl.name,
                                        _safe_exc(exc),
                                    )
                                    yield DescribeOutcome(
                                        config_name=cfg,
                                        instance_name=inst,
                                        schema_name=sch.name,
                                        table_name=tbl.name,
                                        error=error_msg,
                                    )
                except Exception as exc:
                    if fail_fast:
                        raise
                    error_msg = f"{cfg}: {_safe_exc(exc)}"
                    logger.warning("Catalog: error processing config {}: {}", cfg, _safe_exc(exc))
                    yield DescribeOutcome(
                        config_name=cfg,
                        instance_name=effective_instance or "",
                        schema_name=effective_schema or "",
                        table_name=effective_table or "",
                        error=error_msg,
                    )
        finally:
            if (
                saved_count > 0
                and isinstance(store, FileMetadataStore)
                and ExportFormat.OKF in options.formats
            ):
                try:
                    store.artifact_store.rebuild_okf_index()
                except Exception as exc:
                    logger.warning("Catalog: failed to rebuild OKF index: {}", exc)

    def describe(
        self,
        target: Optional[str] = None,
        instance: Optional[str] = None,
        schema: Optional[str] = None,
        table: Optional[str] = None,
        *,
        config_name: Optional[str] = None,
        instance_name: Optional[str] = None,
        schema_name: Optional[str] = None,
        table_name: Optional[str] = None,
        no_cache: bool = False,
        generate_ai_docs: bool = False,
        save_metadata: bool = False,
        only_if_changed: bool = False,
        export_options: Optional[ExportOptions] = None,
        fail_fast: bool = False,
        ai_service: Optional[AIDocumentationService] = None,
        metadata_store: Optional[BaseMetadataStore] = None,
    ) -> List[DescribeOutcome]:
        return list(
            self.iter_describe(
                target=target,
                instance=instance,
                schema=schema,
                table=table,
                config_name=config_name,
                instance_name=instance_name,
                schema_name=schema_name,
                table_name=table_name,
                no_cache=no_cache,
                generate_ai_docs=generate_ai_docs,
                save_metadata=save_metadata,
                only_if_changed=only_if_changed,
                export_options=export_options,
                fail_fast=fail_fast,
                ai_service=ai_service,
                metadata_store=metadata_store,
            )
        )

    def export(
        self,
        document: Dict[str, Any],
        formats: Sequence[str | ExportFormat] = ("markdown", "okf"),
        *,
        preformat: bool = True,
    ) -> None:
        store = self.metadata_store or get_metadata_store()
        parsed_formats = [
            f if isinstance(f, ExportFormat) else ExportFormat(f) for f in formats
        ]
        options = ExportOptions(formats=parsed_formats, preformat=preformat)
        if hasattr(store, "artifact_store"):
            store.artifact_store.export(document, options)
