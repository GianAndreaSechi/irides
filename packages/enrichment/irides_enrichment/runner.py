"""Orchestration runner for `irides-enrichment`."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from irides_core.ai.agent_settings import AgentSettings, resolve_agent_settings
from irides_core.ai.env_guard import ignore_env_keys, untrusted_config_block
from irides_core.config import ensure_dotenv_loaded, llm_keys_from_cwd_dotenv
from irides_core.config.storage import FileMetadataStore
from irides_core.contracts.enrichment_models import EnrichmentMetadata
from irides_core.contracts.exporting.models import ExportFormat, ExportOptions

from .agentic import AgentEnrichOutcome, run_agentic_enrichment
from .database_md_linker import DatabaseDocNode, link_database_md_docs
from .db_linker import TableNode, link_database_tables
from .models import EnrichmentOptions, EnrichmentReport, EnrichmentTargetOutcome
from .preformatter import (
    compose_markdown_document,
    ensure_base_frontmatter,
    render_standalone_enrichment_section,
    upsert_enrichment_section,
    write_atomic,
)


def _export_options_from(options: EnrichmentOptions) -> ExportOptions:
    formats: List[ExportFormat] = []
    if options.export_markdown:
        formats.append(ExportFormat.MARKDOWN)
    if options.export_okf:
        formats.append(ExportFormat.OKF)
    return ExportOptions(formats=formats, preformat=options.preformat)


def _table_enrichment_payload(
    node: TableNode, *, enriched_at: str, mode: str
) -> Dict[str, Any]:
    return EnrichmentMetadata(
        enriched_at=enriched_at,
        mode=mode,  # type: ignore[arg-type]
        tldr=node.tldr,
        wikilinks=node.wikilinks,
        explicit_relationships=node.explicit_relationships,
        implicit_relationships=node.implicit_relationships,
        used_by=node.used_by,
    ).model_dump(exclude_none=True)


def _database_md_enrichment_payload(
    doc: DatabaseDocNode, *, enriched_at: str, mode: str
) -> Dict[str, Any]:
    return EnrichmentMetadata(
        enriched_at=enriched_at,
        mode=mode,  # type: ignore[arg-type]
        tldr=doc.tldr,
        wikilinks=doc.wikilinks,
        linked_tables=doc.linked_tables,
    ).model_dump(exclude_none=True)


def _render_standalone_db_bullets(node: TableNode) -> List[str]:
    lines: List[str] = []
    for rel in node.explicit_relationships:
        lines.append(
            f"- FK `{rel.source_column}` -> {rel.target_wikilink} (`{rel.target_column}`)"
        )
    for rel in node.implicit_relationships:
        reason = f" — {rel.reason}" if rel.reason else ""
        lines.append(
            f"- Implicit FK `{rel.source_column}` -> {rel.target_wikilink} (`{rel.target_column}`, {rel.origin}, {rel.confidence}){reason}"
        )
    for wl in node.wikilinks:
        if wl.relation == "pk_referenced_by":
            via = f" via `{wl.source_column}`" if wl.source_column else ""
            lines.append(f"- Referenced by {wl.to_wikilink()}{via}")
        elif wl.relation == "used_by_project":
            lines.append(f"- Used by {wl.to_wikilink()}")
        elif wl.relation in {"instance", "schema"}:
            lines.append(f"- {wl.relation}: {wl.to_wikilink()}")
    return lines


def _render_standalone_database_md_bullets(doc: DatabaseDocNode) -> List[str]:
    lines: List[str] = []
    for wl in doc.wikilinks:
        reason = f" — {wl.reason}" if wl.reason else ""
        lines.append(f"- {wl.relation}: {wl.to_wikilink()}{reason}")
    return lines


def resolve_enrichment_agent_settings(options: EnrichmentOptions) -> AgentSettings:
    """Agent settings of a run: option/CLI > ``ENRICH_AGENT*`` env > defaults. Raises ``ValueError``."""
    return resolve_agent_settings(
        "ENRICH",
        agentic=options.agentic,
        max_steps=options.agent_max_steps,
        timeout=options.agent_timeout,
        max_tokens=options.agent_max_tokens,
        model=options.agent_model,
        keep_unverified=options.ai_keep_unverified,
    )


def _agent_stage(
    options: EnrichmentOptions,
    settings: AgentSettings,
    store: FileMetadataStore,
    standalone_paths: List[Path],
    db_nodes: List[Any],
    docs: List[DatabaseDocNode],
    warnings: List[str],
    completion_fn: Optional[Callable[..., Any]],
) -> AgentEnrichOutcome:
    """Run the agent under the untrusted-``.env`` guard; every failure leaves the deterministic result untouched."""
    ensure_dotenv_loaded()  # load once so the provenance of env variables is known before the guard checks it
    if not (os.environ.get("IRIDES_LLM_API_BASE_ALLOWLIST") or "").strip():
        warnings.append(
            "--agentic: IRIDES_LLM_API_BASE_ALLOWLIST is not set; set it to the allowed LLM host(s) so that "
            "catalog metadata can only be sent to an endpoint you approved."
        )
    # A .env located inside the enrichment inputs (metadata dir, given paths) is untrusted for LLM routing/credentials.
    untrusted: List[str] = []
    for root in [store.base_dir, *standalone_paths]:
        try:
            base = root if root.is_dir() else root.parent
            untrusted.extend(llm_keys_from_cwd_dotenv(base))
        except OSError:
            continue
    untrusted = sorted(set(untrusted))
    if untrusted:
        warnings.append(
            f"ignoring {', '.join(untrusted)} loaded from a .env inside the enrichment inputs (untrusted); "
            "using the process environment / --env-file only."
        )
    with ignore_env_keys(untrusted):
        blocked = untrusted_config_block(untrusted)
        if blocked:
            outcome = AgentEnrichOutcome("skipped_untrusted_config", blocked)
        else:
            outcome = run_agentic_enrichment(
                db_nodes,
                docs,
                settings=settings,
                want_fks=options.include_database,
                want_links=options.include_prism_docs,
                completion_fn=completion_fn,
            )
    if outcome.status == "skipped_untrusted_config":
        warnings.append(f"agent step skipped: {outcome.error}")
    elif outcome.status == "skipped_no_api_key":
        warnings.append("agentic mode requested (--agentic) but no API key is configured; kept the deterministic result.")
    elif outcome.status != "completed":
        warnings.append(f"agent {outcome.status} ({outcome.error}); kept the deterministic result.")
    return outcome


def _agent_report_fields(outcome: Optional[AgentEnrichOutcome]) -> Dict[str, Any]:
    if outcome is None:
        return {}
    return {
        "agent_status": outcome.status,
        "agent_steps": outcome.steps,
        "agent_tokens": outcome.tokens_used,
        "agent_tool_calls": outcome.tool_calls,
        "agent_error": outcome.error,
        "agent_verified": outcome.verified,
        "agent_unverified": outcome.unverified,
        "agent_dropped": outcome.dropped,
        "agent_notes": outcome.notes,
    }


def run_enrichment(
    options: EnrichmentOptions, *, completion_fn: Optional[Callable[..., Any]] = None
) -> EnrichmentReport:
    """Execute DB PK/FK linking and `database.md` catalog enrichment.

    ``completion_fn`` optionally replaces ``litellm.completion`` for the agentic stage (tests / alternative clients)."""
    agent_settings = resolve_enrichment_agent_settings(options)  # fail fast on invalid limits
    store = FileMetadataStore(
        base_dir=options.metadata_dir,
        export_dir=options.export_dir,
    )
    export_opts = _export_options_from(options)
    standalone_paths = [Path(p).expanduser().resolve() for p in options.paths]

    catalog_db_records = (
        store.iter_all_metadata(config_name=options.config_name)
        if options.include_database or options.include_prism_docs
        else []
    )
    catalog_prism_records = (
        store.iter_all_prism_metadata() if options.include_prism_docs else []
    )

    db_res = (
        link_database_tables(
            catalog_records=catalog_db_records,
            standalone_paths=standalone_paths,
            config_filter=options.config_name,
            instance_filter=options.instance_name,
            use_ai=options.use_ai and options.include_database,
            ai_model=options.ai_model,
        )
        if (options.include_database or options.include_prism_docs)
        else link_database_tables(catalog_records=[], standalone_paths=())
    )

    doc_res = (
        link_database_md_docs(
            prism_records=catalog_prism_records,
            standalone_paths=standalone_paths,
            catalog_nodes=db_res.nodes,
            use_ai=options.use_ai,
            ai_model=options.ai_model,
        )
        if options.include_prism_docs
        else link_database_md_docs(prism_records=[], catalog_nodes=db_res.nodes)
    )

    agent_outcome: Optional[AgentEnrichOutcome] = None
    agent_warnings: List[str] = []
    if agent_settings.enabled and (options.include_database or options.include_prism_docs):
        agent_outcome = _agent_stage(
            options, agent_settings, store, standalone_paths, db_res.nodes, doc_res.docs, agent_warnings, completion_fn
        )

    enriched_at = datetime.now(timezone.utc).isoformat()
    agent_applied = agent_outcome is not None and agent_outcome.status == "completed" and agent_outcome.steps > 0
    mode = "ai" if (options.use_ai or agent_applied) else "static"
    targets: List[EnrichmentTargetOutcome] = []
    errors: List[str] = []
    wrote_catalog_okf = False

    # Persist DB table enrichments
    if options.include_database:
        for node in db_res.nodes:
            payload = _table_enrichment_payload(node, enriched_at=enriched_at, mode=mode)
            if node.source == "catalog":
                if options.dry_run:
                    status = "dry_run"
                else:
                    saved = store.save_table_enrichment(
                        node.config_name,
                        node.instance_name,
                        node.schema_name,
                        node.table_name,
                        payload,
                        export_options=export_opts,
                        rebuild_index=False,
                    )
                    if saved is None:
                        status = "error"
                        errors.append(f"Catalog metadata missing for {node.metadata_key}")
                    else:
                        status = "updated"
                        if export_opts.includes(ExportFormat.OKF):
                            wrote_catalog_okf = True
                targets.append(
                    EnrichmentTargetOutcome(
                        kind="database_table",
                        identifier=node.metadata_key,
                        status=status,  # type: ignore[arg-type]
                        wikilinks_count=len(node.wikilinks),
                        explicit_relationships_count=len(node.explicit_relationships),
                        implicit_relationships_count=len(node.implicit_relationships),
                        tldr=node.tldr,
                    )
                )
            elif node.standalone_path is not None:
                fm = ensure_base_frontmatter(
                    node.standalone_frontmatter,
                    kind="database_table",
                    defaults={
                        "type": "Database Table",
                        "title": f"{node.schema_name}.{node.table_name}",
                        "managed_by": "irides",
                        "config": node.config_name,
                        "instance": node.instance_name,
                        "schema": node.schema_name,
                        "table": node.table_name,
                    },
                    wikilinks=[wl.to_wikilink() for wl in node.wikilinks],
                    tldr=node.tldr,
                    enriched_at=enriched_at,
                )
                section = render_standalone_enrichment_section(
                    tldr=node.tldr,
                    bullet_lines=_render_standalone_db_bullets(node),
                )
                new_body = upsert_enrichment_section(node.standalone_body, section)
                new_content = compose_markdown_document(fm, new_body)
                orig_content = node.standalone_path.read_text(encoding="utf-8")
                if options.dry_run:
                    status = "dry_run"
                elif new_content == orig_content:
                    status = "unchanged"
                else:
                    write_atomic(node.standalone_path, new_content)
                    status = "updated"
                targets.append(
                    EnrichmentTargetOutcome(
                        kind="database_table",
                        identifier=str(node.standalone_path),
                        status=status,  # type: ignore[arg-type]
                        wikilinks_count=len(node.wikilinks),
                        explicit_relationships_count=len(node.explicit_relationships),
                        implicit_relationships_count=len(node.implicit_relationships),
                        tldr=node.tldr,
                        path=str(node.standalone_path),
                    )
                )

    # Persist database.md enrichments
    if options.include_prism_docs:
        for doc in doc_res.docs:
            payload = _database_md_enrichment_payload(
                doc, enriched_at=enriched_at, mode=mode
            )
            if doc.source == "catalog_prism":
                if options.dry_run:
                    status = "dry_run"
                else:
                    saved = store.save_prism_enrichment(
                        doc.project_key,
                        "database",
                        payload,
                        export_options=export_opts,
                        rebuild_index=False,
                    )
                    if saved is None:
                        status = "error"
                        errors.append(f"Prism metadata missing for {doc.project_key}/database")
                    else:
                        status = "updated"
                        if export_opts.includes(ExportFormat.OKF):
                            wrote_catalog_okf = True
                targets.append(
                    EnrichmentTargetOutcome(
                        kind="database_md",
                        identifier=f"prism::{doc.project_key}::database",
                        status=status,  # type: ignore[arg-type]
                        wikilinks_count=len(doc.wikilinks),
                        linked_tables_count=len(doc.linked_tables),
                        tldr=doc.tldr,
                    )
                )
            elif doc.standalone_path is not None:
                fm = ensure_base_frontmatter(
                    doc.standalone_frontmatter,
                    kind="database_md",
                    defaults={
                        "managed_by": "irides",
                        "generated_by": "irides-enrichment",
                        "project": doc.project_name,
                        "title": f"{doc.project_name} — Database Overview",
                        "instances": doc.instances,
                        "tables": doc.tables,
                    },
                    wikilinks=[wl.to_wikilink() for wl in doc.wikilinks],
                    tldr=doc.tldr,
                    enriched_at=enriched_at,
                )
                section = render_standalone_enrichment_section(
                    tldr=doc.tldr,
                    bullet_lines=_render_standalone_database_md_bullets(doc),
                )
                new_body = upsert_enrichment_section(doc.standalone_body, section)
                new_content = compose_markdown_document(fm, new_body)
                if options.dry_run:
                    status = "dry_run"
                elif new_content == doc.raw_text:
                    status = "unchanged"
                else:
                    write_atomic(doc.standalone_path, new_content)
                    status = "updated"
                targets.append(
                    EnrichmentTargetOutcome(
                        kind="database_md",
                        identifier=str(doc.standalone_path),
                        status=status,  # type: ignore[arg-type]
                        wikilinks_count=len(doc.wikilinks),
                        linked_tables_count=len(doc.linked_tables),
                        tldr=doc.tldr,
                        path=str(doc.standalone_path),
                    )
                )

    if wrote_catalog_okf and not options.dry_run:
        store.artifact_store.rebuild_okf_index()

    ai_warnings = [*db_res.ai_warnings, *doc_res.ai_warnings, *agent_warnings]
    db_processed = sum(1 for t in targets if t.kind == "database_table")
    md_processed = sum(1 for t in targets if t.kind == "database_md")

    return EnrichmentReport(
        ok=len(errors) == 0,
        mode=mode,  # type: ignore[arg-type]
        database_tables_processed=db_processed,
        database_md_processed=md_processed,
        relationships_linked=db_res.explicit_count,
        implicit_relationships_inferred=db_res.implicit_count + (agent_outcome.implicit_fks_added if agent_outcome else 0),
        catalog_links_created=doc_res.catalog_links_created + (agent_outcome.links_added if agent_outcome else 0),
        ai_warnings=ai_warnings,
        errors=errors,
        targets=targets,
        **_agent_report_fields(agent_outcome),
    )
