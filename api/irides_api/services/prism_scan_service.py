"""Service layer for enqueuing and polling async `irides-prism` scan jobs."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.db_connector.models.prism_job import PrismJob, PrismJobScope
from core.db_connector.prism_job_store import PrismJobStore


class PrismScanService:
    """Manages async `irides-prism` jobs via PrismJobStore."""

    def __init__(self, job_store: PrismJobStore):
        self.job_store = job_store

    def enqueue_scan(self, scope: PrismJobScope) -> PrismJob:
        if not scope.paths:
            raise ValueError("At least one path or repository URL is required.")
        return self.job_store.enqueue(scope)

    def get_job(self, job_id: str) -> Optional[PrismJob]:
        return self.job_store.get_job(job_id)

    def get_job_results(self, job_id: str) -> List[Dict[str, Any]]:
        return self.job_store.get_results(job_id)

    def list_jobs(self, limit: int = 50) -> List[PrismJob]:
        return self.job_store.list_jobs(limit)
