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
import json
import os
from typing import Any, Dict, List, Optional
import uuid

from loguru import logger

try:
    import redis
except ImportError:  # pragma: no cover
    redis = None  # type: ignore[assignment]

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


class EnrichmentJobStore:
    """Redis Stream queue and state persistence for asynchronous Enrichment workers."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        prefix: str = "irides",
        socket_connect_timeout: float = 2.0,
    ):
        if redis is None:
            raise ImportError(
                "The 'redis' package is required for EnrichmentJobStore. "
                "Install it with: pip install 'irides-core[redis]'"
            )
        self.prefix = prefix
        self.r = redis.Redis(
            host=host,
            port=port,
            db=db,
            decode_responses=True,
            socket_connect_timeout=socket_connect_timeout,
            health_check_interval=30,
        )
        self._ensure_stream_group()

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

    def _k(self, suffix: str) -> str:
        return f"{self.prefix}:{suffix}"

    def _job_key(self, job_id: str) -> str:
        return self._k(f"{ENRICHMENT_JOB_KEY_SUFFIX}:{job_id}")

    def _results_key(self, job_id: str) -> str:
        return self._k(f"{ENRICHMENT_RESULTS_KEY_SUFFIX}:{job_id}")

    def _stream_key(self) -> str:
        return self._k(ENRICHMENT_STREAM_KEY_SUFFIX)

    def _jobs_set_key(self) -> str:
        return self._k(ENRICHMENT_JOBS_SET_SUFFIX)

    def _ensure_stream_group(self) -> None:
        try:
            self.r.xgroup_create(
                self._stream_key(), ENRICHMENT_CONSUMER_GROUP, id="0", mkstream=True
            )
            logger.info(
                f"EnrichmentJobStore: Created consumer group '{ENRICHMENT_CONSUMER_GROUP}' on stream '{self._stream_key()}'"
            )
        except redis.exceptions.ResponseError as e:
            if "BUSYGROUP" in str(e):
                pass
            else:
                logger.error(f"EnrichmentJobStore: Could not create consumer group: {e}")
        except redis.exceptions.RedisError as e:
            logger.warning(
                f"EnrichmentJobStore: Redis not reachable during startup — stream group not created: {e}"
            )

    def enqueue(self, scope: EnrichmentJobScope) -> EnrichmentJob:
        job = EnrichmentJob(
            job_id=str(uuid.uuid4()),
            status=ScanStatus.PENDING,
            scope=scope,
            created_at=datetime.now(timezone.utc),
        )
        fields = self._to_fields(job)

        pipe = self.r.pipeline()
        pipe.hset(self._job_key(job.job_id), mapping=fields)
        pipe.expire(self._job_key(job.job_id), ENRICHMENT_RESULTS_TTL)
        pipe.zadd(self._jobs_set_key(), {job.job_id: job.created_at.timestamp()})
        pipe.zremrangebyscore(
            self._jobs_set_key(), "-inf", job.created_at.timestamp() - ENRICHMENT_RESULTS_TTL
        )
        pipe.expire(self._jobs_set_key(), ENRICHMENT_RESULTS_TTL)
        pipe.xadd(
            self._stream_key(),
            {
                "job_id": job.job_id,
                "scope_json": fields["scope_json"],
            },
        )
        pipe.execute()

        logger.info(f"EnrichmentJobStore: Enqueued enrichment job {job.job_id}")
        return job

    def mark_running(self, job_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.r.hset(
            self._job_key(job_id),
            mapping={
                "status": ScanStatus.RUNNING.value,
                "started_at": now,
                "heartbeat_at": now,
            },
        )

    def heartbeat(
        self,
        job_id: str,
        consumer_name: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        try:
            self.r.hset(self._job_key(job_id), mapping={"heartbeat_at": now})
            if consumer_name and message_id and hasattr(self.r, "xclaim"):
                self.r.xclaim(
                    self._stream_key(),
                    ENRICHMENT_CONSUMER_GROUP,
                    consumer_name,
                    min_idle_time=0,
                    message_ids=[message_id],
                    justid=True,
                )
        except Exception as e:
            logger.debug(f"EnrichmentJobStore: heartbeat failed for {job_id}: {e}")

    def mark_completed(self, job_id: str, result_count: int) -> None:
        self.r.hset(
            self._job_key(job_id),
            mapping={
                "status": ScanStatus.COMPLETED.value,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "result_count": str(result_count),
            },
        )

    def mark_partial(self, job_id: str, result_count: int, error: str) -> None:
        self.r.hset(
            self._job_key(job_id),
            mapping={
                "status": ScanStatus.PARTIAL.value,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "result_count": str(result_count),
                "error": error,
            },
        )

    def mark_failed(self, job_id: str, error: str) -> None:
        self.r.hset(
            self._job_key(job_id),
            mapping={
                "status": ScanStatus.FAILED.value,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "error": error,
            },
        )

    def append_result(self, job_id: str, result_dict: Dict[str, Any]) -> None:
        results_key = self._results_key(job_id)
        serialized = json.dumps(result_dict, default=str)
        pipe = self.r.pipeline()
        pipe.rpush(results_key, serialized)
        pipe.expire(results_key, ENRICHMENT_RESULTS_TTL)
        pipe.execute()

    def get_results(self, job_id: str) -> List[Dict[str, Any]]:
        raw = self.r.lrange(self._results_key(job_id), 0, -1)
        return [json.loads(item) for item in raw]

    def get_job(self, job_id: str) -> Optional[EnrichmentJob]:
        fields = self.r.hgetall(self._job_key(job_id))
        if not fields:
            return None
        return self._from_fields(fields)

    def list_jobs(self, limit: int = 50) -> List[EnrichmentJob]:
        job_ids = self.r.zrevrange(self._jobs_set_key(), 0, limit - 1)
        jobs: List[EnrichmentJob] = []
        for jid in job_ids:
            job = self.get_job(jid)
            if job:
                jobs.append(job)
        return jobs

    def read_pending(self, consumer_name: str, count: int = 1, block_ms: int = 5000):
        try:
            return self.r.xreadgroup(
                ENRICHMENT_CONSUMER_GROUP,
                consumer_name,
                {self._stream_key(): ">"},
                count=count,
                block=block_ms,
            )
        except redis.exceptions.RedisError as e:
            logger.warning(f"EnrichmentJobStore: read_pending failed: {e}")
            return []

    def reclaim_abandoned(
        self,
        consumer_name: str,
        min_idle_ms: int = ENRICHMENT_RECLAIM_MIN_IDLE_MS,
        count: int = 10,
        max_deliveries: int = ENRICHMENT_MAX_DELIVERIES,
    ) -> list:
        try:
            pending = self.r.xpending_range(
                self._stream_key(),
                ENRICHMENT_CONSUMER_GROUP,
                min="-",
                max="+",
                count=count,
            )
            if not pending:
                return []

            idle_ids = []
            poison_ids = []
            for p in pending:
                if p.get("name") == consumer_name:
                    continue
                if p.get("time_since_delivered", 0) < min_idle_ms:
                    continue
                times_delivered = p.get("times_delivered", 1)
                if max_deliveries and times_delivered > max_deliveries:
                    poison_ids.append(p["message_id"])
                else:
                    idle_ids.append(p["message_id"])

            if poison_ids:
                claimed_poison = self.r.xclaim(
                    self._stream_key(),
                    ENRICHMENT_CONSUMER_GROUP,
                    consumer_name,
                    min_idle_time=min_idle_ms,
                    message_ids=poison_ids,
                )
                for msg_id, data in claimed_poison or []:
                    job_id = (data or {}).get("job_id")
                    if job_id:
                        self.mark_failed(
                            job_id,
                            f"Enrichment job exceeded maximum delivery attempts ({max_deliveries}) and was aborted.",
                        )
                    self.ack(msg_id)
                    logger.error(
                        f"EnrichmentJobStore: quarantined poison message {msg_id} (job_id={job_id})"
                    )

            if not idle_ids:
                return []

            claimed = self.r.xclaim(
                self._stream_key(),
                ENRICHMENT_CONSUMER_GROUP,
                consumer_name,
                min_idle_time=min_idle_ms,
                message_ids=idle_ids,
            )
            if claimed:
                logger.info(
                    f"EnrichmentJobStore: reclaimed {len(claimed)} abandoned message(s)"
                )
            return claimed or []
        except Exception as e:
            logger.warning(f"EnrichmentJobStore: reclaim_abandoned failed: {e}")
            return []

    def ack(self, message_id: str) -> None:
        self.r.xack(self._stream_key(), ENRICHMENT_CONSUMER_GROUP, message_id)
        if hasattr(self.r, "xdel"):
            try:
                self.r.xdel(self._stream_key(), message_id)
            except Exception:
                pass
