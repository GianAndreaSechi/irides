"""Runtime options, target descriptors, and report models for irides-prism."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_serializer

from irides_core import (
    PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
    PRISM_DISCOVERY_MAX_MAX_DEPTH,
    PRISM_DISCOVERY_MIN_MAX_DEPTH,
    DatabaseOverviewDoc,
    PrismAiOptionsMixin,
    TechnologyOverviewDoc,
)


class PrismOptions(PrismAiOptionsMixin):
    """Configuration options controlling repository discovery, rendering, AI, and PRs.

    The AI refinement and agentic-mode limits (``ai_*`` limits, ``agent*``) are inherited from
    :class:`irides_core.PrismAiOptionsMixin`, the single definition shared with the job scope and API request models.
    """

    paths: List[str] = Field(default_factory=lambda: ["."])
    mode: Literal["auto", "single", "monorepo"] = "auto"
    project_dirs: List[str] = Field(default_factory=list)
    #: Maximum directory depth for subproject discovery in auto/monorepo mode (1-8).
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
    save_metadata: bool = False
    export_markdown: bool = False
    export_okf: bool = False
    override_file: Optional[str] = None
    """Explicit override file (``--override-file``); applied to every project instead of its own ``irides.prism.yaml``."""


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


class AiRemoval(BaseModel):
    """An entry the AI asked to remove from the static result, with its stated reason."""

    kind: Literal["table", "technology"]
    name: str
    reason: str
    action: Literal["suggested", "downgraded"] = "suggested"
    """``suggested``: recorded as an ``ai_suggested_removal`` doubt; ``downgraded``: confidence lowered. Never deleted."""


class OverrideApplied(BaseModel):
    """What the curated override file (``irides.prism.yaml``) did to one project's documents."""

    file: str
    status: Literal["applied", "error"] = "applied"
    error: Optional[str] = None
    """Why the file was ignored (the generated documents were kept unchanged)."""
    added: int = 0
    changed: int = 0
    removed: int = 0
    doubts_resolved: int = 0
    removed_items: List[str] = Field(default_factory=list)
    unmatched: List[str] = Field(default_factory=list)
    """Rules that matched nothing (typos, entries the scan did not find)."""


class ProjectPrismResult(BaseModel):
    """Discovery and output summary for a single detected project."""

    project: str
    root_path: str
    relative_path: str
    mode: Literal["static", "ai"] = "static"
    ai_status: Literal["disabled", "applied", "skipped_no_api_key", "skipped_untrusted_config", "failed"] = "disabled"
    ai_error: Optional[str] = None
    ai_verified: int = 0
    """AI-added entries whose citation (path/line/quote) was verified against the source."""
    ai_unverified: int = 0
    """AI-added entries kept although unverified (--ai-keep-unverified)."""
    ai_dropped: int = 0
    """AI-added entries dropped because their citation could not be verified."""
    ai_removed: List[AiRemoval] = Field(default_factory=list)
    ai_notes: List[str] = Field(default_factory=list)
    """Non-fatal AI notes (partial map-reduce failures, ignored removals, dropped modules)."""
    agent_status: Literal[
        "disabled",
        "completed",
        "budget_exhausted",
        "timeout",
        "failed",
        "skipped_no_api_key",
        "skipped_untrusted_config",
    ] = "disabled"
    agent_steps: int = 0
    agent_tokens: int = 0
    agent_tool_calls: int = 0
    """Number of tool calls the agent made."""
    agent_error: Optional[str] = None
    suggested_rules: List[Dict[str, Any]] = Field(default_factory=list)
    """Candidate deterministic patterns proposed by the agent (validated; report only, never applied)."""
    override_applied: Optional[OverrideApplied] = None
    """Set only when an override file was found/given (omitted from the JSON report otherwise)."""
    database_doc: Optional[DatabaseOverviewDoc] = None
    technology_doc: Optional[TechnologyOverviewDoc] = None
    files: List[FileWriteOutcome] = Field(default_factory=list)
    catalog_exports: List[str] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_absent_override(self, handler: Any) -> Any:
        """Keep reports of projects without an override file byte-identical to the pre-override schema."""
        data = handler(self)
        if isinstance(data, dict) and data.get("override_applied") is None:
            data.pop("override_applied", None)
        return data


class PrismReport(BaseModel):
    """Top-level report returned by `run_prism` and `irides prism`."""

    ok: bool = True
    targets: List[ProjectPrismResult] = Field(default_factory=list)
    pull_requests: List[PrOutcome] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
