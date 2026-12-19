"""MCP request model for async `irides-prism` repository discovery scans."""

from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class PrismScanRequest(BaseModel):
    paths: List[str] = Field(
        ...,
        min_length=1,
        description="One or more Git repository URLs or local paths to scan.",
    )
    mode: Literal["auto", "single", "monorepo"] = Field(
        default="auto",
        description="Project layout mode: auto, single, or monorepo.",
    )
    project_dirs: List[str] = Field(
        default_factory=list,
        description="Optional explicit subproject directories within a monorepo.",
    )
    # Literals mirror irides_core.PRISM_DISCOVERY_{DEFAULT,MIN,MAX}_MAX_DEPTH (this package does not import irides_core).
    max_depth: int = Field(
        default=5,
        ge=1,
        le=8,
        description="Maximum directory depth for subproject discovery in auto/monorepo mode.",
    )
    output_dir: Optional[str] = Field(
        default=None,
        description="Optional central vault directory where <project>/database.md and technology.md are stored.",
    )
    only: Literal["all", "database", "technology"] = Field(
        default="all",
        description="Generate both files ('all') or only 'database' / 'technology'.",
    )
    use_ai: bool = Field(
        default=False,
        description="Enable optional 2-stage AI refinement via LiteLLM when an API key is configured.",
    )
    ai_model: Optional[str] = Field(
        default=None,
        description="Optional LiteLLM model override.",
    )
    ai_max_chars: Optional[int] = Field(default=None, gt=0, le=200_000, description="Total characters of code excerpts sent to the AI.")
    ai_max_files: Optional[int] = Field(default=None, gt=0, le=100, description="Maximum number of files sent to the AI.")
    ai_file_chars: Optional[int] = Field(default=None, gt=0, le=20_000, description="Maximum excerpt characters per file.")
    ai_strategy: Optional[Literal["single", "map-reduce"]] = Field(
        default=None, description="AI strategy: single call or per-module map-reduce."
    )
    ai_max_calls: Optional[int] = Field(default=None, gt=0, le=32, description="Maximum per-module calls in map-reduce mode.")
    ai_keep_unverified: Optional[bool] = Field(
        default=None,
        description="Keep AI additions whose citation cannot be verified (low confidence). Unsafe for untrusted repositories.",
    )
    ai_temperature: Optional[float] = Field(default=None, ge=0, le=2, description="AI sampling temperature (default 0).")
    ai_max_tokens: Optional[int] = Field(default=None, gt=0, le=32_000, description="Maximum completion tokens per AI call.")
    agentic: Optional[bool] = Field(
        default=None,
        description="Opt-in agentic mode: a bounded tool-calling agent investigates the repository (read-only). Default off (worker PRISM_AGENTIC).",
    )
    agent_max_steps: Optional[int] = Field(default=None, gt=0, le=50, description="Maximum agent steps (default 15).")
    agent_timeout: Optional[float] = Field(default=None, gt=0, le=900, description="Agent wall-clock timeout in seconds (default 300).")
    agent_max_tokens: Optional[int] = Field(default=None, gt=0, le=1_000_000, description="Agent total token budget (default 200000).")
    agent_model: Optional[str] = Field(default=None, description="Model for the agent (default LITELLM_AGENT_MODEL, then LITELLM_MODEL).")
    force: bool = Field(
        default=False,
        description="Overwrite pre-existing database.md/technology.md even if not managed by Irides.",
    )
    dry_run: bool = Field(
        default=False,
        description="Preview results without writing files or pushing PRs.",
    )
    open_pr: bool = Field(
        default=False,
        description="Commit generated files on a branch, push, and open/update a GitHub or GitLab PR.",
    )
    git_provider: Literal["auto", "github", "gitlab"] = Field(
        default="auto",
        description="Git hosting provider override: auto, github, or gitlab.",
    )
    base_branch: Optional[str] = Field(
        default=None,
        description="Target base branch for Pull/Merge Request.",
    )
    branch: str = Field(
        default="irides/docs-update",
        description="Branch name for commits and Pull/Merge Requests.",
    )
    pr_title: Optional[str] = Field(
        default=None,
        description="Optional custom commit message and PR title.",
    )
    pr_draft: bool = Field(
        default=False,
        description="Open Pull/Merge Request as draft.",
    )
    save_metadata: bool = Field(
        default=True,
        description="Persist canonical Prism JSON metadata under STORAGE_METADATA_DIR.",
    )
    export_markdown: bool = Field(
        default=True,
        description="Export Markdown documents under STORAGE_EXPORT_DIR/markdown/prism.",
    )
    export_okf: bool = Field(
        default=True,
        description="Export OKF v0.2 catalog concepts and update index.md.",
    )
