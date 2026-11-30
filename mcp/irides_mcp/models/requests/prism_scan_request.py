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
