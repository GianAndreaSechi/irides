from unittest.mock import MagicMock, patch

from core.db_connector.models.prism_job import PrismJobScope
from irides_prism.models import FileWriteOutcome, PrismReport, ProjectPrismResult
from worker_prism.irides_prism_worker.main import PrismScanWorker, PrismWorkerSettings
from worker_prism.irides_prism_worker.services.prism_executor_service import (
    PrismExecutorService,
)


def _ok_report(project: str) -> PrismReport:
    return PrismReport(
        ok=True,
        targets=[
            ProjectPrismResult(
                project=project,
                root_path=f"/tmp/{project}",
                relative_path=".",
                files=[
                    FileWriteOutcome(
                        doc_type="database",
                        filename="database.md",
                        path=f"/tmp/out/{project}/database.md",
                        status="created",
                    )
                ],
            )
        ],
    )


def test_prism_executor_processes_multi_repo_and_uses_default_output_dir():
    job_store = MagicMock()
    svc = PrismExecutorService(job_store, default_output_dir="/vault/prism")
    scope = PrismJobScope(paths=["/repos/a", "/repos/b"])

    with patch(
        "worker_prism.irides_prism_worker.services.prism_executor_service.run_prism",
        side_effect=[_ok_report("a"), _ok_report("b")],
    ) as mock_run:
        res = svc.execute("job-1", scope, consumer_name="w1", message_id="1-0")

    assert res.count == 2
    assert res.errors == []
    assert job_store.append_result.call_count == 2
    assert job_store.heartbeat.call_count == 2
    assert mock_run.call_args_list[0].args[0].output_dir == "/vault/prism"
    assert mock_run.call_args_list[1].args[0].output_dir == "/vault/prism"


def test_prism_executor_isolates_repo_failure():
    job_store = MagicMock()
    svc = PrismExecutorService(job_store)
    scope = PrismJobScope(paths=["/repos/bad", "/repos/good"])

    with patch(
        "worker_prism.irides_prism_worker.services.prism_executor_service.run_prism",
        side_effect=[RuntimeError("clone failed"), _ok_report("good")],
    ):
        res = svc.execute("job-2", scope)

    assert res.count == 1
    assert len(res.errors) == 1
    assert "clone failed" in res.errors[0]


def test_prism_worker_process_updates_job_status_and_acks():
    with patch("worker_prism.irides_prism_worker.main.PrismJobStore") as mock_store_cls:
        mock_store = mock_store_cls.return_value
        worker = PrismScanWorker(PrismWorkerSettings(default_output_dir="/vault/prism"))
        worker.executor = MagicMock()
        worker.executor.execute.return_value = MagicMock(count=2, errors=[])

        scope_json = PrismJobScope(paths=["/repos/a", "/repos/b"]).model_dump_json()
        worker._process("10-0", {"job_id": "job-10", "scope_json": scope_json})

        mock_store.mark_running.assert_called_once_with("job-10")
        mock_store.mark_completed.assert_called_once_with("job-10", 2)
        mock_store.ack.assert_called_once_with("10-0")

        # Partial outcome
        mock_store.reset_mock()
        worker.executor.execute.return_value = MagicMock(count=1, errors=["repo-b failed"])
        worker._process("11-0", {"job_id": "job-11", "scope_json": scope_json})
        mock_store.mark_partial.assert_called_once_with("job-11", 1, "repo-b failed")
        mock_store.ack.assert_called_once_with("11-0")
