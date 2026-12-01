"""Canonical public package `irides_core` organized by domain (`ai`, `config`, `contracts`, `db`, `jobs`)."""

from __future__ import annotations

import importlib
import sys
import types

from irides_core.ai import AIDocumentationService, AIGenerationOutcome, LLMJsonClient
from irides_core.config import (
    AmbiguousMetadataError,
    BaseMetadataStore,
    CacheManager,
    ConfigService,
    CorruptedMetadataError,
    FileMetadataStore,
    MetadataStorageError,
    NullCacheManager,
    build_metadata_key,
    get_db_configurations,
    get_env_variables,
    get_metadata_store,
    mask_configurations,
    remove_target_configuration,
    save_target_configuration,
    set_env_variable,
    unset_env_variable,
)
from irides_core.contracts import (
    PLUGIN_ENTRY_POINT_GROUP,
    ConfidenceLevel,
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DiscoveryPlugin,
    DocEvidence,
    EnrichmentMetadata,
    EnrichmentPlugin,
    ExportFormat,
    ExportOptions,
    FileArtifactStore,
    InferredRelationship,
    IridesPlugin,
    ManifestEvidence,
    ManifestResource,
    ManifestValidationResult,
    ProjectManifest,
    RelationshipOrigin,
    TableUsageType,
    TechnologyEntry,
    TechnologyOverviewDoc,
    WikiLink,
    WikiLinkRelation,
    build_reverse_links,
    discover_plugins,
    is_irides_managed_markdown,
    list_plugin_names,
    load_plugin,
    load_project_manifest,
    validate_project_manifest,
)
from irides_core.db import (
    BaseConnector,
    Catalog,
    Column,
    ConnectorManager,
    DescribeOutcome,
    ForeignKey,
    Index,
    Instance,
    Partition,
    PrimaryKey,
    Schema,
    Table,
    TableDescription,
    build_schema_description,
)
from irides_core.jobs import (
    EnrichmentJob,
    EnrichmentJobScope,
    EnrichmentJobStore,
    JobStore,
    PrismJob,
    PrismJobScope,
    PrismJobStore,
    ScanJob,
    ScanScope,
    ScanStatus,
)

# Domain subpackages
ai = importlib.import_module("irides_core.ai")
config = importlib.import_module("irides_core.config")
contracts = importlib.import_module("irides_core.contracts")
db = importlib.import_module("irides_core.db")
jobs = importlib.import_module("irides_core.jobs")

# Flat convenience submodule aliases pointing to canonical domain module objects
_FLAT_SUBMODULE_ALIASES = {
    "ai_service": "irides_core.ai.ai_service",
    "cache_manager": "irides_core.config.cache_manager",
    "config_service": "irides_core.config.config_service",
    "configurations": "irides_core.config.configurations",
    "storage": "irides_core.config.storage",
    "discovery_models": "irides_core.contracts.discovery_models",
    "enrichment_models": "irides_core.contracts.enrichment_models",
    "exporting": "irides_core.contracts.exporting",
    "manifest": "irides_core.contracts.manifest",
    "plugins": "irides_core.contracts.plugins",
    "catalog": "irides_core.db.catalog",
    "connectors": "irides_core.db.connectors",
    "interface": "irides_core.db.interface",
    "manager": "irides_core.db.manager",
    "sql_utils": "irides_core.db.sql_utils",
    "enrichment_job_store": "irides_core.jobs.enrichment_job_store",
    "job_store": "irides_core.jobs.job_store",
    "prism_job_store": "irides_core.jobs.prism_job_store",
}

for _alias, _target in _FLAT_SUBMODULE_ALIASES.items():
    _mod = importlib.import_module(_target)
    sys.modules[f"{__name__}.{_alias}"] = _mod
    globals()[_alias] = _mod

# Combined `irides_core.models` convenience alias matching legacy `models` namespace
_models_mod = types.ModuleType(f"{__name__}.models")
_models_mod.__path__ = []  # type: ignore[attr-defined]
for _src in ("irides_core.db.models", "irides_core.jobs.models"):
    _loaded = importlib.import_module(_src)
    for _attr in getattr(_loaded, "__all__", ()):
        setattr(_models_mod, _attr, getattr(_loaded, _attr))
sys.modules[f"{__name__}.models"] = _models_mod
models = _models_mod

__all__ = [
    "AIDocumentationService",
    "AIGenerationOutcome",
    "AmbiguousMetadataError",
    "BaseConnector",
    "BaseMetadataStore",
    "CacheManager",
    "Catalog",
    "Column",
    "ConfidenceLevel",
    "ConfigService",
    "ConnectorManager",
    "CorruptedMetadataError",
    "DatabaseInstanceEntry",
    "DatabaseOverviewDoc",
    "DatabaseTableEntry",
    "DescribeOutcome",
    "DiscoveryPlugin",
    "DocEvidence",
    "EnrichmentJob",
    "EnrichmentJobScope",
    "EnrichmentJobStore",
    "EnrichmentMetadata",
    "EnrichmentPlugin",
    "ExportFormat",
    "ExportOptions",
    "FileArtifactStore",
    "FileMetadataStore",
    "ForeignKey",
    "Index",
    "InferredRelationship",
    "Instance",
    "IridesPlugin",
    "JobStore",
    "LLMJsonClient",
    "ManifestEvidence",
    "ManifestResource",
    "ManifestValidationResult",
    "MetadataStorageError",
    "NullCacheManager",
    "PLUGIN_ENTRY_POINT_GROUP",
    "Partition",
    "PrimaryKey",
    "PrismJob",
    "PrismJobScope",
    "PrismJobStore",
    "ProjectManifest",
    "RelationshipOrigin",
    "ScanJob",
    "ScanScope",
    "ScanStatus",
    "Schema",
    "Table",
    "TableDescription",
    "TableUsageType",
    "TechnologyEntry",
    "TechnologyOverviewDoc",
    "WikiLink",
    "WikiLinkRelation",
    "ai",
    "build_metadata_key",
    "build_reverse_links",
    "build_schema_description",
    "config",
    "contracts",
    "db",
    "discover_plugins",
    "get_db_configurations",
    "get_env_variables",
    "get_metadata_store",
    "is_irides_managed_markdown",
    "jobs",
    "list_plugin_names",
    "load_plugin",
    "load_project_manifest",
    "mask_configurations",
    "remove_target_configuration",
    "save_target_configuration",
    "set_env_variable",
    "unset_env_variable",
    "validate_project_manifest",
]
