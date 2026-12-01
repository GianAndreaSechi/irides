from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from core.db_connector.models.enrichment_job import EnrichmentJob, EnrichmentJobScope
from core.db_connector.models.scan_job import ScanStatus


def _sample_job() -> EnrichmentJob:
    return EnrichmentJob(
        job_id="enrich-job-1",
        status=ScanStatus.PENDING,
        scope=EnrichmentJobScope(paths=["./docs"], use_ai=True),
        created_at=datetime.now(timezone.utc),
    )


def test_enrichment_api_endpoints_enqueue_poll_and_list():
    mock_svc = MagicMock()
    job = _sample_job()
    mock_svc.enqueue_run.return_value = job
    mock_svc.get_job.return_value = job
    mock_svc.get_job_results.return_value = [{"ok": True, "database_tables_processed": 4}]
    mock_svc.list_jobs.return_value = [job]

    with (
        patch("api.irides_api.main.CacheManager"),
        patch("api.irides_api.main.ConnectorManager"),
        patch("api.irides_api.main.ConfigService"),
        patch("api.irides_api.main.JobStore"),
    ):
        import api.irides_api.main as main_mod
        from api.irides_api.routers.enrichment_router import get_enrichment_service

        main_mod.app.dependency_overrides[get_enrichment_service] = lambda: mock_svc
        try:
            client = TestClient(main_mod.app)

            resp = client.post(
                "/api/v1/enrichment/run",
                json={"paths": ["./docs"], "use_ai": True},
            )
            assert resp.status_code == 202
            assert resp.json()["data"]["job_id"] == "enrich-job-1"

            resp_get = client.get("/api/v1/enrichment/run/enrich-job-1?include_results=true")
            assert resp_get.status_code == 200
            assert resp_get.json()["data"]["results"][0]["database_tables_processed"] == 4

            resp_list = client.get("/api/v1/enrichment/runs?limit=10")
            assert resp_list.status_code == 200
            assert len(resp_list.json()["data"]) == 1
        finally:
            main_mod.app.dependency_overrides.clear()
