"""Request model for async `irides-enrichment` jobs."""

from __future__ import annotations

from typing import List, Optional

from pydantic import Field

from irides_core import EnrichmentAgentOptionsMixin


class EnrichmentRequest(EnrichmentAgentOptionsMixin):
    paths: List[str] = Field(
        default_factory=list,
        description="Optional standalone Markdown directories or files (including database.md).",
    )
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
