"""Orchestration runner for `irides-enrichment`."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from irides_core.config.storage import FileMetadataStore
from irides_core.contracts.enrichment_models import EnrichmentMetadata
from irides_core.contracts.exporting.models import ExportFormat, ExportOptions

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


def run_enrichment(options: EnrichmentOptions) -> EnrichmentReport:
    """Execute DB PK/FK linking and `database.md` catalog enrichment."""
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

    enriched_at = datetime.now(timezone.utc).isoformat()
    mode = "ai" if options.use_ai else "static"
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

    ai_warnings = [*db_res.ai_warnings, *doc_res.ai_warnings]
    db_processed = sum(1 for t in targets if t.kind == "database_table")
    md_processed = sum(1 for t in targets if t.kind == "database_md")

    return EnrichmentReport(
        ok=len(errors) == 0,
        mode=mode,  # type: ignore[arg-type]
        database_tables_processed=db_processed,
        database_md_processed=md_processed,
        relationships_linked=db_res.explicit_count,
        implicit_relationships_inferred=db_res.implicit_count,
        catalog_links_created=doc_res.catalog_links_created,
        ai_warnings=ai_warnings,
        errors=errors,
        targets=targets,
    )
