"""Shared Markdown and OKF v0.2 renderers for `irides-prism` overview documents."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any, Dict, List
import yaml

if TYPE_CHECKING:
    from irides_core.contracts.discovery_models import (
        DatabaseOverviewDoc,
        TechnologyOverviewDoc,
    )


def _escape(value: Any) -> str:
    return str("" if value is None else value).replace("|", "\\|").replace("\n", " ").strip()


def _as_dict(doc_or_record: Any) -> Dict[str, Any]:
    if hasattr(doc_or_record, "model_dump"):
        return doc_or_record.model_dump(exclude_none=True)
    if isinstance(doc_or_record, dict):
        return dict(doc_or_record)
    raise TypeError(f"Unsupported prism document type: {type(doc_or_record).__name__}")


def _format_evidence(items: List[Any], limit: int = 3) -> str:
    if not items:
        return ""
    rendered: List[str] = []
    for item in items[:limit]:
        if isinstance(item, dict):
            path, symbol = item.get("path", ""), item.get("symbol")
        elif hasattr(item, "path"):
            path, symbol = getattr(item, "path", ""), getattr(item, "symbol", None)
        else:
            path, symbol = str(item), None
        label = path if not symbol else f"{path} ({symbol})"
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


def _governance_section_lines(record: Dict[str, Any], heading: str) -> List[str]:
    lines: List[str] = []
    gov: List[str] = []
    if record.get("owner"):
        gov.append(f"- Owner: `{record['owner']}`")
    if record.get("status"):
        gov.append(f"- Status: `{record['status']}`")
    classification = record.get("classification") or record.get("data_classification")
    if classification:
        gov.append(f"- Classification: `{classification}`")
    if record.get("tags"):
        tags_val = record["tags"]
        tags_str = (
            ", ".join(f"`{t}`" for t in tags_val)
            if isinstance(tags_val, list)
            else f"`{tags_val}`"
        )
        gov.append(f"- Tags: {tags_str}")
    if gov:
        lines.extend(["", f"{heading} Governance", ""] + gov)
    if record.get("notes"):
        lines.extend(["", f"{heading} Notes", "", str(record["notes"])])
    return lines


def render_prism_database_markdown(
    doc_or_record: DatabaseOverviewDoc | Dict[str, Any],
    *,
    include_frontmatter: bool = False,
    okf_body: bool = False,
) -> str:
    """Render an at-a-glance `database.md` from a DatabaseOverviewDoc or canonical record."""
    record = _as_dict(doc_or_record)
    project = str(record.get("project") or "unknown")
    instances = record.get("instances") or []
    tables = record.get("tables") or []
    heading = "#" if okf_body else "##"

    lines: List[str] = []
    if include_frontmatter and not okf_body:
        fm: Dict[str, Any] = {
            "managed_by": record.get("managed_by", "irides"),
            "generated_by": record.get("generated_by", "irides-prism"),
            "doc_type": "database",
            "schema_version": str(record.get("schema_version", "1")),
            "project": project,
        }
        if record.get("repository"):
            fm["repository"] = record["repository"]
        if record.get("project_path"):
            fm["project_path"] = record["project_path"]
        fm["mode"] = record.get("mode", "static")
        if record.get("summary"):
            fm["summary"] = record["summary"]
        fm["instances"] = instances
        fm["tables"] = tables
        lines.extend([_dump_frontmatter(fm), ""])

    enrichment = record.get("enrichment") if isinstance(record.get("enrichment"), dict) else None

    if not okf_body:
        lines.append(f"# Database Overview — {project}")
        if record.get("summary"):
            lines.extend(["", f"> {record['summary']}"])
    elif record.get("summary"):
        lines.extend([f"{heading} Summary", "", str(record["summary"])])

    if enrichment and enrichment.get("tldr"):
        lines.extend(["", f"{heading} TL;DR", "", str(enrichment["tldr"])])

    lines.extend(_governance_section_lines(record, heading))

    lines.extend(["", f"{heading} Database Instances", ""])
    if instances:
        lines.extend(
            [
                "| Type | Instance / DB | Host | Confidence | Evidence |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for inst in instances:
            host_display = str(inst.get("host") or "")
            port = inst.get("port")
            if host_display and port:
                host_display = f"{host_display}:{port}"
            inst_name = inst.get("instance")
            lines.append(
                "| {db_type} | {instance} | {host} | {confidence} | {evidence} |".format(
                    db_type=_escape(inst.get("db_type")),
                    instance=f"`{_escape(inst_name)}`" if inst_name else "",
                    host=f"`{_escape(host_display)}`" if host_display else "",
                    confidence=_escape(inst.get("confidence", "medium")),
                    evidence=_format_evidence(inst.get("evidence") or []),
                )
            )
    else:
        lines.append("_No database instances detected._")

    linked_lookup: Dict[tuple, str] = {}
    if enrichment:
        for lt in enrichment.get("linked_tables") or []:
            if not isinstance(lt, dict) or not lt.get("wikilink"):
                continue
            tbl_name = str(lt.get("table") or "").lower()
            sch_name = str(lt.get("schema_name") or "").lower()
            inst_name = str(lt.get("instance") or "").lower()
            if tbl_name:
                linked_lookup[(inst_name, sch_name, tbl_name)] = lt["wikilink"]
                linked_lookup[("", sch_name, tbl_name)] = lt["wikilink"]
                linked_lookup[("", "", tbl_name)] = lt["wikilink"]

    lines.extend(["", f"{heading} Tables Involved", ""])
    if tables:
        lines.extend(
            [
                "| DB Type | Instance | Schema | Table | Usage | Confidence | Evidence |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for tbl in tables:
            usage_str = ", ".join(tbl.get("usage") or [])
            inst_name = tbl.get("instance")
            schema_name = tbl.get("schema_name")
            raw_table = str(tbl.get("table") or "")
            wlink = (
                linked_lookup.get((str(inst_name or "").lower(), str(schema_name or "").lower(), raw_table.lower()))
                or linked_lookup.get(("", str(schema_name or "").lower(), raw_table.lower()))
                or linked_lookup.get(("", "", raw_table.lower()))
            )
            table_cell = f"`{_escape(raw_table)}` ({wlink})" if wlink else f"`{_escape(raw_table)}`"
            lines.append(
                "| {db_type} | {instance} | {schema} | {table} | {usage} | {confidence} | {evidence} |".format(
                    db_type=_escape(tbl.get("db_type") or ""),
                    instance=f"`{_escape(inst_name)}`" if inst_name else "",
                    schema=f"`{_escape(schema_name)}`" if schema_name else "",
                    table=table_cell,
                    usage=_escape(usage_str),
                    confidence=_escape(tbl.get("confidence", "medium")),
                    evidence=_format_evidence(tbl.get("evidence") or []),
                )
            )
    else:
        lines.append("_No tables detected._")

    if enrichment:
        link_lines: List[str] = []
        seen_links = set()
        for wl in enrichment.get("wikilinks") or []:
            if isinstance(wl, str):
                wstr, rel, reason = wl, "related", None
            elif isinstance(wl, dict) and wl.get("target"):
                alias = wl.get("alias") or wl["target"]
                wstr = f"[[{wl['target']}|{alias}]]"
                rel = wl.get("relation") or "related"
                reason = wl.get("reason")
            else:
                continue
            if (rel, wstr) in seen_links:
                continue
            seen_links.add((rel, wstr))
            suffix = f" — {reason}" if reason else ""
            link_lines.append(f"- {rel}: {wstr}{suffix}")
        if link_lines:
            lines.extend(["", f"{heading} Related Catalog Links", ""] + link_lines)

    return "\n".join(lines).lstrip("\n").rstrip() + "\n"


def render_prism_technology_markdown(
    doc_or_record: TechnologyOverviewDoc | Dict[str, Any],
    *,
    include_frontmatter: bool = False,
    okf_body: bool = False,
) -> str:
    """Render an at-a-glance `technology.md` from a TechnologyOverviewDoc or canonical record."""
    record = _as_dict(doc_or_record)
    project = str(record.get("project") or "unknown")
    technologies = record.get("technologies") or []
    heading = "#" if okf_body else "##"

    lines: List[str] = []
    if include_frontmatter and not okf_body:
        fm: Dict[str, Any] = {
            "managed_by": record.get("managed_by", "irides"),
            "generated_by": record.get("generated_by", "irides-prism"),
            "doc_type": "technology",
            "schema_version": str(record.get("schema_version", "1")),
            "project": project,
        }
        if record.get("repository"):
            fm["repository"] = record["repository"]
        if record.get("project_path"):
            fm["project_path"] = record["project_path"]
        fm["mode"] = record.get("mode", "static")
        if record.get("summary"):
            fm["summary"] = record["summary"]
        fm["technologies"] = technologies
        lines.extend([_dump_frontmatter(fm), ""])

    if not okf_body:
        lines.append(f"# Technology Overview — {project}")
        if record.get("summary"):
            lines.extend(["", f"> {record['summary']}"])
    elif record.get("summary"):
        lines.extend([f"{heading} Summary", "", str(record["summary"])])

    lines.extend(_governance_section_lines(record, heading))

    if not technologies:
        lines.extend(["", "_No prominent technologies detected._"])
        return "\n".join(lines).lstrip("\n").rstrip() + "\n"

    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for tech in technologies:
        grouped[str(tech.get("category") or "Other")].append(tech)

    for category in sorted(grouped.keys()):
        lines.extend(["", f"{heading} {category}", ""])
        lines.extend(
            [
                "| Technology | Version | Purpose | Confidence | Evidence |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for tech in grouped[category]:
            ver = tech.get("version")
            lines.append(
                "| {name} | {version} | {purpose} | {confidence} | {evidence} |".format(
                    name=_escape(tech.get("name")),
                    version=f"`{_escape(ver)}`" if ver else "",
                    purpose=_escape(tech.get("purpose") or ""),
                    confidence=_escape(tech.get("confidence", "medium")),
                    evidence=_format_evidence(tech.get("evidence") or []),
                )
            )

    return "\n".join(lines).lstrip("\n").rstrip() + "\n"


def render_prism_markdown(record: Dict[str, Any], *, okf_body: bool = False) -> str:
    """Dispatch Markdown rendering for a canonical Prism metadata record."""
    doc_type = record.get("doc_type")
    if doc_type == "database":
        return render_prism_database_markdown(
            record, include_frontmatter=False, okf_body=okf_body
        )
    if doc_type == "technology":
        return render_prism_technology_markdown(
            record, include_frontmatter=False, okf_body=okf_body
        )
    raise ValueError(f"Unsupported prism doc_type '{doc_type}'.")


def render_prism_okf(record: Dict[str, Any]) -> str:
    """Render an OKF v0.2 catalog concept document for a canonical Prism record."""
    doc_type = str(record.get("doc_type") or "database")
    project = str(record.get("project") or "unknown")
    if doc_type == "database":
        okf_type = "Project Database Overview"
        title = f"{project} — Database Overview"
        instances = record.get("instances") or []
        tables = record.get("tables") or []
        auto_desc = f"{len(instances)} database instance(s), {len(tables)} table(s)"
    elif doc_type == "technology":
        okf_type = "Project Technology Stack"
        title = f"{project} — Technology Overview"
        technologies = record.get("technologies") or []
        auto_desc = f"{len(technologies)} prominent technology component(s)"
    else:
        raise ValueError(f"Unsupported prism doc_type '{doc_type}'.")

    frontmatter: Dict[str, Any] = {
        "type": okf_type,
        "title": title,
        "description": str(record.get("summary") or auto_desc),
    }
    if record.get("tags"):
        frontmatter["tags"] = record["tags"]
    frontmatter["managed_by"] = record.get("managed_by", "irides")

    generated_meta: Dict[str, Any] = {"by": "irides-prism/0.2.0"}
    if record.get("updated_at"):
        generated_meta["at"] = record["updated_at"]
    frontmatter["generated"] = generated_meta

    if record.get("status"):
        frontmatter["status"] = record["status"]
    frontmatter["doc_type"] = doc_type
    frontmatter["project"] = project
    if record.get("project_key"):
        frontmatter["project_key"] = record["project_key"]
    if record.get("repository"):
        frontmatter["repository"] = record["repository"]
    if record.get("project_path"):
        frontmatter["project_path"] = record["project_path"]
    frontmatter["mode"] = record.get("mode", "static")
    if record.get("owner"):
        frontmatter["owner"] = record["owner"]
    classification = record.get("classification") or record.get("data_classification")
    if classification:
        frontmatter["classification"] = classification
    if record.get("notes"):
        frontmatter["notes"] = record["notes"]

    if doc_type == "database":
        frontmatter["instances"] = record.get("instances") or []
        frontmatter["tables"] = record.get("tables") or []
    else:
        frontmatter["technologies"] = record.get("technologies") or []

    enrichment = record.get("enrichment") if isinstance(record.get("enrichment"), dict) else None
    if enrichment:
        if enrichment.get("tldr"):
            frontmatter["tldr"] = str(enrichment["tldr"])
        wikilinks = []
        seen_links = set()
        for wl in enrichment.get("wikilinks") or []:
            if isinstance(wl, str):
                rendered = wl
            elif isinstance(wl, dict) and wl.get("target"):
                alias = wl.get("alias") or wl["target"]
                rendered = f"[[{wl['target']}|{alias}]]"
            else:
                continue
            if rendered not in seen_links:
                seen_links.add(rendered)
                wikilinks.append(rendered)
        if wikilinks:
            frontmatter["wikilinks"] = wikilinks
        if enrichment.get("enriched_at"):
            frontmatter["enriched_at"] = enrichment["enriched_at"]

    yaml_text = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).rstrip()
    return f"---\n{yaml_text}\n---\n\n{render_prism_markdown(record, okf_body=True)}"
