"""Backward-compatible shim aliasing `core.db_connector.*` to canonical `irides_core.*` modules."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys
import types

import irides_core
from irides_core import (
    AIDocumentationService,
    AIGenerationOutcome,
    AmbiguousMetadataError,
    BaseConnector,
    BaseMetadataStore,
    CacheManager,
    Catalog,
    Column,
    ConfidenceLevel,
    ConfigService,
    ConnectorManager,
    CorruptedMetadataError,
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DescribeOutcome,
    DiscoveryPlugin,
    DocEvidence,
    DoubtEntry,
    DoubtKind,
    Provenance,
    EnrichmentAgentOptionsMixin,
    EnrichmentJob,
    EnrichmentJobScope,
    EnrichmentJobStore,
    EnrichmentMetadata,
    EnrichmentPlugin,
    ExportFormat,
    ExportOptions,
    FileArtifactStore,
    FileMetadataStore,
    ForeignKey,
    Index,
    InferredRelationship,
    Instance,
    IridesPlugin,
    JobStore,
    LLMJsonClient,
    ManifestEvidence,
    ManifestResource,
    ManifestValidationResult,
    MetadataStorageError,
    NullCacheManager,
    PLUGIN_ENTRY_POINT_GROUP,
    Partition,
    PrimaryKey,
    PrismJob,
    PrismAiOptionsMixin,
    PrismJobScope,
    PrismJobStore,
    ProjectManifest,
    RelationshipOrigin,
    ScanJob,
    ScanScope,
    ScanStatus,
    Schema,
    Table,
    TableDescription,
    TableUsageType,
    TechnologyEntry,
    TechnologyOverviewDoc,
    WikiLink,
    WikiLinkRelation,
    build_metadata_key,
    build_reverse_links,
    build_schema_description,
    discover_plugins,
    get_db_configurations,
    get_env_variables,
    get_metadata_store,
    is_irides_managed_markdown,
    list_plugin_names,
    load_plugin,
    load_project_manifest,
    mask_configurations,
    remove_target_configuration,
    save_target_configuration,
    set_env_variable,
    unset_env_variable,
    validate_project_manifest,
)

_MODULE_ALIASES = {
    "ai_service": "irides_core.ai.ai_service",
    "cache_manager": "irides_core.config.cache_manager",
    "config_service": "irides_core.config.config_service",
    "configurations": "irides_core.config.configurations",
    "storage": "irides_core.config.storage",
    "discovery_models": "irides_core.contracts.discovery_models",
    "enrichment_models": "irides_core.contracts.enrichment_models",
    "exporting": "irides_core.contracts.exporting",
    "exporting.artifact_store": "irides_core.contracts.exporting.artifact_store",
    "exporting.markdown": "irides_core.contracts.exporting.markdown",
    "exporting.models": "irides_core.contracts.exporting.models",
    "exporting.okf": "irides_core.contracts.exporting.okf",
    "exporting.preformatters": "irides_core.contracts.exporting.preformatters",
    "exporting.prism": "irides_core.contracts.exporting.prism",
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

for _legacy_rel, _canonical_name in _MODULE_ALIASES.items():
    _mod = importlib.import_module(_canonical_name)
    sys.modules[f"{__name__}.{_legacy_rel}"] = _mod
    if "." not in _legacy_rel:
        globals()[_legacy_rel] = _mod

# Legacy `core.db_connector.models` combined namespace shim
_models_shim = types.ModuleType(f"{__name__}.models")
_models_shim.__path__ = []  # type: ignore[attr-defined]
for _src in ("irides_core.db.models", "irides_core.jobs.models"):
    _loaded = importlib.import_module(_src)
    for _attr in getattr(_loaded, "__all__", ()):
        setattr(_models_shim, _attr, getattr(_loaded, _attr))

_MODEL_SUBMODULES = {
    "column": "irides_core.db.models.column",
    "instance": "irides_core.db.models.instance",
    "schema": "irides_core.db.models.schema",
    "table": "irides_core.db.models.table",
    "table_details": "irides_core.db.models.table_details",
    "scan_job": "irides_core.jobs.models.scan_job",
    "prism_job": "irides_core.jobs.models.prism_job",
    "enrichment_job": "irides_core.jobs.models.enrichment_job",
}

for _sub, _canonical in _MODEL_SUBMODULES.items():
    _submod = importlib.import_module(_canonical)
    sys.modules[f"{__name__}.models.{_sub}"] = _submod
    setattr(_models_shim, _sub, _submod)

sys.modules[f"{__name__}.models"] = _models_shim
models = _models_shim


class _LegacyConnectorAliasLoader(importlib.abc.Loader):
    def __init__(self, canonical_fullname: str):
        self.canonical_fullname = canonical_fullname

    def create_module(self, spec):  # type: ignore[override]
        return importlib.import_module(self.canonical_fullname)

    def exec_module(self, module):  # type: ignore[override]
        return None


class _LegacyConnectorAliasFinder(importlib.abc.MetaPathFinder):
    _PREFIX = "core.db_connector.connectors."

    def find_spec(self, fullname, path, target=None):  # type: ignore[override]
        if not fullname.startswith(self._PREFIX):
            return None
        suffix = fullname[len(self._PREFIX) :]
        if not suffix or "." in suffix:
            return None
        canonical = f"irides_core.db.connectors.{suffix}"
        if importlib.util.find_spec(canonical) is None:
            return None
        return importlib.util.spec_from_loader(fullname, _LegacyConnectorAliasLoader(canonical))


if not any(isinstance(finder, _LegacyConnectorAliasFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _LegacyConnectorAliasFinder())

__all__ = list(irides_core.__all__)

# irides_core also exports sub-package names (`ai`, `config`, ...): alias them so that
# `import core.db_connector.ai` / `from core.db_connector.contracts import X` work.
for _pkg in ("ai", "config", "contracts", "db", "jobs"):
    _pkg_mod = importlib.import_module(f"irides_core.{_pkg}")
    sys.modules[f"{__name__}.{_pkg}"] = _pkg_mod
    globals()[_pkg] = _pkg_mod

for _name in __all__:
    if _name not in globals():
        globals()[_name] = getattr(irides_core, _name)
