"""Deterministic Markdown + YAML frontmatter renderers for database.md and technology.md."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List
import yaml

from irides_core import DatabaseOverviewDoc, DocEvidence, TechnologyOverviewDoc


def _escape(value: Any) -> str:
    return str("" if value is None else value).replace("|", "\\|").replace("\n", " ").strip()


def _format_evidence(items: List[DocEvidence], limit: int = 3) -> str:
    if not items:
        return ""
    rendered: List[str] = []
    for ev in items[:limit]:
        label = ev.path if not ev.symbol else f"{ev.path} ({ev.symbol})"
        rendered.append(f"`{_escape(label)}`")
    if len(items) > limit:
        rendered.append(f"+{len(items) - limit} more")
    return ", ".join(rendered)


def _dump_frontmatter(payload: Dict[str, Any]) -> str:
    text = yaml.safe_dump(
        payload,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).rstrip()
    return f"---\n{text}\n---"


def render_database_markdown(doc: DatabaseOverviewDoc) -> str:
    """Render an at-a-glance, deterministic `database.md` with YAML frontmatter."""
    frontmatter: Dict[str, Any] = {
        "managed_by": doc.managed_by,
        "generated_by": doc.generated_by,
        "doc_type": doc.doc_type,
        "schema_version": doc.schema_version,
        "project": doc.project,
    }
    if doc.repository:
        frontmatter["repository"] = doc.repository
    if doc.project_path:
        frontmatter["project_path"] = doc.project_path
    frontmatter["mode"] = doc.mode
    if doc.summary:
        frontmatter["summary"] = doc.summary
    frontmatter["instances"] = [
        inst.model_dump(exclude_none=True) for inst in doc.instances
    ]
    frontmatter["tables"] = [
        tbl.model_dump(exclude_none=True) for tbl in doc.tables
    ]

    lines: List[str] = [
        _dump_frontmatter(frontmatter),
        "",
        f"# Database Overview — {doc.project}",
    ]
    if doc.summary:
        lines.extend(["", f"> {doc.summary}"])

    lines.extend(["", "## Database Instances", ""])
    if doc.instances:
        lines.extend(
            [
                "| Type | Instance / DB | Host | Confidence | Evidence |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for inst in doc.instances:
            host_display = inst.host or ""
            if host_display and inst.port:
                host_display = f"{host_display}:{inst.port}"
            lines.append(
                "| {db_type} | {instance} | {host} | {confidence} | {evidence} |".format(
                    db_type=_escape(inst.db_type),
                    instance=f"`{_escape(inst.instance)}`" if inst.instance else "",
                    host=f"`{_escape(host_display)}`" if host_display else "",
                    confidence=_escape(inst.confidence),
                    evidence=_format_evidence(inst.evidence),
                )
            )
    else:
        lines.append("_No database instances detected._")

    lines.extend(["", "## Tables Involved", ""])
    if doc.tables:
        lines.extend(
            [
                "| DB Type | Instance | Schema | Table | Usage | Confidence | Evidence |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for tbl in doc.tables:
            usage_str = ", ".join(tbl.usage)
            lines.append(
                "| {db_type} | {instance} | {schema} | {table} | {usage} | {confidence} | {evidence} |".format(
                    db_type=_escape(tbl.db_type or ""),
                    instance=f"`{_escape(tbl.instance)}`" if tbl.instance else "",
                    schema=f"`{_escape(tbl.schema_name)}`" if tbl.schema_name else "",
                    table=f"`{_escape(tbl.table)}`",
                    usage=_escape(usage_str),
                    confidence=_escape(tbl.confidence),
                    evidence=_format_evidence(tbl.evidence),
                )
            )
    else:
        lines.append("_No tables detected._")

    return "\n".join(lines).rstrip() + "\n"


def render_technology_markdown(doc: TechnologyOverviewDoc) -> str:
    """Render an at-a-glance, deterministic `technology.md` with YAML frontmatter."""
    frontmatter: Dict[str, Any] = {
        "managed_by": doc.managed_by,
        "generated_by": doc.generated_by,
        "doc_type": doc.doc_type,
        "schema_version": doc.schema_version,
        "project": doc.project,
    }
    if doc.repository:
        frontmatter["repository"] = doc.repository
    if doc.project_path:
        frontmatter["project_path"] = doc.project_path
    frontmatter["mode"] = doc.mode
    if doc.summary:
        frontmatter["summary"] = doc.summary
    frontmatter["technologies"] = [
        tech.model_dump(exclude_none=True) for tech in doc.technologies
    ]

    lines: List[str] = [
        _dump_frontmatter(frontmatter),
        "",
        f"# Technology Overview — {doc.project}",
    ]
    if doc.summary:
        lines.extend(["", f"> {doc.summary}"])

    if not doc.technologies:
        lines.extend(["", "_No prominent technologies detected._"])
        return "\n".join(lines).rstrip() + "\n"

    grouped: Dict[str, List[Any]] = defaultdict(list)
    for tech in doc.technologies:
        grouped[tech.category].append(tech)

    for category in sorted(grouped.keys()):
        lines.extend(["", f"## {category}", ""])
        lines.extend(
            [
                "| Technology | Version | Purpose | Confidence | Evidence |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for tech in grouped[category]:
            lines.append(
                "| {name} | {version} | {purpose} | {confidence} | {evidence} |".format(
                    name=_escape(tech.name),
                    version=f"`{_escape(tech.version)}`" if tech.version else "",
                    purpose=_escape(tech.purpose or ""),
                    confidence=_escape(tech.confidence),
                    evidence=_format_evidence(tech.evidence),
                )
            )

    return "\n".join(lines).rstrip() + "\n"
