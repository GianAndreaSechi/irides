"""Pydantic options and report models for `irides-enrichment`."""

from __future__ import annotations

from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, model_serializer

from irides_core import EnrichmentAgentOptionsMixin


class EnrichmentOptions(EnrichmentAgentOptionsMixin):
    """Execution options for `irides-enrichment` (standalone or platform).

    The agentic-mode controls (``agentic``, ``agent_*``, ``ai_keep_unverified``) are inherited from
    :class:`irides_core.EnrichmentAgentOptionsMixin`, the single definition shared with the job scope and API models.
    """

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


_AGENT_REPORT_FIELDS = (
    "agent_status",
    "agent_steps",
    "agent_tokens",
    "agent_tool_calls",
    "agent_error",
    "agent_verified",
    "agent_unverified",
    "agent_dropped",
    "agent_notes",
)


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
    agent_verified: int = 0
    """Agent proposals (implicit FKs + database.md links) that passed deterministic verification and were applied."""
    agent_unverified: int = 0
    """Agent proposals kept although unverified (``--ai-keep-unverified``), flagged ``ai-unverified``."""
    agent_dropped: int = 0
    """Agent proposals dropped by verification."""
    agent_notes: List[str] = Field(default_factory=list)
    """Why proposals were dropped / ignored (redacted, capped)."""

    @model_serializer(mode="wrap")
    def _omit_disabled_agent_fields(self, handler: Any) -> Any:
        """Keep reports of runs without ``--agentic`` byte-identical to the pre-agent schema."""
        data = handler(self)
        if isinstance(data, dict) and data.get("agent_status") == "disabled":
            for key in _AGENT_REPORT_FIELDS:
                data.pop(key, None)
        return data
