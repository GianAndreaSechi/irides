"""
Async Prism scan worker.

Listens on the Redis Stream (`{prefix}:prism:queue`) for repository discovery
jobs enqueued by the API, runs `irides-prism`, and stores results back in Redis.

Isolated from DB credentials and `worker/` (DB introspection worker).

Run:
    python -m worker_prism.irides_prism_worker.main
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import signal
import socket
from typing import Dict

from loguru import logger

from irides_core.config.configurations import ensure_dotenv_loaded
from irides_core import PrismJobScope, PrismJobStore
from worker_prism.irides_prism_worker.services.prism_executor_service import (
    PrismExecutorService,
)

ensure_dotenv_loaded()


@dataclass
class PrismWorkerSettings:
    redis_host: str = field(default_factory=lambda: os.getenv("REDIS_HOST", "localhost"))
    redis_port: int = field(default_factory=lambda: int(os.getenv("REDIS_PORT", 6379)))
    redis_db: int = field(default_factory=lambda: int(os.getenv("REDIS_DB", 0)))
    cache_prefix: str = field(default_factory=lambda: os.getenv("CACHE_KEY_PREFIX", "irides"))
    redis_socket_connect_timeout: float = field(
        default_factory=lambda: float(os.getenv("REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", 2))
    )
    stream_block_ms: int = field(default_factory=lambda: int(os.getenv("WORKER_STREAM_BLOCK_MS", 5000)))
    default_output_dir: str = field(default_factory=lambda: os.getenv("STORAGE_PRISM_DIR", "storage/prism"))
    consumer_name: str = field(default_factory=lambda: f"{socket.gethostname()}-{os.getpid()}")


class PrismScanWorker:
    """Redis Streams consumer executing `irides-prism` jobs."""

    def __init__(self, settings: PrismWorkerSettings):
        self.settings = settings
        self._running = False
        self.job_store = PrismJobStore(
            host=settings.redis_host,
            port=settings.redis_port,
            db=settings.redis_db,
            prefix=settings.cache_prefix,
            socket_connect_timeout=settings.redis_socket_connect_timeout,
        )
        self.executor = PrismExecutorService(
            self.job_store,
            default_output_dir=settings.default_output_dir or None,
        )

    def start(self) -> None:
        self._running = True
        signal.signal(signal.SIGTERM, self._handle_signal)
        signal.signal(signal.SIGINT, self._handle_signal)

        logger.info(
            f"PrismScanWorker started | consumer={self.settings.consumer_name} "
            f"| redis={self.settings.redis_host}:{self.settings.redis_port} "
            f"| output_dir={self.settings.default_output_dir}"
        )

        while self._running:
            self._poll()

        logger.info("PrismScanWorker stopped.")

    def _handle_signal(self, sig, _frame) -> None:
        logger.info(f"PrismScanWorker: received signal {sig}, shutting down…")
        self._running = False

    def _poll(self) -> None:
        for message_id, data in self.job_store.reclaim_abandoned(self.settings.consumer_name):
            self._process(message_id, data)

        messages = self.job_store.read_pending(
            self.settings.consumer_name,
            count=1,
            block_ms=self.settings.stream_block_ms,
        )
        if not messages:
            return

        for _stream, entries in messages:
            for message_id, data in entries:
                self._process(message_id, data)

    def _process(self, message_id: str, data: Dict[str, str]) -> None:
        job_id = data.get("job_id")
        if not job_id:
            logger.warning(f"PrismScanWorker: message {message_id} missing job_id — skipping")
            self.job_store.ack(message_id)
            return

        try:
            raw_scope = data.get("scope_json")
            if raw_scope:
                scope = PrismJobScope.model_validate_json(raw_scope)
            else:
                job = self.job_store.get_job(job_id)
                if job is None:
                    raise ValueError(f"Prism job '{job_id}' has no scope metadata.")
                scope = job.scope

            logger.info(
                f"PrismScanWorker: processing job {job_id} "
                f"[paths={scope.paths}, mode={scope.mode}, use_ai={scope.use_ai}, open_pr={scope.open_pr}]"
            )
            self.job_store.mark_running(job_id)

            result = self.executor.execute(
                job_id,
                scope,
                consumer_name=self.settings.consumer_name,
                message_id=message_id,
            )
            if result.errors:
                error_text = "; ".join(result.errors)
                if result.count > 0:
                    self.job_store.mark_partial(job_id, result.count, error_text)
                    logger.warning(
                        f"PrismScanWorker: job {job_id} partially completed — "
                        f"{result.count} project(s), {len(result.errors)} error(s)"
                    )
                else:
                    self.job_store.mark_failed(job_id, error_text)
                    logger.warning(f"PrismScanWorker: job {job_id} failed")
            else:
                self.job_store.mark_completed(job_id, result.count)
                logger.info(f"PrismScanWorker: job {job_id} completed — {result.count} project(s)")
        except Exception as exc:
            logger.exception(f"PrismScanWorker: job {job_id} failed: {exc}")
            try:
                self.job_store.mark_failed(job_id, str(exc))
            except Exception as mark_err:
                logger.error(f"PrismScanWorker: could not mark job {job_id} failed: {mark_err}")
        finally:
            try:
                self.job_store.ack(message_id)
            except Exception as ack_err:
                logger.error(f"PrismScanWorker: could not ack message {message_id}: {ack_err}")


def main() -> None:
    settings = PrismWorkerSettings()
    PrismScanWorker(settings).start()


if __name__ == "__main__":
    main()
