"""
EnrichmentJobStore: Redis-backed persistence for async `irides-enrichment` jobs.

Keys used (all prefixed with CACHE_KEY_PREFIX env var):
  {prefix}:enrichment:job:{job_id}      -> Hash  (job metadata, flat string fields)
  {prefix}:enrichment:results:{job_id}  -> List  (serialized EnrichmentReport outcomes)
  {prefix}:enrichment:jobs              -> Sorted Set (job_id scored by creation timestamp)
  {prefix}:enrichment:queue             -> Stream (job messages for enrichment workers)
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
from irides_core.jobs.models.enrichment_job import EnrichmentJob, EnrichmentJobScope
from irides_core.jobs.models.scan_job import ScanStatus

ENRICHMENT_STREAM_KEY_SUFFIX = "enrichment:queue"
ENRICHMENT_JOB_KEY_SUFFIX = "enrichment:job"
ENRICHMENT_RESULTS_KEY_SUFFIX = "enrichment:results"
ENRICHMENT_JOBS_SET_SUFFIX = "enrichment:jobs"

ENRICHMENT_CONSUMER_GROUP = "enrichment-workers"
ENRICHMENT_RESULTS_TTL = int(os.getenv("SCAN_RESULTS_TTL_SECONDS", 86400 * 7))
ENRICHMENT_RECLAIM_MIN_IDLE_MS = int(os.getenv("WORKER_RECLAIM_MIN_IDLE_MS", 300000))
ENRICHMENT_MAX_DELIVERIES = int(os.getenv("WORKER_MAX_DELIVERIES", 3))


class EnrichmentJobStore(BaseStreamJobStore[EnrichmentJob, EnrichmentJobScope]):
    """Redis Stream queue and state persistence for asynchronous Enrichment workers."""

    STORE_LABEL = "EnrichmentJobStore"
    POISON_JOB_LABEL = "Enrichment job"
    STREAM_KEY_SUFFIX = ENRICHMENT_STREAM_KEY_SUFFIX
    JOB_KEY_SUFFIX = ENRICHMENT_JOB_KEY_SUFFIX
    RESULTS_KEY_SUFFIX = ENRICHMENT_RESULTS_KEY_SUFFIX
    JOBS_SET_SUFFIX = ENRICHMENT_JOBS_SET_SUFFIX
    CONSUMER_GROUP = ENRICHMENT_CONSUMER_GROUP
    RESULTS_TTL = ENRICHMENT_RESULTS_TTL

    @staticmethod
    def _to_fields(job: EnrichmentJob) -> Dict[str, str]:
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
    def _from_fields(fields: Dict[str, str]) -> EnrichmentJob:
        def _dt(val: str) -> Optional[datetime]:
            return datetime.fromisoformat(val) if val else None

        scope = EnrichmentJobScope.model_validate_json(fields["scope_json"])
        return EnrichmentJob(
            job_id=fields["job_id"],
            status=ScanStatus(fields["status"]),
            scope=scope,
            created_at=_dt(fields.get("created_at", "")) or datetime.now(timezone.utc),
            started_at=_dt(fields.get("started_at", "")),
            completed_at=_dt(fields.get("completed_at", "")),
            error=fields.get("error") or None,
            result_count=int(fields["result_count"]) if fields.get("result_count") else None,
        )

    def enqueue(self, scope: EnrichmentJobScope) -> EnrichmentJob:
        job = EnrichmentJob(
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
        logger.info(f"EnrichmentJobStore: Enqueued enrichment job {job.job_id}")
        return job
