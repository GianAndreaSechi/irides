"""Shared Markdown and OKF v0.2 renderers for `irides-prism` overview documents."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any, Dict, List
import re
import yaml

if TYPE_CHECKING:
    from irides_core.contracts.discovery_models import (
        DatabaseOverviewDoc,
        TechnologyOverviewDoc,
    )


_WS_RE = re.compile(r"\s+")
_INLINE_SPECIALS_RE = re.compile(r"([\\`*\[\]|])")
_EDGE_UNDERSCORE_RE = re.compile(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])")
MAX_SUMMARY_CHARS = 500


def _one_line(value: Any) -> str:
    return _WS_RE.sub(" ", str("" if value is None else value)).strip()


def _code(value: Any) -> str:
    """Text for use inside a backtick code span of a table cell.

    Identifiers (underscores, braces, ...) stay unchanged; backticks are replaced (they would end the span) and
    pipes are escaped so the table is not broken.
    """
    return _one_line(value).replace("`", "'").replace("|", "\\|")


def _cell(value: Any) -> str:
    """Text for a table cell / inline Markdown outside code spans: HTML-escaped, Markdown specials escaped.

    Underscores are only escaped where they could start emphasis (not between alphanumerics, so ``snake_case``
    identifiers are untouched).
    """
    text = _one_line(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = _INLINE_SPECIALS_RE.sub(r"\\\1", text)
    return _EDGE_UNDERSCORE_RE.sub(r"\\_", text)


# Backward-compatible alias (pipe + newline escaping only, no Markdown escaping).
def _escape(value: Any) -> str:
    return _one_line(value).replace("|", "\\|")


_LINK_BAD_RE = re.compile(r"[\[\]|]")
_WIKILINK_RE = re.compile(r"^\[\[([^\[\]|\r\n]{1,200})(?:\|([^\[\]|\r\n]{1,200}))?\]\]$")
MAX_LINK_PART_CHARS = 200
MAX_NOTES_CHARS = 4000


def _link_part(value: Any) -> str:
    """Wikilink target/alias: no brackets, pipes or newlines, length-capped."""
    return _LINK_BAD_RE.sub("", _one_line(value))[:MAX_LINK_PART_CHARS].strip()


def _wikilink(target: Any, alias: Any = None) -> str:
    t = _link_part(target)
    a = _link_part(alias) or t
    return f"[[{t}|{a}]]" if t else ""


def _wikilink_str(raw: Any) -> str:
    """Accept an existing ``[[target|alias]]`` string only if well-formed, otherwise rebuild it from sanitised parts."""
    text = str(raw)
    if _WIKILINK_RE.match(text):
        return text
    m = re.match(r"^\s*\[\[(.*?)(?:\|(.*?))?\]\]\s*$", text, re.DOTALL)
    return _wikilink(m.group(1), m.group(2)) if m else _wikilink(text)


def _notes_text(value: Any) -> str:
    """Free-form notes: escaped line by line (paragraphs kept), length-capped."""
    return "\n".join(
        re.sub(r"^(\s*)([#>])", r"\1\\\2", _cell(line)) for line in str(value)[:MAX_NOTES_CHARS].splitlines()
    )


def _summary_text(value: Any) -> str:
    """Single-line, escaped, length-capped summary."""
    text = _one_line(value)
    if len(text) > MAX_SUMMARY_CHARS:
        text = text[: MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    return _cell(text)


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
            path, symbol, line = item.get("path", ""), item.get("symbol"), item.get("line")
        elif hasattr(item, "path"):
            path, symbol, line = (
                getattr(item, "path", ""),
                getattr(item, "symbol", None),
                getattr(item, "line", None),
            )
        else:
            path, symbol, line = str(item), None, None
        if line:
            path = f"{path}:{line}"
        label = path if not symbol else f"{path} ({symbol})"
        rendered.append(f"`{_code(label)}`")
    if len(items) > limit:
        rendered.append(f"+{len(items) - limit} more")
    return ", ".join(rendered)


def _provenance_marker(item: Dict[str, Any]) -> str:
    prov = item.get("provenance")
    if prov == "ai-verified":
        return " _(AI, verified)_"
    if prov == "ai-unverified":
        return " _(AI, unverified)_"
    if prov == "override":
        return " _(override)_"
    return ""


def _summary_lines(record: Dict[str, Any]) -> List[str]:
    """Blockquote summary; AI-refined docs flag the summary text as AI-generated."""
    out = ["", f"> {_summary_text(record['summary'])}"]
    if record.get("mode") == "ai":
        out.append("> _AI-generated summary._")
    return out


_FALSE_FLAG_KEYS = ("dependency_only", "from_fixtures", "dynamic")


def _prune_false_flags(items: List[Any]) -> List[Any]:
    """Drop default optional flags (False booleans, ``provenance: rule``) so frontmatter stays unchanged."""
    pruned: List[Any] = []
    for item in items:
        if isinstance(item, dict):
            item = {
                k: v
                for k, v in item.items()
                if not (k in _FALSE_FLAG_KEYS and v is False) and not (k == "provenance" and v == "rule")
            }
        pruned.append(item)
    return pruned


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
        gov.append(f"- Owner: `{_code(record['owner'])}`")
    if record.get("status"):
        gov.append(f"- Status: `{_code(record['status'])}`")
    classification = record.get("classification") or record.get("data_classification")
    if classification:
        gov.append(f"- Classification: `{_code(classification)}`")
    if record.get("tags"):
        tags_val = record["tags"]
        tags_str = (
            ", ".join(f"`{_code(t)}`" for t in tags_val)
            if isinstance(tags_val, list)
            else f"`{_code(tags_val)}`"
        )
        gov.append(f"- Tags: {tags_str}")
    if gov:
        lines.extend(["", f"{heading} Governance", ""] + gov)
    if record.get("notes"):
        lines.extend(["", f"{heading} Notes", "", _notes_text(record["notes"])])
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
        fm["instances"] = _prune_false_flags(instances)
        fm["tables"] = _prune_false_flags(tables)
        if record.get("doubts"):
            fm["doubts"] = record["doubts"]
        lines.extend([_dump_frontmatter(fm), ""])

    enrichment = record.get("enrichment") if isinstance(record.get("enrichment"), dict) else None

    if not okf_body:
        lines.append(f"# Database Overview — {_cell(project)}")
        if record.get("summary"):
            lines.extend(_summary_lines(record))
    elif record.get("summary"):
        lines.extend([f"{heading} Summary", "", _summary_text(record["summary"])])
        if record.get("mode") == "ai":
            lines.extend(["", "_AI-generated summary._"])

    if enrichment and enrichment.get("tldr"):
        lines.extend(["", f"{heading} TL;DR", "", _summary_text(enrichment["tldr"])])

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
            type_cell = _cell(inst.get("db_type"))
            if inst.get("dependency_only"):
                type_cell += " _(dependency only)_"
            type_cell += _provenance_marker(inst)
            lines.append(
                "| {db_type} | {instance} | {host} | {confidence} | {evidence} |".format(
                    db_type=type_cell,
                    instance=f"`{_code(inst_name)}`" if inst_name else "",
                    host=f"`{_code(host_display)}`" if host_display else "",
                    confidence=_cell(inst.get("confidence", "medium")),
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
                linked_lookup[(inst_name, sch_name, tbl_name)] = _wikilink_str(lt["wikilink"])
                linked_lookup[("", sch_name, tbl_name)] = _wikilink_str(lt["wikilink"])
                linked_lookup[("", "", tbl_name)] = _wikilink_str(lt["wikilink"])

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
            table_cell = f"`{_code(raw_table)}` ({wlink})" if wlink else f"`{_code(raw_table)}`"
            if tbl.get("dynamic"):
                table_cell += " _(dynamic)_"
            if tbl.get("from_fixtures"):
                table_cell += " _(fixtures only)_"
            table_cell += _provenance_marker(tbl)
            lines.append(
                "| {db_type} | {instance} | {schema} | {table} | {usage} | {confidence} | {evidence} |".format(
                    db_type=_cell(tbl.get("db_type") or ""),
                    instance=f"`{_code(inst_name)}`" if inst_name else "",
                    schema=f"`{_code(schema_name)}`" if schema_name else "",
                    table=table_cell,
                    usage=_cell(usage_str),
                    confidence=_cell(tbl.get("confidence", "medium")),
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
                wstr, rel, reason = _wikilink_str(wl), "related", None
            elif isinstance(wl, dict) and wl.get("target"):
                wstr = _wikilink(wl["target"], wl.get("alias"))
                rel = _cell(wl.get("relation") or "related")
                reason = _cell(wl.get("reason")) if wl.get("reason") else None
            else:
                continue
            if not wstr:
                continue
            if (rel, wstr) in seen_links:
                continue
            seen_links.add((rel, wstr))
            suffix = f" — {reason}" if reason else ""
            link_lines.append(f"- {rel}: {wstr}{suffix}")
        if link_lines:
            lines.extend(["", f"{heading} Related Catalog Links", ""] + link_lines)

    doubts = record.get("doubts") or []
    if doubts:
        lines.extend(
            [
                "",
                f"{heading} Doubts / to verify",
                "",
                "| Kind | Subject | Reason | Evidence |",
                "| --- | --- | --- | --- |",
            ]
        )
        for doubt in doubts:
            reason = _cell(doubt.get("reason"))
            kind = _cell(doubt.get("kind"))
            if doubt.get("resolved"):
                kind = f"{kind} (resolved)"
                reason = f"{reason} **Resolved:** {_cell(doubt.get('resolution'))}"
            lines.append(
                "| {kind} | {subject} | {reason} | {evidence} |".format(
                    kind=kind,
                    subject=f"`{_code(doubt.get('subject'))}`",
                    reason=reason,
                    evidence=_format_evidence(doubt.get("evidence") or []),
                )
            )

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
        fm["technologies"] = _prune_false_flags(technologies)
        lines.extend([_dump_frontmatter(fm), ""])

    if not okf_body:
        lines.append(f"# Technology Overview — {_cell(project)}")
        if record.get("summary"):
            lines.extend(_summary_lines(record))
    elif record.get("summary"):
        lines.extend([f"{heading} Summary", "", _summary_text(record["summary"])])
        if record.get("mode") == "ai":
            lines.extend(["", "_AI-generated summary._"])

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
                    name=_cell(tech.get("name")) + _provenance_marker(tech),
                    version=f"`{_code(ver)}`" if ver else "",
                    purpose=_cell(tech.get("purpose") or ""),
                    confidence=_cell(tech.get("confidence", "medium")),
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

    generated_meta: Dict[str, Any] = {"by": "irides-prism/0.4.0"}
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
        frontmatter["instances"] = _prune_false_flags(record.get("instances") or [])
        frontmatter["tables"] = _prune_false_flags(record.get("tables") or [])
        if record.get("doubts"):
            frontmatter["doubts"] = record["doubts"]
    else:
        frontmatter["technologies"] = _prune_false_flags(record.get("technologies") or [])

    enrichment = record.get("enrichment") if isinstance(record.get("enrichment"), dict) else None
    if enrichment:
        if enrichment.get("tldr"):
            frontmatter["tldr"] = _one_line(enrichment["tldr"])[:MAX_SUMMARY_CHARS]
        wikilinks = []
        seen_links = set()
        for wl in enrichment.get("wikilinks") or []:
            if isinstance(wl, str):
                rendered = _wikilink_str(wl)
            elif isinstance(wl, dict) and wl.get("target"):
                rendered = _wikilink(wl["target"], wl.get("alias"))
            else:
                continue
            if rendered and rendered not in seen_links:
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
