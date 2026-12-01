from unittest.mock import MagicMock, patch

from core.db_connector.models.enrichment_job import EnrichmentJobScope
from core.db_connector.storage import FileMetadataStore
from worker_enrichment.irides_enrichment_worker.main import (
    EnrichmentWorker,
    EnrichmentWorkerSettings,
)
from worker_enrichment.irides_enrichment_worker.services.enrichment_executor_service import (
    EnrichmentExecutorService,
)


def test_enrichment_executor_and_worker_poll(tmp_path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    md_store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    md_store.save_table_metadata(
        "cfg",
        "inst",
        "public",
        "items",
        {
            "instance_name": "inst",
            "schema_name": "public",
            "table_name": "items",
            "columns": [{"name": "id", "data_type": "int"}],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )

    job_store = MagicMock()
    svc = EnrichmentExecutorService(
        job_store,
        default_metadata_dir=str(meta_dir),
        default_export_dir=str(export_dir),
    )
    res = svc.execute("job-1", EnrichmentJobScope(), consumer_name="w1", message_id="1-0")
    assert res.count == 1
    assert res.errors == []
    job_store.heartbeat.assert_called_once()
    job_store.append_result.assert_called_once()

    # Worker poll loop test
    mock_store = MagicMock()
    scope_json = EnrichmentJobScope(use_ai=False).model_dump_json()
    mock_store.reclaim_abandoned.return_value = []
    mock_store.read_pending.return_value = [
        ("irides:enrichment:queue", [("1-0", {"job_id": "job-2", "scope_json": scope_json})])
    ]
    with patch(
        "worker_enrichment.irides_enrichment_worker.main.EnrichmentJobStore",
        return_value=mock_store,
    ):
        worker = EnrichmentWorker(
            EnrichmentWorkerSettings(
                stream_block_ms=10,
                default_metadata_dir=str(meta_dir),
                default_export_dir=str(export_dir),
            )
        )
        worker._poll()

    mock_store.mark_running.assert_called_once_with("job-2")
    mock_store.mark_completed.assert_called_once_with("job-2", 1)
    mock_store.ack.assert_called_once_with("1-0")
