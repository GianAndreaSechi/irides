from unittest.mock import patch
import pytest


def test_canonical_domain_imports_and_backward_compatible_aliases():
    from irides_core.ai import AIDocumentationService, LLMJsonClient
    from irides_core.config import CacheManager, FileMetadataStore, NullCacheManager
    from irides_core.contracts import (
        DatabaseOverviewDoc,
        ExportOptions,
        ProjectManifest,
        TechnologyOverviewDoc,
    )
    from irides_core.db import Catalog, ConnectorManager
    from irides_core.jobs import JobStore, PrismJob, PrismJobScope, PrismJobStore, ScanJob, ScanScope

    import irides_core
    import irides_core.config.storage as canonical_storage
    import irides_core.storage as convenience_storage
    import core.db_connector.storage as legacy_storage
    import irides_core.db.connectors.sqlite as canonical_sqlite
    import core.db_connector.connectors.sqlite as legacy_sqlite
    import irides_core.jobs.models.prism_job as canonical_prism_job
    import core.db_connector.models.prism_job as legacy_prism_job

    assert Catalog is not None
    assert ConnectorManager is not None
    assert LLMJsonClient is not None
    assert AIDocumentationService is not None
    assert DatabaseOverviewDoc is not None
    assert TechnologyOverviewDoc is not None
    assert ExportOptions is not None
    assert ProjectManifest is not None
    assert FileMetadataStore is not None
    assert CacheManager is not None
    assert NullCacheManager is not None
    assert JobStore is not None
    assert PrismJobStore is not None
    assert PrismJob is not None
    assert PrismJobScope is not None
    assert ScanJob is not None
    assert ScanScope is not None

    assert irides_core.storage is canonical_storage
    assert convenience_storage is canonical_storage
    assert legacy_storage is canonical_storage
    assert legacy_sqlite is canonical_sqlite
    assert legacy_prism_job is canonical_prism_job


def test_optional_redis_graceful_degradation():
    from irides_core.config import cache_manager as cm_mod
    from irides_core.jobs import job_store as js_mod
    from irides_core.jobs import prism_job_store as pjs_mod

    with patch.object(cm_mod, "redis", None):
        cm = cm_mod.CacheManager(enabled=True)
        assert cm.redis_client is None
        assert cm.get_cached_data("any") is None

        null_cm = cm_mod.NullCacheManager()
        assert null_cm.redis_client is None

    with patch.object(js_mod, "redis", None):
        with pytest.raises(ImportError, match="irides-core\\[redis\\]"):
            js_mod.JobStore()

    with patch.object(pjs_mod, "redis", None):
        with pytest.raises(ImportError, match="irides-core\\[redis\\]"):
            pjs_mod.PrismJobStore()
