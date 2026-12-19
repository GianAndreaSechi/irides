"""Request model for async `irides-prism` repository discovery scans."""

from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import Field

from irides_core import (
    PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
    PRISM_DISCOVERY_MAX_MAX_DEPTH,
    PRISM_DISCOVERY_MIN_MAX_DEPTH,
    PrismAiOptionsMixin,
)


class PrismScanRequest(PrismAiOptionsMixin):
    paths: List[str] = Field(..., min_length=1, description="Local paths or Git repository URLs to scan.")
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
