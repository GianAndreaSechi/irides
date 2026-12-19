"""Shared Redis Stream + Hash + Sorted-Set job store base for Irides async workers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import sys
from typing import Any, Dict, Generic, List, Optional, TypeVar

from loguru import logger

try:
    import redis as _default_redis
except ImportError:  # pragma: no cover
    _default_redis = None  # type: ignore[assignment]

from irides_core.jobs.models.scan_job import ScanStatus

TJob = TypeVar("TJob")
TScope = TypeVar("TScope")

DEFAULT_RESULTS_TTL = int(os.getenv("SCAN_RESULTS_TTL_SECONDS", 86400 * 7))
DEFAULT_RECLAIM_MIN_IDLE_MS = int(os.getenv("WORKER_RECLAIM_MIN_IDLE_MS", 300000))
DEFAULT_MAX_DELIVERIES = int(os.getenv("WORKER_MAX_DELIVERIES", 3))


class BaseStreamJobStore(Generic[TJob, TScope]):
    """Generic Redis Stream queue and state persistence for asynchronous Irides workers."""

    STORE_LABEL: str = "JobStore"
    POISON_JOB_LABEL: str = "Job"
    STREAM_KEY_SUFFIX: str = ""
    JOB_KEY_SUFFIX: str = ""
    RESULTS_KEY_SUFFIX: str = ""
    JOBS_SET_SUFFIX: str = ""
    CONSUMER_GROUP: str = ""
    RESULTS_TTL: int = DEFAULT_RESULTS_TTL

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        prefix: str = "irides",
        socket_connect_timeout: float = 2.0,
    ):
        redis_mod = getattr(sys.modules.get(self.__class__.__module__), "redis", _default_redis)
        if redis_mod is None:
            raise ImportError(
                f"The 'redis' package is required for {self.STORE_LABEL}. "
                "Install it with: pip install 'irides-core[redis]'"
            )
        self._redis = redis_mod
        self.prefix = prefix
        self.r = redis_mod.Redis(
            host=host,
            port=port,
            db=db,
            decode_responses=True,
            socket_connect_timeout=socket_connect_timeout,
            health_check_interval=30,
        )
        self._ensure_stream_group()

    # ------------------------------------------------------------------
    # Subclass serialization hooks
    # ------------------------------------------------------------------

    @staticmethod
    def _to_fields(job: TJob) -> Dict[str, str]:  # pragma: no cover - abstract
        raise NotImplementedError

    @staticmethod
    def _from_fields(fields: Dict[str, str]) -> TJob:  # pragma: no cover - abstract
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Key helpers
    # ------------------------------------------------------------------

    def _k(self, suffix: str) -> str:
        return f"{self.prefix}:{suffix}"

    def _job_key(self, job_id: str) -> str:
        return self._k(f"{self.JOB_KEY_SUFFIX}:{job_id}")

    def _results_key(self, job_id: str) -> str:
        return self._k(f"{self.RESULTS_KEY_SUFFIX}:{job_id}")

    def _stream_key(self) -> str:
        return self._k(self.STREAM_KEY_SUFFIX)

    def _jobs_set_key(self) -> str:
        return self._k(self.JOBS_SET_SUFFIX)

    # ------------------------------------------------------------------
    # Stream group & enqueue helper
    # ------------------------------------------------------------------

    def _ensure_stream_group(self) -> None:
        try:
            self.r.xgroup_create(self._stream_key(), self.CONSUMER_GROUP, id="0", mkstream=True)
            logger.info(
                f"{self.STORE_LABEL}: Created consumer group '{self.CONSUMER_GROUP}' on stream '{self._stream_key()}'"
            )
        except self._redis.exceptions.ResponseError as e:
            if "BUSYGROUP" in str(e):
                pass
            else:
                logger.error(f"{self.STORE_LABEL}: Could not create consumer group: {e}")
        except self._redis.exceptions.RedisError as e:
            logger.warning(
                f"{self.STORE_LABEL}: Redis not reachable during startup — stream group not created: {e}"
            )

    def _enqueue_job_record(
        self,
        job_id: str,
        created_at: datetime,
        fields: Dict[str, str],
        stream_payload: Dict[str, str],
    ) -> None:
        ttl = self.RESULTS_TTL
        pipe = self.r.pipeline()
        pipe.hset(self._job_key(job_id), mapping=fields)
        pipe.expire(self._job_key(job_id), ttl)
        pipe.zadd(self._jobs_set_key(), {job_id: created_at.timestamp()})
        pipe.zremrangebyscore(self._jobs_set_key(), "-inf", created_at.timestamp() - ttl)
        pipe.expire(self._jobs_set_key(), ttl)
        pipe.xadd(self._stream_key(), stream_payload)
        pipe.execute()

    # ------------------------------------------------------------------
    # Job status updates (used by workers)
    # ------------------------------------------------------------------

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
        """Update job heartbeat timestamp and optionally reset stream message idle time."""
        now = datetime.now(timezone.utc).isoformat()
        try:
            self.r.hset(self._job_key(job_id), mapping={"heartbeat_at": now})
            if consumer_name and message_id and hasattr(self.r, "xclaim"):
                self.r.xclaim(
                    self._stream_key(),
                    self.CONSUMER_GROUP,
                    consumer_name,
                    min_idle_time=0,
                    message_ids=[message_id],
                    justid=True,
                )
        except Exception as e:
            logger.debug(f"{self.STORE_LABEL}: heartbeat failed for {job_id}: {e}")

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

    # ------------------------------------------------------------------
    # Results & job retrieval
    # ------------------------------------------------------------------

    def append_result(self, job_id: str, result_dict: Dict[str, Any]) -> None:
        results_key = self._results_key(job_id)
        serialized = json.dumps(result_dict, default=str)
        pipe = self.r.pipeline()
        pipe.rpush(results_key, serialized)
        pipe.expire(results_key, self.RESULTS_TTL)
        pipe.execute()

    def get_results(self, job_id: str) -> List[Dict[str, Any]]:
        raw = self.r.lrange(self._results_key(job_id), 0, -1)
        return [json.loads(item) for item in raw]

    def get_job(self, job_id: str) -> Optional[TJob]:
        fields = self.r.hgetall(self._job_key(job_id))
        if not fields:
            return None
        return self._from_fields(fields)

    def list_jobs(self, limit: int = 50) -> List[TJob]:
        """Returns most recent `limit` jobs (newest first)."""
        job_ids = self.r.zrevrange(self._jobs_set_key(), 0, limit - 1)
        jobs: List[TJob] = []
        for jid in job_ids:
            job = self.get_job(jid)
            if job:
                jobs.append(job)
        return jobs

    # ------------------------------------------------------------------
    # Stream consumer (used by workers)
    # ------------------------------------------------------------------

    def read_pending(self, consumer_name: str, count: int = 1, block_ms: int = 5000):
        """Blocking read of new (undelivered) messages from the stream."""
        try:
            return self.r.xreadgroup(
                self.CONSUMER_GROUP,
                consumer_name,
                {self._stream_key(): ">"},
                count=count,
                block=block_ms,
            )
        except self._redis.exceptions.RedisError as e:
            logger.warning(f"{self.STORE_LABEL}: read_pending failed: {e}")
            return []

    def reclaim_abandoned(
        self,
        consumer_name: str,
        min_idle_ms: int = DEFAULT_RECLAIM_MIN_IDLE_MS,
        count: int = 10,
        max_deliveries: int = DEFAULT_MAX_DELIVERIES,
    ) -> list:
        """Reclaim messages delivered to a dead consumer; quarantine poison messages exceeding `max_deliveries`."""
        try:
            pending = self.r.xpending_range(
                self._stream_key(),
                self.CONSUMER_GROUP,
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
                    self.CONSUMER_GROUP,
                    consumer_name,
                    min_idle_time=min_idle_ms,
                    message_ids=poison_ids,
                )
                for msg_id, data in claimed_poison or []:
                    job_id = (data or {}).get("job_id")
                    if job_id:
                        self.mark_failed(
                            job_id,
                            f"{self.POISON_JOB_LABEL} exceeded maximum delivery attempts ({max_deliveries}) and was aborted.",
                        )
                    self.ack(msg_id)
                    logger.error(
                        f"{self.STORE_LABEL}: quarantined poison message {msg_id} (job_id={job_id})"
                    )

            if not idle_ids:
                return []

            claimed = self.r.xclaim(
                self._stream_key(),
                self.CONSUMER_GROUP,
                consumer_name,
                min_idle_time=min_idle_ms,
                message_ids=idle_ids,
            )
            if claimed:
                logger.info(f"{self.STORE_LABEL}: reclaimed {len(claimed)} abandoned message(s)")
            return claimed or []
        except Exception as e:
            logger.warning(f"{self.STORE_LABEL}: reclaim_abandoned failed: {e}")
            return []

    def ack(self, message_id: str) -> None:
        self.r.xack(self._stream_key(), self.CONSUMER_GROUP, message_id)
        if hasattr(self.r, "xdel"):
            try:
                self.r.xdel(self._stream_key(), message_id)
            except Exception:
                pass
