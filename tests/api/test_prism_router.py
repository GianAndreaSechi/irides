from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from core.db_connector.models.prism_job import PrismJob, PrismJobScope
from core.db_connector.models.scan_job import ScanStatus


def _sample_job() -> PrismJob:
    return PrismJob(
        job_id="prism-job-1",
        status=ScanStatus.PENDING,
        scope=PrismJobScope(paths=["https://github.com/org/repo.git"], use_ai=False),
        created_at=datetime.now(timezone.utc),
    )


def test_prism_api_endpoints_enqueue_poll_and_list():
    mock_svc = MagicMock()
    job = _sample_job()
    mock_svc.enqueue_scan.return_value = job
    mock_svc.get_job.return_value = job
    mock_svc.get_job_results.return_value = [{"source": "https://github.com/org/repo.git", "ok": True}]
    mock_svc.list_jobs.return_value = [job]

    with (
        patch("api.irides_api.main.CacheManager"),
        patch("api.irides_api.main.ConnectorManager"),
        patch("api.irides_api.main.ConfigService"),
        patch("api.irides_api.main.JobStore"),
    ):
        import api.irides_api.main as main_mod
        from api.irides_api.routers.prism_router import get_prism_scan_service

        main_mod.app.dependency_overrides[get_prism_scan_service] = lambda: mock_svc
        try:
            client = TestClient(main_mod.app)

            resp = client.post(
                "/api/v1/prism/scan",
                json={"paths": ["https://github.com/org/repo.git"], "mode": "auto"},
            )
            assert resp.status_code == 202
            assert resp.json()["data"]["job_id"] == "prism-job-1"

            resp_get = client.get("/api/v1/prism/scan/prism-job-1?include_results=true")
            assert resp_get.status_code == 200
            assert resp_get.json()["data"]["results"][0]["ok"] is True

            resp_list = client.get("/api/v1/prism/scans")
            assert resp_list.status_code == 200
            assert len(resp_list.json()["data"]) == 1

            mock_svc.get_job.return_value = None
            resp_404 = client.get("/api/v1/prism/scan/missing")
            assert resp_404.status_code == 404
        finally:
            main_mod.app.dependency_overrides.pop(get_prism_scan_service, None)
