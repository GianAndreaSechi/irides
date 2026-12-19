"""Async job models for `irides-enrichment`."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from .scan_job import ScanStatus


class EnrichmentAgentOptionsMixin(BaseModel):
    """Optional agentic-mode controls shared by enrichment options, job scopes and API request models.

    ``None`` means "use the worker's ``ENRICH_AGENT*`` / ``ENRICH_AI_KEEP_UNVERIFIED`` environment / defaults".
    """

    agentic: Optional[bool] = None
    """Opt-in agentic enrichment (env ENRICH_AGENTIC, default off); independent from ``use_ai``."""
    agent_max_steps: Optional[int] = Field(default=None, gt=0, le=50)
    """Maximum agent steps / tool-calling rounds (env ENRICH_AGENT_MAX_STEPS, default 15)."""
    agent_timeout: Optional[float] = Field(default=None, gt=0, le=900)
    """Agent wall-clock timeout in seconds (env ENRICH_AGENT_TIMEOUT, default 300)."""
    agent_max_tokens: Optional[int] = Field(default=None, gt=0, le=1_000_000)
    """Agent total token budget (env ENRICH_AGENT_MAX_TOKENS, default 200000)."""
    agent_model: Optional[str] = None
    """Agent model (env LITELLM_AGENT_MODEL, falling back to LITELLM_MODEL)."""
    ai_keep_unverified: Optional[bool] = None
    """Keep agent proposals whose evidence cannot be verified (``ai-unverified``); env ENRICH_AI_KEEP_UNVERIFIED."""


class EnrichmentJobScope(EnrichmentAgentOptionsMixin):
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
