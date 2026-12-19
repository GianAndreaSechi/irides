"""
JobStore: Redis-backed persistence for async scan jobs.

Keys used (all prefixed with CACHE_KEY_PREFIX env var):
  {prefix}:scan:job:{job_id}      → Hash  (job metadata, flat string fields)
  {prefix}:scan:results:{job_id}  → List  (serialized TableDescription items)
  {prefix}:scan:jobs              → Sorted Set (job_id scored by creation timestamp)
  {prefix}:scan:queue             → Stream (job messages for workers)
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from typing import Any, Dict, Optional
import uuid

from loguru import logger

try:
    import redis
except ImportError:  # pragma: no cover
    redis = None  # type: ignore[assignment]

from irides_core.contracts.exporting import ExportOptions
from irides_core.jobs.base_stream_store import BaseStreamJobStore
from irides_core.jobs.models.scan_job import ScanJob, ScanScope, ScanStatus

STREAM_KEY_SUFFIX = "scan:queue"
JOB_KEY_SUFFIX = "scan:job"
RESULTS_KEY_SUFFIX = "scan:results"
RESULTS_INDEX_KEY_SUFFIX = "scan:results_idx"
JOBS_SET_SUFFIX = "scan:jobs"

CONSUMER_GROUP = "scan-workers"
RESULTS_TTL = int(os.getenv("SCAN_RESULTS_TTL_SECONDS", 86400 * 7))
DEFAULT_RECLAIM_MIN_IDLE_MS = int(os.getenv("WORKER_RECLAIM_MIN_IDLE_MS", 300000))
MAX_DELIVERIES = int(os.getenv("WORKER_MAX_DELIVERIES", 3))


class JobStore(BaseStreamJobStore[ScanJob, ScanScope]):
    """Redis Stream queue and state persistence for asynchronous DB introspection workers."""

    STORE_LABEL = "JobStore"
    POISON_JOB_LABEL = "Job"
    STREAM_KEY_SUFFIX = STREAM_KEY_SUFFIX
    JOB_KEY_SUFFIX = JOB_KEY_SUFFIX
    RESULTS_KEY_SUFFIX = RESULTS_KEY_SUFFIX
    JOBS_SET_SUFFIX = JOBS_SET_SUFFIX
    CONSUMER_GROUP = CONSUMER_GROUP
    RESULTS_TTL = RESULTS_TTL

    @staticmethod
    def _to_fields(job: ScanJob) -> Dict[str, str]:
        """Flatten a ScanJob into Redis Hash-compatible string fields."""
        def _str(val: Any) -> str:
            return val.isoformat() if isinstance(val, datetime) else (str(val) if val is not None else "")

        return {
            "job_id":           job.job_id,
            "status":           job.status.value,
            "config_name":      job.scope.config_name or "",
            "instance_name":    job.scope.instance_name or "",
            "schema_name":      job.scope.schema_name or "",
            "no_cache":         "true" if job.scope.no_cache else "false",
            "generate_ai_docs": "true" if job.scope.generate_ai_docs else "false",
            "save_metadata":    "true" if job.scope.save_metadata else "false",
            "only_if_changed":  "true" if job.scope.only_if_changed else "false",
            "export_formats":   json.dumps([item.value for item in job.scope.export_options.formats]),
            "export_preformat": "true" if job.scope.export_options.preformat else "false",
            "created_at":       _str(job.created_at),
            "started_at":       _str(job.started_at),
            "completed_at":     _str(job.completed_at),
            "error":            job.error or "",
            "result_count":     str(job.result_count) if job.result_count is not None else "",
        }

    @staticmethod
    def _from_fields(fields: Dict[str, str]) -> ScanJob:
        """Reconstruct a ScanJob from Redis Hash string fields."""
        def _dt(val: str) -> Optional[datetime]:
            return datetime.fromisoformat(val) if val else None

        export_options = ExportOptions()
        if "export_formats" in fields:
            export_options = ExportOptions(
                formats=json.loads(fields["export_formats"]),
                preformat=fields.get("export_preformat", "true") == "true",
            )
        elif "save_markdown" in fields:
            export_options = ExportOptions(
                formats=["markdown"] if fields["save_markdown"] == "true" else []
            )

        return ScanJob(
            job_id=fields["job_id"],
            status=ScanStatus(fields["status"]),
            scope=ScanScope(
                config_name=fields.get("config_name") or None,
                instance_name=fields.get("instance_name") or None,
                schema_name=fields.get("schema_name") or None,
                no_cache=fields.get("no_cache") == "true",
                generate_ai_docs=fields.get("generate_ai_docs") == "true",
                save_metadata=fields.get("save_metadata", "true") == "true",
                only_if_changed=fields.get("only_if_changed") == "true",
                export_options=export_options,
            ),
            created_at=_dt(fields.get("created_at", "")),
            started_at=_dt(fields.get("started_at", "")),
            completed_at=_dt(fields.get("completed_at", "")),
            error=fields.get("error") or None,
            result_count=int(fields["result_count"]) if fields.get("result_count") else None,
        )

    def _results_index_key(self, job_id: str) -> str:
        return self._k(f"{RESULTS_INDEX_KEY_SUFFIX}:{job_id}")

    def enqueue(self, scope: ScanScope) -> ScanJob:
        job = ScanJob(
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
            {
                "job_id":           job.job_id,
                "config_name":      fields["config_name"],
                "instance_name":    fields["instance_name"],
                "schema_name":      fields["schema_name"],
                "no_cache":         fields["no_cache"],
                "generate_ai_docs": fields["generate_ai_docs"],
                "save_metadata":    fields["save_metadata"],
                "only_if_changed":  fields["only_if_changed"],
                "export_formats":   fields["export_formats"],
                "export_preformat": fields["export_preformat"],
            },
        )
        logger.info(f"JobStore: Enqueued scan job {job.job_id} scope={scope}")
        return job

    @staticmethod
    def _result_identity(item: Dict[str, Any]) -> Optional[tuple]:
        table_name = item.get("table_name")
        if not table_name:
            return None
        return (
            item.get("config_name") or "",
            item.get("instance_name") or "",
            item.get("schema_name") or "",
            str(table_name),
        )

    def append_result(self, job_id: str, table_description_dict: Dict[str, Any]) -> None:
        results_key = self._results_key(job_id)
        index_key = self._results_index_key(job_id)
        serialized = json.dumps(table_description_dict)
        identity = self._result_identity(table_description_dict)
        if identity is not None and hasattr(self.r, "hget") and hasattr(self.r, "lset"):
            identity_field = json.dumps(identity)
            try:
                existing_idx = self.r.hget(index_key, identity_field)
                if existing_idx is not None:
                    pipe = self.r.pipeline()
                    pipe.lset(results_key, int(existing_idx), serialized)
                    pipe.expire(results_key, self.RESULTS_TTL)
                    pipe.expire(index_key, self.RESULTS_TTL)
                    pipe.execute()
                    return
                pipe = self.r.pipeline()
                pipe.rpush(results_key, serialized)
                pipe.expire(results_key, self.RESULTS_TTL)
                res = pipe.execute()
                list_len = int(res[0]) if res and isinstance(res[0], int) else 1
                idx = max(0, list_len - 1)
                pipe2 = self.r.pipeline()
                pipe2.hset(index_key, mapping={identity_field: str(idx)})
                pipe2.expire(index_key, self.RESULTS_TTL)
                pipe2.execute()
                return
            except Exception as e:
                logger.debug(f"JobStore: deduplication index update failed for {job_id}: {e}")

        pipe = self.r.pipeline()
        pipe.rpush(results_key, serialized)
        pipe.expire(results_key, self.RESULTS_TTL)
        pipe.execute()
