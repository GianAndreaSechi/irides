from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import redis
from fastapi.testclient import TestClient

from api.irides_api.routers.enrichment_router import get_enrichment_service
from api.irides_api.routers.prism_router import get_prism_scan_service
from api.irides_api.services.redis_health import check_redis_status


@pytest.fixture()
def api_client():
    with (
        patch("api.irides_api.main.CacheManager"),
        patch("api.irides_api.main.ConnectorManager"),
        patch("api.irides_api.main.ConfigService"),
        patch("api.irides_api.main.JobStore"),
    ):
        import api.irides_api.main as main_mod

        try:
            yield main_mod, TestClient(main_mod.app)
        finally:
            main_mod.app.dependency_overrides.clear()


def test_check_redis_status_reports_available_and_unavailable():
    mock_ok = MagicMock()
    mock_ok.ping.return_value = True
    with patch("api.irides_api.services.redis_health.redis.Redis", return_value=mock_ok):
        res_ok = check_redis_status(host="redis", port=6379, db=0)
    assert res_ok["available"] is True
    assert res_ok["async_enabled"] is True
    mock_ok.close.assert_called_once()

    mock_fail = MagicMock()
    mock_fail.ping.side_effect = redis.exceptions.ConnectionError("Connection refused")
    with patch("api.irides_api.services.redis_health.redis.Redis", return_value=mock_fail):
        res_fail = check_redis_status(host="redis", port=6379, db=0)
    assert res_fail["available"] is False
    assert res_fail["async_enabled"] is False
    assert "Redis" in res_fail["message"]
    assert "Connection refused" in res_fail["error"]
    mock_fail.close.assert_called_once()


def test_status_endpoint_reports_async_disabled_when_redis_offline(api_client):
    main_mod, client = api_client
    main_mod.app.dependency_overrides[main_mod.get_redis_status] = lambda: {
        "available": False,
        "async_enabled": False,
        "host": "redis",
        "port": 6379,
        "db": 0,
        "message": "Async operations require Redis.",
        "error": "Connection refused",
    }
    resp = client.get("/api/v1/status")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["async_enabled"] is False
    assert data["redis"]["available"] is False


def test_async_endpoints_return_503_with_clear_redis_message_on_redis_error(api_client):
    main_mod, client = api_client
    err = redis.exceptions.ConnectionError("Error 111 connecting to redis:6379. Connection refused.")

    mock_scan = MagicMock()
    mock_scan.enqueue_scan.side_effect = err
    mock_scan.list_jobs.side_effect = err

    mock_prism = MagicMock()
    mock_prism.enqueue_scan.side_effect = err

    mock_enrich = MagicMock()
    mock_enrich.enqueue_run.side_effect = err

    main_mod.app.dependency_overrides[main_mod.get_scan_service] = lambda: mock_scan
    main_mod.app.dependency_overrides[get_prism_scan_service] = lambda: mock_prism
    main_mod.app.dependency_overrides[get_enrichment_service] = lambda: mock_enrich

    for method, path, body in (
        ("POST", "/api/v1/scan", {"config_name": "mysql_dev"}),
        ("GET", "/api/v1/scans", None),
        ("POST", "/api/v1/prism/scan", {"paths": ["."]}),
        ("POST", "/api/v1/enrichment/run", {}),
    ):
        resp = client.post(path, json=body) if method == "POST" else client.get(path)
        assert resp.status_code == 503, f"Expected 503 for {method} {path}, got {resp.status_code}"
        detail = resp.json()["detail"].lower()
        assert "redis" in detail
        assert "async" in detail
