"""Service layer for enqueuing and polling async `irides-enrichment` jobs."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from irides_core.jobs.enrichment_job_store import EnrichmentJobStore
from irides_core.jobs.models.enrichment_job import EnrichmentJob, EnrichmentJobScope


class EnrichmentService:
    """Manages async `irides-enrichment` jobs via EnrichmentJobStore."""

    def __init__(self, job_store: EnrichmentJobStore):
        self.job_store = job_store

    def enqueue_run(self, scope: EnrichmentJobScope) -> EnrichmentJob:
        return self.job_store.enqueue(scope)

    def get_job(self, job_id: str) -> Optional[EnrichmentJob]:
        return self.job_store.get_job(job_id)

    def get_job_results(self, job_id: str) -> List[Dict[str, Any]]:
        return self.job_store.get_results(job_id)

    def list_jobs(self, limit: int = 50) -> List[EnrichmentJob]:
        return self.job_store.list_jobs(limit)
