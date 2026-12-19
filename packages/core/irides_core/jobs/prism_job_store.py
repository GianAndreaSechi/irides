"""
PrismJobStore: Redis-backed persistence for async `irides-prism` repository scan jobs.

Keys used (all prefixed with CACHE_KEY_PREFIX env var):
  {prefix}:prism:job:{job_id}      -> Hash  (job metadata, flat string fields)
  {prefix}:prism:results:{job_id}  -> List  (serialized ProjectPrismResult / repo outcomes)
  {prefix}:prism:jobs              -> Sorted Set (job_id scored by creation timestamp)
  {prefix}:prism:queue             -> Stream (job messages for prism workers)
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from typing import Any, Dict, Optional
import uuid

from loguru import logger

try:
    import redis
except ImportError:  # pragma: no cover
    redis = None  # type: ignore[assignment]

from irides_core.jobs.base_stream_store import BaseStreamJobStore
from irides_core.jobs.models.prism_job import PrismJob, PrismJobScope
from irides_core.jobs.models.scan_job import ScanStatus

PRISM_STREAM_KEY_SUFFIX = "prism:queue"
PRISM_JOB_KEY_SUFFIX = "prism:job"
PRISM_RESULTS_KEY_SUFFIX = "prism:results"
PRISM_JOBS_SET_SUFFIX = "prism:jobs"

PRISM_CONSUMER_GROUP = "prism-workers"
PRISM_RESULTS_TTL = int(os.getenv("SCAN_RESULTS_TTL_SECONDS", 86400 * 7))
PRISM_RECLAIM_MIN_IDLE_MS = int(os.getenv("WORKER_RECLAIM_MIN_IDLE_MS", 300000))
PRISM_MAX_DELIVERIES = int(os.getenv("WORKER_MAX_DELIVERIES", 3))


class PrismJobStore(BaseStreamJobStore[PrismJob, PrismJobScope]):
    """Redis Stream queue and state persistence for asynchronous Prism workers."""

    STORE_LABEL = "PrismJobStore"
    POISON_JOB_LABEL = "Prism job"
    STREAM_KEY_SUFFIX = PRISM_STREAM_KEY_SUFFIX
    JOB_KEY_SUFFIX = PRISM_JOB_KEY_SUFFIX
    RESULTS_KEY_SUFFIX = PRISM_RESULTS_KEY_SUFFIX
    JOBS_SET_SUFFIX = PRISM_JOBS_SET_SUFFIX
    CONSUMER_GROUP = PRISM_CONSUMER_GROUP
    RESULTS_TTL = PRISM_RESULTS_TTL

    @staticmethod
    def _to_fields(job: PrismJob) -> Dict[str, str]:
        def _str(val: Any) -> str:
            return val.isoformat() if isinstance(val, datetime) else (str(val) if val is not None else "")

        return {
            "job_id": job.job_id,
            "status": job.status.value,
            "scope_json": job.scope.model_dump_json(),
            "created_at": _str(job.created_at),
            "started_at": _str(job.started_at),
            "completed_at": _str(job.completed_at),
            "error": job.error or "",
            "result_count": str(job.result_count) if job.result_count is not None else "",
        }

    @staticmethod
    def _from_fields(fields: Dict[str, str]) -> PrismJob:
        def _dt(val: str) -> Optional[datetime]:
            return datetime.fromisoformat(val) if val else None

        scope = PrismJobScope.model_validate_json(fields["scope_json"])
        return PrismJob(
            job_id=fields["job_id"],
            status=ScanStatus(fields["status"]),
            scope=scope,
            created_at=_dt(fields.get("created_at", "")) or datetime.now(timezone.utc),
            started_at=_dt(fields.get("started_at", "")),
            completed_at=_dt(fields.get("completed_at", "")),
            error=fields.get("error") or None,
            result_count=int(fields["result_count"]) if fields.get("result_count") else None,
        )

    def enqueue(self, scope: PrismJobScope) -> PrismJob:
        job = PrismJob(
            job_id=str(uuid.uuid4()),
            status=ScanStatus.PENDING,
            scope=scope,
            created_at=datetime.now(timezone.utc),
        )
        fields = self._to_fields(job)
        self._enqueue_job_record(
            job.job_id,
            job.created_at,
            fields,
            {"job_id": job.job_id, "scope_json": fields["scope_json"]},
        )
        logger.info(f"PrismJobStore: Enqueued prism job {job.job_id} paths={scope.paths}")
        return job
