"""Runtime options, target descriptors, and report models for irides-prism."""

from __future__ import annotations

from pathlib import Path
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

from irides_core import DatabaseOverviewDoc, TechnologyOverviewDoc


class PrismOptions(BaseModel):
    """Configuration options controlling repository discovery, rendering, AI, and PRs."""

    paths: List[str] = Field(default_factory=lambda: ["."])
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
    save_metadata: bool = False
    export_markdown: bool = False
    export_okf: bool = False


class ProjectTarget(BaseModel):
    """Resolved project directory within a local folder or Git repository."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    project_id: str
    root_path: Path
    repo_root: Path
    relative_path: str
    repository: Optional[str] = None


class FileWriteOutcome(BaseModel):
    """Result of writing (or checking) a generated database.md / technology.md file."""

    doc_type: Literal["database", "technology"]
    filename: str
    path: str
    status: Literal[
        "created",
        "updated",
        "unchanged",
        "conflict_unmanaged",
        "dry_run",
        "skipped",
    ]
    message: Optional[str] = None
    content_preview: Optional[str] = None


class PrOutcome(BaseModel):
    """Result of committing, pushing, and opening/updating a Pull/Merge Request."""

    status: Literal["created", "updated", "no_changes", "skipped", "failed"]
    provider: Optional[str] = None
    branch: Optional[str] = None
    base_branch: Optional[str] = None
    url: Optional[str] = None
    commit_sha: Optional[str] = None
    message: Optional[str] = None


class ProjectPrismResult(BaseModel):
    """Discovery and output summary for a single detected project."""

    project: str
    root_path: str
    relative_path: str
    mode: Literal["static", "ai"] = "static"
    ai_status: Literal["disabled", "applied", "skipped_no_api_key", "failed"] = "disabled"
    ai_error: Optional[str] = None
    database_doc: Optional[DatabaseOverviewDoc] = None
    technology_doc: Optional[TechnologyOverviewDoc] = None
    files: List[FileWriteOutcome] = Field(default_factory=list)
    catalog_exports: List[str] = Field(default_factory=list)


class PrismReport(BaseModel):
    """Top-level report returned by `run_prism` and `irides prism`."""

    ok: bool = True
    targets: List[ProjectPrismResult] = Field(default_factory=list)
    pull_requests: List[PrOutcome] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
