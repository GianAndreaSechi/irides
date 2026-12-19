"""`database.md` & Prism catalog linker with preformatter completion, catalog wikilinks, and AI TL;DR."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import html
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from irides_core.ai.ai_service import LLMJsonClient
from irides_core.contracts.enrichment_models import WikiLink

from .db_linker import TableNode
from .preformatter import split_frontmatter
from .wikilinks import (
    db_instance_target,
    db_schema_target,
    dedupe_wikilinks,
    make_prism_wikilink,
    make_table_wikilink,
)


@dataclass
class DatabaseDocNode:
    """Normalized representation of a catalog Prism `database` record or standalone `database.md`."""

    source: str  # "catalog_prism" | "standalone_md"
    project_key: str
    project_name: str
    instances: List[Dict[str, Any]] = field(default_factory=list)
    tables: List[Dict[str, Any]] = field(default_factory=list)
    manifest_resources: List[Dict[str, Any]] = field(default_factory=list)
    summary: Optional[str] = None
    existing_enrichment: Dict[str, Any] = field(default_factory=dict)
    raw_record: Dict[str, Any] = field(default_factory=dict)
    standalone_path: Optional[Path] = None
    standalone_frontmatter: Optional[Dict[str, Any]] = None
    standalone_body: str = ""
    raw_text: str = ""

    # Output enrichments
    wikilinks: List[WikiLink] = field(default_factory=list)
    linked_tables: List[Dict[str, Any]] = field(default_factory=list)
    tldr: Optional[str] = None


# Markers appended by irides-prism to type/table cells (e.g. "`t_{x}` _(dynamic)_", "x _(AI, unverified)_", "x _(override)_").
# Tolerates Markdown-escaped underscores (``\_(...)\_``) written by the escaping scheme of the renderer.
_PRISM_MARKER_RE = re.compile(
    r"\s*\\?_\((?:dependency only|dynamic|fixtures only|AI, verified|AI, unverified|AI|override)\)\\?_"
)
_UNESCAPED_PIPE_RE = re.compile(r"(?<!\\)\|")
_MD_ESCAPE_RE = re.compile(r"\\([\\|`*_\[\]])")


def _clean_cell(raw: str) -> str:
    """Normalise a generated table cell: drop prism markers, code-span backticks and Markdown/HTML escaping."""
    cell = _PRISM_MARKER_RE.sub("", raw).strip().strip("`")
    return html.unescape(_MD_ESCAPE_RE.sub(r"\1", cell)).strip()


def _parse_markdown_database_mentions(
    body: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    instances: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []

    section: Optional[str] = None
    for line in body.splitlines():
        stripped = line.strip()
        if re.match(r"^#{1,3}\s+Database Instances\b", stripped, re.IGNORECASE):
            section = "instances"
            continue
        if re.match(r"^#{1,3}\s+Tables Involved\b", stripped, re.IGNORECASE):
            section = "tables"
            continue
        if stripped.startswith("#"):
            section = None
            continue
        if not stripped.startswith("|"):
            continue

        inner = stripped[1:]
        if inner.endswith("|") and not inner.endswith("\\|"):
            inner = inner[:-1]
        cells = [_clean_cell(c) for c in _UNESCAPED_PIPE_RE.split(inner)]
        if not cells or set(cells[0]) <= {"-", " ", ":"}:
            continue
        first_low = cells[0].lower()
        if section == "instances" and first_low != "type":
            instances.append(
                {
                    "db_type": cells[0],
                    "instance": cells[1] if len(cells) > 1 else "",
                    "host": cells[2] if len(cells) > 2 else "",
                }
            )
        elif section == "tables" and first_low != "db type":
            raw_tbl = cells[3] if len(cells) > 3 else ""
            # Strip existing wikilink suffix if re-running on enriched file
            raw_tbl = re.sub(r"\s*\(\[\[[^\]]+\]\]\)\s*$", "", raw_tbl).strip("` ")
            if raw_tbl:
                tables.append(
                    {
                        "db_type": cells[0],
                        "instance": cells[1] if len(cells) > 1 else "",
                        "schema_name": cells[2] if len(cells) > 2 else "",
                        "table": raw_tbl,
                        "usage": [
                            u.strip()
                            for u in (cells[4].split(",") if len(cells) > 4 and cells[4] else [])
                            if u.strip()
                        ],
                    }
                )

    return instances, tables


def _extract_body_identifiers(body: str) -> List[str]:
    """Extract candidate `schema.table`, `cfg::schema::table`, or bare table identifiers.

    The generated `Doubts / to verify` section is skipped: it lists subjects to verify, not references.
    """
    kept: List[str] = []
    in_doubts = False
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            in_doubts = bool(re.match(r"^#{1,6}\s+Doubts\s*/\s*to verify\b", stripped, re.IGNORECASE))
        if not in_doubts:
            kept.append(line)
    tokens: List[str] = []
    for m in re.finditer(r"`([A-Za-z0-9_.\-:]+)`", "\n".join(kept)):
        tokens.append(m.group(1))
    return tokens


def _load_standalone_database_md(path: Path) -> Optional[DatabaseDocNode]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    fm, body = split_frontmatter(text)
    parsed_instances, parsed_tables = _parse_markdown_database_mentions(body)

    fm_dict = fm or {}
    project_name = str(
        fm_dict.get("project")
        or fm_dict.get("project_id")
        or path.parent.name
        or "unknown"
    )
    project_key = str(fm_dict.get("project_key") or project_name)

    instances = list(fm_dict.get("instances") or []) or parsed_instances
    tables = list(fm_dict.get("tables") or []) or parsed_tables
    manifest_resources = list(fm_dict.get("resources") or [])

    return DatabaseDocNode(
        source="standalone_md",
        project_key=project_key,
        project_name=project_name,
        instances=instances,
        tables=tables,
        manifest_resources=manifest_resources,
        summary=str(fm_dict.get("summary") or "") or None,
        standalone_path=path,
        standalone_frontmatter=fm,
        standalone_body=body,
        raw_text=text,
        tldr=str(fm_dict.get("tldr") or "") or None,
    )


def _node_from_prism_catalog_record(record: Dict[str, Any]) -> DatabaseDocNode:
    existing_enrichment = (
        dict(record["enrichment"]) if isinstance(record.get("enrichment"), dict) else {}
    )
    project = str(record.get("project") or record.get("project_key") or "unknown")
    project_key = str(record.get("project_key") or project)
    return DatabaseDocNode(
        source="catalog_prism",
        project_key=project_key,
        project_name=project,
        instances=list(record.get("instances") or []),
        tables=list(record.get("tables") or []),
        summary=record.get("summary"),
        existing_enrichment=existing_enrichment,
        raw_record=record,
        raw_text=str(record.get("summary") or ""),
        tldr=existing_enrichment.get("tldr") or record.get("summary"),
    )


def _match_catalog_tables(
    *,
    mentioned_tables: List[Dict[str, Any]],
    manifest_resources: List[Dict[str, Any]],
    body_tokens: List[str],
    preferred_instances: List[str],
    catalog_nodes: Sequence[TableNode],
) -> List[Tuple[TableNode, List[str], str]]:
    """Resolve database.md table mentions to catalog TableNodes.

    Returns list of `(TableNode, usage_list, reason)`.
    """
    by_full: Dict[Tuple[str, str, str, str], TableNode] = {}
    by_inst_sch_tbl: Dict[Tuple[str, str, str], List[TableNode]] = defaultdict(list)
    by_sch_tbl: Dict[Tuple[str, str], List[TableNode]] = defaultdict(list)
    by_tbl: Dict[str, List[TableNode]] = defaultdict(list)

    for node in catalog_nodes:
        by_full[
            (
                node.config_name.lower(),
                node.instance_name.lower(),
                node.schema_name.lower(),
                node.table_name.lower(),
            )
        ] = node
        by_inst_sch_tbl[
            (node.instance_name.lower(), node.schema_name.lower(), node.table_name.lower())
        ].append(node)
        by_sch_tbl[(node.schema_name.lower(), node.table_name.lower())].append(node)
        by_tbl[node.table_name.lower()].append(node)

    pref_inst_low = {i.lower() for i in preferred_instances if i}
    matched: Dict[Tuple[str, str, str, str], Tuple[TableNode, List[str], str]] = {}

    def _record_match(node: TableNode, usage: List[str], reason: str) -> None:
        key = node.full_key
        if key in matched:
            existing_node, existing_usage, existing_reason = matched[key]
            merged_usage = sorted(set(existing_usage) | set(usage))
            matched[key] = (existing_node, merged_usage, existing_reason)
        else:
            matched[key] = (node, list(dict.fromkeys(usage)), reason)

    def _narrow_candidates(candidates: Sequence[TableNode]) -> Optional[TableNode]:
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        if pref_inst_low:
            inst_filtered = [c for c in candidates if c.instance_name.lower() in pref_inst_low]
            if len(inst_filtered) == 1:
                return inst_filtered[0]
        return None

    # 1. Manifest resources (`config::schema::table` or `config::instance::schema::table`)
    for res in manifest_resources:
        rid = str(res.get("resource_id") or "")
        usage = list(res.get("usage") or [])
        parts = [p for p in rid.split("::") if p]
        if len(parts) == 4:
            cfg, inst, sch, tbl = (p.lower() for p in parts)
            hit = by_full.get((cfg, inst, sch, tbl))
            if hit:
                _record_match(hit, usage, f"Manifest resource `{rid}`")
        elif len(parts) == 3:
            cfg, sch, tbl = (p.lower() for p in parts)
            candidates = [
                n for n in by_sch_tbl.get((sch, tbl), []) if n.config_name.lower() == cfg
            ]
            hit = _narrow_candidates(candidates)
            if hit:
                _record_match(hit, usage, f"Manifest resource `{rid}`")

    # 2. Structured `tables` entries
    for tbl_entry in mentioned_tables:
        raw_tbl = str(tbl_entry.get("table") or "").strip()
        if not raw_tbl:
            continue
        sch = str(tbl_entry.get("schema_name") or "").strip()
        inst = str(tbl_entry.get("instance") or "").strip()
        usage = list(tbl_entry.get("usage") or [])

        if "." in raw_tbl and not sch:
            sch, raw_tbl = raw_tbl.split(".", 1)

        hit: Optional[TableNode] = None
        if inst and sch:
            hit = _narrow_candidates(
                by_inst_sch_tbl.get((inst.lower(), sch.lower(), raw_tbl.lower()), [])
            )
        if hit is None and sch:
            hit = _narrow_candidates(by_sch_tbl.get((sch.lower(), raw_tbl.lower()), []))
        if hit is None:
            hit = _narrow_candidates(by_tbl.get(raw_tbl.lower(), []))

        if hit is not None:
            _record_match(hit, usage, "Table reference match")

    # 3. Free-form backtick tokens (for hand-written database.md without frontmatter tables)
    for tok in body_tokens:
        if "::" in tok:
            parts = [p for p in tok.split("::") if p]
            if len(parts) == 4:
                hit = by_full.get(tuple(p.lower() for p in parts))  # type: ignore[arg-type]
                if hit:
                    _record_match(hit, [], f"Document reference `{tok}`")
            elif len(parts) == 3:
                cfg, sch, tbl = (p.lower() for p in parts)
                candidates = [
                    n for n in by_sch_tbl.get((sch, tbl), []) if n.config_name.lower() == cfg
                ]
                hit = _narrow_candidates(candidates)
                if hit:
                    _record_match(hit, [], f"Document reference `{tok}`")
        elif "." in tok:
            sch, tbl = tok.split(".", 1)
            hit = _narrow_candidates(by_sch_tbl.get((sch.lower(), tbl.lower()), []))
            if hit:
                _record_match(hit, [], f"Document reference `{tok}`")
        else:
            hit = _narrow_candidates(by_tbl.get(tok.lower(), []))
            if hit:
                _record_match(hit, [], f"Document reference `{tok}`")

    return list(matched.values())


def _ai_enrich_database_doc(
    doc: DatabaseDocNode,
    already_linked_keys: set,
    catalog_nodes: Sequence[TableNode],
    llm_client: LLMJsonClient,
) -> Tuple[List[Tuple[TableNode, List[str], str]], Optional[str]]:
    """Ask LLMJsonClient for missed catalog links and a concise TL;DR."""
    catalog_lookup = {
        (
            n.config_name.lower(),
            n.instance_name.lower(),
            n.schema_name.lower(),
            n.table_name.lower(),
        ): n
        for n in catalog_nodes
    }
    by_sch_tbl: Dict[Tuple[str, str], List[TableNode]] = defaultdict(list)
    for n in catalog_nodes:
        by_sch_tbl[(n.schema_name.lower(), n.table_name.lower())].append(n)

    catalog_summary = [
        {
            "config": n.config_name,
            "instance": n.instance_name,
            "schema": n.schema_name,
            "table": n.table_name,
            "columns": [c.get("name") for c in n.columns[:20]],
        }
        for n in catalog_nodes[:120]
    ]

    system_prompt = (
        "You link a repository's database.md overview to canonical catalog database tables "
        "and write a crisp 1-2 sentence TL;DR summarizing the project's database footprint. "
        "Only return links to tables that exist verbatim in `catalog_tables`. "
        "Return strict JSON: "
        '{"tldr": str, "missed_links": [{"config": str, "instance": str, "schema": str, "table": str, '
        '"usage": ["read"|"write"|"ddl"], "reason": str}]}.'
    )
    user_payload = {
        "project": doc.project_name,
        "summary": doc.summary,
        "instances": doc.instances,
        "tables": doc.tables,
        "excerpt": doc.standalone_body[:2500] if doc.standalone_body else "",
        "already_linked": [
            {
                "config": lt["config_name"],
                "instance": lt["instance_name"],
                "schema": lt["schema_name"],
                "table": lt["table_name"],
            }
            for lt in doc.linked_tables
        ],
        "catalog_tables": catalog_summary,
    }
    raw = (
        llm_client.complete_json(
            system_prompt,
            json.dumps(user_payload, ensure_ascii=False),
            context_label=f"database_md:{doc.project_key}",
        )
        or {}
    )

    extra_links: List[Tuple[TableNode, List[str], str]] = []
    for item in raw.get("missed_links") or []:
        if not isinstance(item, dict):
            continue
        cfg = str(item.get("config") or "").lower()
        inst = str(item.get("instance") or "").lower()
        sch = str(item.get("schema") or "").lower()
        tbl = str(item.get("table") or "").lower()
        hit = catalog_lookup.get((cfg, inst, sch, tbl))
        if hit is None and sch and tbl:
            candidates = by_sch_tbl.get((sch, tbl), [])
            if len(candidates) == 1:
                hit = candidates[0]
        if hit is None or hit.full_key in already_linked_keys:
            continue
        already_linked_keys.add(hit.full_key)
        usage = [
            str(u).lower()
            for u in (item.get("usage") or [])
            if str(u).lower() in {"read", "write", "ddl"}
        ]
        reason = str(item.get("reason") or "AI-deduced catalog link").strip()
        extra_links.append((hit, usage, reason))

    tldr = str(raw.get("tldr") or "").strip() or None
    return extra_links, tldr


def apply_table_link(
    doc: DatabaseDocNode,
    tbl_node: TableNode,
    usage: List[str],
    reason: str,
    *,
    origin: str,
    confidence: str,
    provenance: Optional[str] = None,
) -> None:
    """Add the ``uses_table`` link doc -> catalog table and the reverse ``used_by_project`` link."""
    # Base instance & schema links for the referenced DB catalog node
    doc.wikilinks.extend(
        [
            WikiLink(
                target=db_instance_target(tbl_node.config_name, tbl_node.instance_name),
                alias=tbl_node.instance_name,
                relation="instance",
                confidence="high",
                origin="explicit",
            ),
            WikiLink(
                target=db_schema_target(
                    tbl_node.config_name, tbl_node.instance_name, tbl_node.schema_name
                ),
                alias=f"{tbl_node.instance_name}.{tbl_node.schema_name}",
                relation="schema",
                confidence="high",
                origin="explicit",
            ),
        ]
    )
    tbl_wl = make_table_wikilink(
        tbl_node.config_name,
        tbl_node.instance_name,
        tbl_node.schema_name,
        tbl_node.table_name,
        relation="uses_table",
        confidence=confidence,  # type: ignore[arg-type]
        origin=origin,  # type: ignore[arg-type]
        reason=reason,
    )
    if provenance:
        tbl_wl = tbl_wl.model_copy(update={"provenance": provenance})
    doc.wikilinks.append(tbl_wl)
    doc.linked_tables.append(
        {
            "config_name": tbl_node.config_name,
            "instance_name": tbl_node.instance_name,
            "schema_name": tbl_node.schema_name,
            "table_name": tbl_node.table_name,
            "instance": tbl_node.instance_name,
            "schema": tbl_node.schema_name,
            "table": tbl_node.table_name,
            "wikilink": tbl_wl.to_wikilink(),
            "usage": usage,
            "origin": origin,
            "reason": reason,
            **({"provenance": provenance} if provenance else {}),
        }
    )

    # Reverse link onto the DB table node
    proj_wl = make_prism_wikilink(
        doc.project_key,
        project_name=doc.project_name,
        doc_type="database",
        relation="used_by_project",
        confidence=confidence,  # type: ignore[arg-type]
        origin=origin,  # type: ignore[arg-type]
        reason=reason,
    )
    if provenance:
        proj_wl = proj_wl.model_copy(update={"provenance": provenance})
    tbl_node.wikilinks.append(proj_wl)
    tbl_node.used_by.append(
        {
            "project": doc.project_name,
            "project_key": doc.project_key,
            "wikilink": proj_wl.to_wikilink(),
            "usage": usage,
            "origin": origin,
            **({"provenance": provenance} if provenance else {}),
        }
    )


@dataclass
class DatabaseMdLinkerResult:
    docs: List[DatabaseDocNode]
    ai_warnings: List[str] = field(default_factory=list)
    catalog_links_created: int = 0


def link_database_md_docs(
    *,
    prism_records: Iterable[Dict[str, Any]],
    standalone_paths: Iterable[Path] = (),
    catalog_nodes: Sequence[TableNode],
    use_ai: bool = False,
    ai_model: Optional[str] = None,
) -> DatabaseMdLinkerResult:
    """Link Prism/standalone `database.md` docs to catalog DB tables and generate AI TL;DR."""
    docs: List[DatabaseDocNode] = []
    seen_prism_keys: set[str] = set()

    for rec in prism_records:
        if rec.get("doc_type") != "database":
            continue
        doc = _node_from_prism_catalog_record(rec)
        seen_prism_keys.add(doc.project_key)
        docs.append(doc)

    seen_files: set[Path] = set()
    for p in standalone_paths:
        candidates: List[Path] = []
        if p.is_file() and p.name.lower() == "database.md":
            candidates = [p]
        elif p.is_dir():
            candidates = [
                f
                for f in sorted(p.rglob("*"))
                if f.is_file() and f.name.lower() == "database.md"
            ]
        for md_path in candidates:
            parts_low = {part.lower() for part in md_path.parts}
            if "exports" in parts_low and ("okf" in parts_low or "markdown" in parts_low):
                continue
            resolved = md_path.resolve()
            if resolved in seen_files:
                continue
            seen_files.add(resolved)
            parsed = _load_standalone_database_md(md_path)
            if parsed is not None:
                docs.append(parsed)

    ai_warnings: List[str] = []
    llm_client: Optional[LLMJsonClient] = None
    if use_ai:
        candidate = LLMJsonClient(model_name=ai_model)
        if candidate.has_api_key():
            llm_client = candidate
        else:
            ai_warnings.append(
                "use_ai=True requested for database.md enrichment, but no LLM API key is configured; falling back to deterministic linking."
            )

    catalog_links_created = 0
    for doc in docs:
        preferred_instances = [
            str(i.get("instance") or "")
            for i in doc.instances
            if isinstance(i, dict) and i.get("instance")
        ]
        body_tokens = _extract_body_identifiers(doc.standalone_body) if doc.standalone_body else []
        matched = _match_catalog_tables(
            mentioned_tables=doc.tables,
            manifest_resources=doc.manifest_resources,
            body_tokens=body_tokens,
            preferred_instances=preferred_instances,
            catalog_nodes=catalog_nodes,
        )

        linked_keys = {m[0].full_key for m in matched}

        def _apply_table_link(
            tbl_node: TableNode,
            usage: List[str],
            reason: str,
            *,
            origin: str,
            confidence: str,
        ) -> None:
            nonlocal catalog_links_created
            apply_table_link(doc, tbl_node, usage, reason, origin=origin, confidence=confidence)
            catalog_links_created += 1

        for tbl_node, usage, reason in matched:
            _apply_table_link(
                tbl_node, usage, reason, origin="explicit", confidence="high"
            )

        if llm_client is not None and catalog_nodes:
            try:
                ai_links, ai_tldr = _ai_enrich_database_doc(
                    doc, linked_keys, catalog_nodes, llm_client
                )
                for tbl_node, usage, reason in ai_links:
                    _apply_table_link(
                        tbl_node, usage, reason, origin="ai", confidence="medium"
                    )
                if ai_tldr:
                    doc.tldr = ai_tldr
            except Exception as exc:
                ai_warnings.append(
                    f"AI enrichment failed for database.md '{doc.project_key}': {exc}"
                )

        doc.wikilinks = dedupe_wikilinks(doc.wikilinks)

    # Deduplicate reverse used_by on DB nodes
    for node in catalog_nodes:
        node.wikilinks = dedupe_wikilinks(node.wikilinks)
        seen_proj = set()
        deduped_used_by = []
        for entry in node.used_by:
            pk = entry.get("project_key")
            if pk in seen_proj:
                continue
            seen_proj.add(pk)
            deduped_used_by.append(entry)
        node.used_by = deduped_used_by

    return DatabaseMdLinkerResult(
        docs=docs,
        ai_warnings=ai_warnings,
        catalog_links_created=catalog_links_created,
    )
