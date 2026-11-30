"""Async job models for `irides-prism` repository discovery."""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

from .scan_job import ScanStatus


class PrismJobScope(BaseModel):
    """Execution parameters for an asynchronous `irides-prism` scan job."""

    paths: List[str] = Field(..., min_length=1)
    mode: Literal["auto", "single", "monorepo"] = "auto"
    project_dirs: List[str] = Field(default_factory=list)
    output_dir: Optional[str] = None
    only: Literal["all", "database", "technology"] = "all"
    use_ai: bool = False
    ai_model: Optional[str] = None
    force: bool = False
    dry_run: bool = False
    open_pr: bool = False
    git_provider: Literal["auto", "github", "gitlab"] = "auto"
    base_branch: Optional[str] = None
    branch: str = "irides/docs-update"
    pr_title: Optional[str] = None
    pr_draft: bool = False
    save_metadata: bool = True
    export_markdown: bool = True
    export_okf: bool = True


class PrismJob(BaseModel):
    """Persisted status and metadata of an async `irides-prism` scan job."""

    job_id: str
    status: ScanStatus
    scope: PrismJobScope
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    result_count: Optional[int] = None
