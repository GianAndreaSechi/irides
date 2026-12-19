"""Writing of generated documents (repository / central vault) and export into the metadata catalog."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from irides_core import (
    BaseMetadataStore,
    DatabaseOverviewDoc,
    ExportOptions,
    FileMetadataStore,
    TechnologyOverviewDoc,
)

from ..models import FileWriteOutcome, PrismOptions, PrismReport, ProjectTarget
from ..render.markdown import render_database_markdown, render_technology_markdown
from ..render.writer import write_managed_doc


def resolve_custom_output_dir(output_dir: str, target: ProjectTarget) -> Path:
    custom_out = Path(output_dir).expanduser().resolve()
    if target.relative_path == ".":
        return custom_out / target.project_id
    return custom_out / target.repo_root.name / target.relative_path


def write_doc_pair(
    out_dir: Path,
    *,
    only: str,
    db_md: Optional[str],
    tech_md: Optional[str],
    force: bool,
    dry_run: bool,
) -> List[FileWriteOutcome]:
    outcomes: List[FileWriteOutcome] = []
    if only in {"all", "database"} and db_md is not None:
        outcomes.append(write_managed_doc(out_dir, "database", "database.md", db_md, force=force, dry_run=dry_run))
    if only in {"all", "technology"} and tech_md is not None:
        outcomes.append(write_managed_doc(out_dir, "technology", "technology.md", tech_md, force=force, dry_run=dry_run))
    return outcomes


def write_target_outputs(
    opts: PrismOptions,
    target: ProjectTarget,
    db_doc: DatabaseOverviewDoc,
    tech_doc: TechnologyOverviewDoc,
    *,
    changed_paths: List[Path],
    report: PrismReport,
) -> List[FileWriteOutcome]:
    """Render and write ``database.md`` / ``technology.md`` for one project.

    With ``--open-pr`` the files go into the repository (and, additionally, into the central vault when
    ``--output-dir`` is set); otherwise into the output directory or the project root. Created/updated paths are
    appended to ``changed_paths`` and conflicts to ``report.errors``.
    """
    db_md = render_database_markdown(db_doc) if opts.only in {"all", "database"} else None
    tech_md = render_technology_markdown(tech_doc) if opts.only in {"all", "technology"} else None

    def write(out_dir: Path, *, track_changes: bool) -> List[FileWriteOutcome]:
        outcomes = write_doc_pair(
            out_dir, only=opts.only, db_md=db_md, tech_md=tech_md, force=opts.force, dry_run=opts.dry_run
        )
        for outcome in outcomes:
            if track_changes and outcome.status in {"created", "updated"}:
                changed_paths.append(Path(outcome.path))
            elif outcome.status == "conflict_unmanaged":
                report.errors.append(outcome.message or f"Conflict on {outcome.path}")
        return outcomes

    if opts.open_pr:
        file_outcomes = write(target.root_path, track_changes=True)
        if opts.output_dir:
            file_outcomes.extend(write(resolve_custom_output_dir(opts.output_dir, target), track_changes=False))
        return file_outcomes
    out_base = resolve_custom_output_dir(opts.output_dir, target) if opts.output_dir else target.root_path
    return write(out_base, track_changes=True)


def export_target_catalog(
    store: BaseMetadataStore,
    opts: PrismOptions,
    target: ProjectTarget,
    db_doc: DatabaseOverviewDoc,
    tech_doc: TechnologyOverviewDoc,
    export_options: ExportOptions,
) -> Tuple[List[str], int]:
    """Save the canonical JSON and export Markdown/OKF for one project into a file metadata store.

    Returns ``(exported file paths, number of documents saved)``; stores that are not file-based are left untouched.
    """
    if not isinstance(store, FileMetadataStore):
        return [], 0
    project_key = (
        target.project_id if target.relative_path == "." else f"{target.repo_root.name}/{target.relative_path}"
    )
    documents = []
    if opts.only in {"all", "database"}:
        documents.append(("database", db_doc))
    if opts.only in {"all", "technology"}:
        documents.append(("technology", tech_doc))

    exports: List[str] = []
    for doc_type, doc in documents:
        store.save_prism_metadata(
            project_key,
            doc_type,
            doc.model_dump(mode="json", exclude_none=True),
            export_options=export_options,
            save_metadata=opts.save_metadata,
            rebuild_index=False,
        )
        if opts.save_metadata:
            exports.append(str(store.prism_metadata_path(project_key, doc_type)))
        exports.extend(str(p) for p in store.prism_export_paths(project_key, doc_type, export_options.formats))
    return exports, len(documents)
