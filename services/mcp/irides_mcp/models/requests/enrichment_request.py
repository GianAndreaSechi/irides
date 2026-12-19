"""MCP request model for async `irides-enrichment` jobs."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class EnrichmentRequest(BaseModel):
    # NOTE: MCP does not depend on irides-core; the agentic-mode fields below duplicate
    # ``irides_core.EnrichmentAgentOptionsMixin`` (a parity test keeps names, types, defaults and bounds equal).
    paths: List[str] = Field(
        default_factory=list,
        description="Optional standalone Markdown files or directories (including database.md).",
    )
    metadata_dir: Optional[str] = Field(
        default=None,
        description="Optional STORAGE_METADATA_DIR override.",
    )
    export_dir: Optional[str] = Field(
        default=None,
        description="Optional STORAGE_EXPORT_DIR override.",
    )
    config_name: Optional[str] = Field(
        default=None,
        description="Filter catalog DB tables by configuration target name.",
    )
    instance_name: Optional[str] = Field(
        default=None,
        description="Filter catalog DB tables by database instance name.",
    )
    include_database: bool = Field(
        default=True,
        description="Enrich catalog/standalone DB table docs with base preformatters and PK/FK wikilinks.",
    )
    include_prism_docs: bool = Field(
        default=True,
        description="Enrich Prism/standalone database.md docs with preformatters and catalog wikilinks.",
    )
    use_ai: bool = Field(
        default=False,
        description="Enable opt-in LLM inference for implicit PK/FKs, missed links, and TL;DR.",
    )
    ai_model: Optional[str] = Field(
        default=None,
        description="Optional LiteLLM model override.",
    )
    dry_run: bool = Field(
        default=False,
        description="Compute enrichment preview without modifying stored files.",
    )
    export_markdown: bool = Field(
        default=True,
        description="Update derived Markdown exports.",
    )
    export_okf: bool = Field(
        default=True,
        description="Update derived OKF v0.2 exports and catalog index.md.",
    )
    preformat: bool = Field(
        default=True,
        description="Use deterministic essential record preformatting on DB table exports.",
    )
    agentic: Optional[bool] = Field(
        default=None,
        description="Opt-in agentic enrichment (read-only tool-calling agent proposing verified implicit FKs and "
        "database.md links); env ENRICH_AGENTIC, default off. Independent from use_ai.",
    )
    agent_max_steps: Optional[int] = Field(
        default=None, gt=0, le=50, description="Maximum agent steps (env ENRICH_AGENT_MAX_STEPS, default 15)."
    )
    agent_timeout: Optional[float] = Field(
        default=None, gt=0, le=900, description="Agent wall-clock timeout in seconds (env ENRICH_AGENT_TIMEOUT, default 300)."
    )
    agent_max_tokens: Optional[int] = Field(
        default=None, gt=0, le=1_000_000, description="Agent total token budget (env ENRICH_AGENT_MAX_TOKENS, default 200000)."
    )
    agent_model: Optional[str] = Field(
        default=None, description="Agent model (env LITELLM_AGENT_MODEL, falling back to LITELLM_MODEL)."
    )
    ai_keep_unverified: Optional[bool] = Field(
        default=None,
        description="Keep agent proposals whose evidence cannot be verified (flagged ai-unverified); env ENRICH_AI_KEEP_UNVERIFIED.",
    )
