"""Pydantic options and report models for `irides-enrichment`."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class EnrichmentOptions(BaseModel):
    """Execution options for `irides-enrichment` (standalone or platform)."""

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


class EnrichmentTargetOutcome(BaseModel):
    """Result summary for a single enriched catalog record or standalone Markdown file."""

    kind: Literal["database_table", "database_md"]
    identifier: str
    status: Literal["updated", "unchanged", "dry_run", "skipped", "error"]
    wikilinks_count: int = 0
    explicit_relationships_count: int = 0
    implicit_relationships_count: int = 0
    linked_tables_count: int = 0
    tldr: Optional[str] = None
    path: Optional[str] = None
    reason: Optional[str] = None


class EnrichmentReport(BaseModel):
    """Structured summary returned by `run_enrichment`."""

    ok: bool = True
    mode: Literal["static", "ai"] = "static"
    database_tables_processed: int = 0
    database_md_processed: int = 0
    relationships_linked: int = 0
    implicit_relationships_inferred: int = 0
    catalog_links_created: int = 0
    ai_warnings: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    targets: List[EnrichmentTargetOutcome] = Field(default_factory=list)
