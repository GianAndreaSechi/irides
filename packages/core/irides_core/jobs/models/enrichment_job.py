"""Async job models for `irides-enrichment`."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from .scan_job import ScanStatus


class EnrichmentJobScope(BaseModel):
    """Execution parameters for an asynchronous `irides-enrichment` job."""

    paths: List[str] = Field(default_factory=list)
    metadata_dir: Optional[str] = None
    export_dir: Optional[str] = None
    config_name: Optional[str] = None
    instance_name: Optional[str] = None
    include_database: bool = True
    include_prism_docs: bool = True
    use_ai: bool = False
    ai_model: Optional[str] = None
    dry_run: bool = False
    export_markdown: bool = True
    export_okf: bool = True
    preformat: bool = True


class EnrichmentJob(BaseModel):
    """Persisted status and metadata of an async `irides-enrichment` job."""

    job_id: str
    status: ScanStatus
    scope: EnrichmentJobScope
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    result_count: Optional[int] = None
