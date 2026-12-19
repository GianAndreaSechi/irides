"""Async job models for `irides-prism` repository discovery."""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

from .scan_job import ScanStatus

#: Canonical bounds for the subproject-discovery depth (shared by prism options, job scope, API request, CLI).
PRISM_DISCOVERY_DEFAULT_MAX_DEPTH = 5
PRISM_DISCOVERY_MIN_MAX_DEPTH = 1
PRISM_DISCOVERY_MAX_MAX_DEPTH = 8


class PrismAiOptionsMixin(BaseModel):
    """Optional AI refinement and agentic-mode controls shared by prism options, job scopes and API request models.

    ``None`` means "use the worker's ``PRISM_AI_*`` / ``PRISM_AGENT*`` environment / defaults".
    """

    ai_max_chars: Optional[int] = Field(default=None, gt=0, le=200_000)
    """Total characters of code excerpts sent to the model (env PRISM_AI_MAX_CHARS, default 16000)."""
    ai_max_files: Optional[int] = Field(default=None, gt=0, le=100)
    """Maximum number of files sent to the model (env PRISM_AI_MAX_FILES, default 12)."""
    ai_file_chars: Optional[int] = Field(default=None, gt=0, le=20_000)
    """Maximum characters of excerpt per file (env PRISM_AI_FILE_CHARS, default 2500)."""
    ai_strategy: Optional[Literal["single", "map-reduce"]] = None
    """``single`` (default) or ``map-reduce`` (env PRISM_AI_STRATEGY)."""
    ai_max_calls: Optional[int] = Field(default=None, gt=0, le=32)
    """Maximum number of map calls in map-reduce mode (env PRISM_AI_MAX_CALLS, default 8)."""
    ai_keep_unverified: Optional[bool] = None
    """Keep AI additions whose citation cannot be verified (low confidence, ``ai-unverified``); env PRISM_AI_KEEP_UNVERIFIED."""
    ai_temperature: Optional[float] = Field(default=None, ge=0, le=2)
    """Sampling temperature for prism AI calls (env PRISM_AI_TEMPERATURE, default 0)."""
    ai_max_tokens: Optional[int] = Field(default=None, gt=0, le=32_000)
    """Maximum completion tokens per AI call (env PRISM_AI_MAX_TOKENS / LITELLM_MAX_TOKENS, default 4096)."""
    agentic: Optional[bool] = None
    """Opt-in agentic mode (env PRISM_AGENTIC, default off); independent from ``use_ai``."""
    agent_max_steps: Optional[int] = Field(default=None, gt=0, le=50)
    """Maximum agent steps / tool-calling rounds (env PRISM_AGENT_MAX_STEPS, default 15)."""
    agent_timeout: Optional[float] = Field(default=None, gt=0, le=900)
    """Agent wall-clock timeout in seconds (env PRISM_AGENT_TIMEOUT, default 300)."""
    agent_max_tokens: Optional[int] = Field(default=None, gt=0, le=1_000_000)
    """Agent total token budget (env PRISM_AGENT_MAX_TOKENS, default 200000)."""
    agent_model: Optional[str] = None
    """Agent model (env LITELLM_AGENT_MODEL, falling back to LITELLM_MODEL)."""


class PrismJobScope(PrismAiOptionsMixin):
    """Execution parameters for an asynchronous `irides-prism` scan job."""

    paths: List[str] = Field(..., min_length=1)
    mode: Literal["auto", "single", "monorepo"] = "auto"
    project_dirs: List[str] = Field(default_factory=list)
    max_depth: int = Field(
        default=PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
        ge=PRISM_DISCOVERY_MIN_MAX_DEPTH,
        le=PRISM_DISCOVERY_MAX_MAX_DEPTH,
    )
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
