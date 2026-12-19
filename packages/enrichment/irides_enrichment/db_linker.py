"""DB table indexer and explicit / heuristic / AI PK-FK wikilink resolver."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from irides_core.ai.ai_service import LLMJsonClient
from irides_core.contracts.enrichment_models import InferredRelationship, WikiLink
from irides_core.contracts.exporting.artifact_store import desanitize_segment

from .db_linker_ai import (
    DEFAULT_LINKER_BATCH_CHARS,
    DEFAULT_LINKER_BATCH_TABLES,
    DEFAULT_LINKER_MAX_BATCHES,
    infer_cross_instance_links_ai,
    infer_instance_links_ai as _ai_infer_instance_links,
)
from .preformatter import split_frontmatter
from .wikilinks import (
    dedupe_wikilinks,
    make_base_db_wikilinks,
    make_table_wikilink,
)

_GENERIC_PK_NAMES = frozenset({"id", "uuid", "pk", "_id"})


def _singular_variants(name: str) -> Set[str]:
    low = name.lower()
    variants = {low}
    if low.endswith("ies") and len(low) > 3:
        variants.add(low[:-3] + "y")
    if low.endswith("ses") and len(low) > 3:
        variants.add(low[:-2])
    if low.endswith("s") and len(low) > 1:
        variants.add(low[:-1])
    if not low.endswith("s"):
        variants.add(low + "s")
    if low.endswith("y") and len(low) > 1:
        variants.add(low[:-1] + "ies")
    return variants


@dataclass
class TableNode:
    """Normalized representation of a DB table from catalog JSON or standalone Markdown."""

    source: str  # "catalog" | "standalone_md"
    config_name: str
    instance_name: str
    schema_name: str
    table_name: str
    columns: List[Dict[str, Any]] = field(default_factory=list)
    primary_key_cols: List[str] = field(default_factory=list)
    foreign_keys: List[Dict[str, Any]] = field(default_factory=list)
    summary: Optional[str] = None
    existing_enrichment: Dict[str, Any] = field(default_factory=dict)
    raw_record: Dict[str, Any] = field(default_factory=dict)
    standalone_path: Optional[Path] = None
    standalone_frontmatter: Optional[Dict[str, Any]] = None
    standalone_body: str = ""

    # Populated during linking
    wikilinks: List[WikiLink] = field(default_factory=list)
    explicit_relationships: List[InferredRelationship] = field(default_factory=list)
    implicit_relationships: List[InferredRelationship] = field(default_factory=list)
    used_by: List[Dict[str, Any]] = field(default_factory=list)
    tldr: Optional[str] = None

    @property
    def full_key(self) -> Tuple[str, str, str, str]:
        return (self.config_name, self.instance_name, self.schema_name, self.table_name)

    @property
    def metadata_key(self) -> str:
        return f"{self.config_name}::{self.instance_name}::{self.schema_name}::{self.table_name}"

    @property
    def instance_group_key(self) -> Tuple[str, str]:
        return (self.config_name.lower(), self.instance_name.lower())


def _is_standalone_db_markdown(path: Path, fm: Optional[Dict[str, Any]], body: str) -> bool:
    name_low = path.name.lower()
    if name_low in {"database.md", "technology.md", "index.md", "log.md", "readme.md"}:
        return False
    if fm and str(fm.get("type") or "").strip().lower() == "database table":
        return True
    has_source_or_schema = bool(
        re.search(r"^#{1,3}\s+(?:Source|Schema|Columns)\b", body, re.MULTILINE)
    )
    has_table_marker = bool(
        re.search(r"^\|\s*Name\s*\|\s*Type\s*\|", body, re.MULTILINE)
        or re.search(r"^#{1,3}\s+Keys and Relationships\b", body, re.MULTILINE)
    )
    return has_source_or_schema and has_table_marker


def _parse_standalone_db_markdown(path: Path) -> Optional[TableNode]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    fm, body = split_frontmatter(text)
    if not _is_standalone_db_markdown(path, fm, body):
        return None

    cfg = str((fm or {}).get("config") or "")
    inst = str((fm or {}).get("instance") or "")
    sch = str((fm or {}).get("schema") or "")
    tbl = str((fm or {}).get("table") or "")

    # Extract from `## Source` bullets if not in frontmatter
    if not cfg:
        m = re.search(r"-\s*Configuration:\s*`([^`]+)`", body)
        if m:
            cfg = m.group(1)
    if not inst:
        m = re.search(r"-\s*Instance:\s*`([^`]+)`", body)
        if m:
            inst = m.group(1)
    if not sch:
        m = re.search(r"-\s*Schema:\s*`([^`]+)`", body)
        if m:
            sch = m.group(1)
    if not tbl:
        m = re.search(r"-\s*Table:\s*`([^`]+)`", body)
        if m:
            tbl = m.group(1)

    if (not sch or not tbl) and fm and fm.get("title") and "." in str(fm["title"]):
        parts = str(fm["title"]).split(".", 1)
        sch = sch or parts[0]
        tbl = tbl or parts[1]
    if not tbl:
        m = re.search(r"^#\s+([A-Za-z0-9_.\-]+)\.([A-Za-z0-9_\-]+)", body, re.MULTILINE)
        if m:
            sch = sch or m.group(1)
            tbl = m.group(2)

    if not cfg:
        cfg = "standalone"
    if not inst:
        inst = desanitize_segment(path.parent.parent.name) if path.parent.parent.name else "default"
    if not sch:
        sch = desanitize_segment(path.parent.name) if path.parent.name else "public"
    if not tbl:
        tbl = desanitize_segment(path.stem)

    # Parse columns from Markdown table
    columns: List[Dict[str, Any]] = []
    in_cols = False
    for line in body.splitlines():
        stripped = line.strip()
        if re.match(r"^#{1,3}\s+(?:Schema|Columns)\b", stripped):
            in_cols = True
            continue
        if in_cols and stripped.startswith("#"):
            in_cols = False
            continue
        if in_cols and stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not cells or cells[0].lower() == "name" or set(cells[0]) <= {"-", " "}:
                continue
            columns.append(
                {
                    "name": cells[0].strip("`"),
                    "data_type": cells[1].strip("`") if len(cells) > 1 else "unknown",
                }
            )

    # Parse PK / FKs from `## Keys and Relationships`
    primary_key_cols: List[str] = []
    foreign_keys: List[Dict[str, Any]] = []
    pk_match = re.search(r"-\s*Primary key:\s*(.+)", body)
    if pk_match:
        primary_key_cols = re.findall(r"`([^`]+)`", pk_match.group(1))
    for fk_match in re.finditer(
        r"-\s*`([^`]+)`\s*->\s*`([^`]+)\.([^`.]+)`",
        body,
    ):
        src_col, ref_target, ref_col = fk_match.groups()
        if "." in ref_target:
            ref_sch, ref_tbl = ref_target.split(".", 1)
        else:
            ref_sch, ref_tbl = sch, ref_target
        foreign_keys.append(
            {
                "column_name": src_col,
                "referenced_schema": ref_sch,
                "referenced_table": ref_tbl,
                "referenced_column": ref_col,
            }
        )

    return TableNode(
        source="standalone_md",
        config_name=cfg,
        instance_name=inst,
        schema_name=sch,
        table_name=tbl,
        columns=columns,
        primary_key_cols=primary_key_cols,
        foreign_keys=foreign_keys,
        summary=str((fm or {}).get("description") or "") or None,
        standalone_path=path,
        standalone_frontmatter=fm,
        standalone_body=body,
    )


def _node_from_catalog_record(record: Dict[str, Any]) -> TableNode:
    schema_desc = record.get("schema_description") or {}
    pk = schema_desc.get("primary_key") or {}
    pk_cols = list(pk.get("column_names") or []) if isinstance(pk, dict) else []
    ai_doc = record.get("ai_documentation") or {}
    existing_enrichment = (
        dict(record["enrichment"]) if isinstance(record.get("enrichment"), dict) else {}
    )
    return TableNode(
        source="catalog",
        config_name=str(record["config_name"]),
        instance_name=str(record["instance_name"]),
        schema_name=str(record["schema_name"]),
        table_name=str(record["table_name"]),
        columns=list(schema_desc.get("columns") or []),
        primary_key_cols=pk_cols,
        foreign_keys=list(schema_desc.get("foreign_keys") or []),
        summary=ai_doc.get("summary") or existing_enrichment.get("tldr"),
        existing_enrichment=existing_enrichment,
        raw_record=record,
        tldr=existing_enrichment.get("tldr") or ai_doc.get("summary"),
    )


def _resolve_target_in_instance(
    instance_nodes: Sequence[TableNode],
    *,
    source_schema: str,
    ref_schema: Optional[str],
    ref_table: str,
) -> Optional[TableNode]:
    tbl_low = ref_table.lower()
    if ref_schema:
        sch_low = ref_schema.lower()
        for node in instance_nodes:
            if node.schema_name.lower() == sch_low and node.table_name.lower() == tbl_low:
                return node

    same_schema = [
        node
        for node in instance_nodes
        if node.schema_name.lower() == source_schema.lower()
        and node.table_name.lower() == tbl_low
    ]
    if len(same_schema) == 1:
        return same_schema[0]

    any_schema = [node for node in instance_nodes if node.table_name.lower() == tbl_low]
    if len(any_schema) == 1:
        return any_schema[0]
    return None


def _infer_heuristic_implicit_fks(
    src: TableNode,
    instance_nodes: Sequence[TableNode],
    known_pairs: Set[Tuple[str, str, str]],
) -> List[Tuple[TableNode, str, str, str]]:
    """Return list of `(target_node, source_col, target_col, reason)` within same instance."""
    matches: List[Tuple[TableNode, str, str, str]] = []
    src_pk_low = {c.lower() for c in src.primary_key_cols}

    # Build lookup of target candidates in same instance
    targets_by_variant: Dict[str, List[TableNode]] = defaultdict(list)
    unique_pk_owners: Dict[str, List[TableNode]] = defaultdict(list)
    for tgt in instance_nodes:
        if tgt.full_key == src.full_key:
            continue
        for variant in _singular_variants(tgt.table_name):
            targets_by_variant[variant].append(tgt)
        if len(tgt.primary_key_cols) == 1:
            pk_col = tgt.primary_key_cols[0].lower()
            if pk_col not in _GENERIC_PK_NAMES:
                unique_pk_owners[pk_col].append(tgt)

    for col in src.columns:
        col_name = str(col.get("name") or "").strip()
        if not col_name:
            continue
        col_low = col_name.lower()
        if col_low in src_pk_low:
            continue

        matched_target: Optional[TableNode] = None
        matched_pk_col: Optional[str] = None
        reason = ""

        # Pattern 1: `<table_stem>_id`
        if col_low.endswith("_id") and len(col_low) > 3:
            stem = col_low[:-3]
            candidates = targets_by_variant.get(stem, [])
            if len(candidates) == 1:
                tgt = candidates[0]
                if len(tgt.primary_key_cols) == 1:
                    matched_target = tgt
                    matched_pk_col = tgt.primary_key_cols[0]
                else:
                    id_cols = [c["name"] for c in tgt.columns if str(c.get("name", "")).lower() == "id"]
                    if id_cols:
                        matched_target = tgt
                        matched_pk_col = id_cols[0]
                if matched_target and matched_pk_col:
                    reason = f"Column naming match (`{col_name}` -> `{tgt.table_name}.{matched_pk_col}`)"

        # Pattern 2: Exact domain-specific PK column name match (e.g. `customer_uuid`)
        if matched_target is None and col_low in unique_pk_owners:
            owners = unique_pk_owners[col_low]
            if len(owners) == 1:
                matched_target = owners[0]
                matched_pk_col = matched_target.primary_key_cols[0]
                reason = f"Shared domain key name (`{col_name}` matches PK `{matched_target.table_name}.{matched_pk_col}`)"

        if matched_target is not None and matched_pk_col is not None:
            pair_key = (col_low, matched_target.schema_name.lower(), matched_target.table_name.lower())
            if pair_key not in known_pairs:
                known_pairs.add(pair_key)
                matches.append((matched_target, col_name, matched_pk_col, reason))

    return matches


def _ai_infer_cross_instance_links(
    nodes: Sequence[TableNode],
    known_edges: Set[Tuple[str, str, str, str, str, str]],
    llm_client: LLMJsonClient,
    warnings: Optional[List[str]] = None,
) -> List[Tuple[TableNode, str, TableNode, str, str, str]]:
    return infer_cross_instance_links_ai(
        nodes,
        known_edges,
        llm_client,
        singular_variants_fn=_singular_variants,
        warnings=warnings,
    )


def existing_edge_keys(nodes: Iterable[TableNode]) -> Set[Tuple[str, str, str, str, str, str]]:
    """``(src instance, src schema, src table, src column, tgt schema, tgt table)`` (lower-case) of every explicit and
    implicit relationship already present on ``nodes`` (used to skip duplicates of later passes)."""
    keys: Set[Tuple[str, str, str, str, str, str]] = set()
    by_key = {n.metadata_key: n for n in nodes}
    for node in by_key.values():
        for rel in [*node.explicit_relationships, *node.implicit_relationships]:
            tgt = by_key.get(rel.target_table_key)
            if tgt is None:
                continue
            keys.add(
                (
                    node.instance_name.lower(),
                    node.schema_name.lower(),
                    node.table_name.lower(),
                    rel.source_column.lower(),
                    tgt.schema_name.lower(),
                    tgt.table_name.lower(),
                )
            )
    return keys


def add_implicit_relationship(
    src: TableNode,
    tgt: TableNode,
    src_col: str,
    tgt_col: str,
    *,
    confidence: str,
    reason: str,
    origin: str = "ai",
    provenance: Optional[str] = None,
) -> None:
    """Record an implicit FK ``src.src_col -> tgt.tgt_col`` (relationship, forward and reverse wikilinks)."""
    out_wl = make_table_wikilink(
        tgt.config_name,
        tgt.instance_name,
        tgt.schema_name,
        tgt.table_name,
        relation="implicit_fk",
        source_column=src_col,
        target_column=tgt_col,
        confidence=confidence,  # type: ignore[arg-type]
        origin=origin,  # type: ignore[arg-type]
        reason=reason,
    )
    back_wl = make_table_wikilink(
        src.config_name,
        src.instance_name,
        src.schema_name,
        src.table_name,
        relation="pk_referenced_by",
        source_column=src_col,
        target_column=tgt_col,
        confidence=confidence,  # type: ignore[arg-type]
        origin=origin,  # type: ignore[arg-type]
        reason=reason,
    )
    if provenance:
        out_wl = out_wl.model_copy(update={"provenance": provenance})
        back_wl = back_wl.model_copy(update={"provenance": provenance})
    src.wikilinks.append(out_wl)
    src.implicit_relationships.append(
        InferredRelationship(
            source_table_key=src.metadata_key,
            source_column=src_col,
            target_table_key=tgt.metadata_key,
            target_column=tgt_col,
            target_wikilink=out_wl.to_wikilink(),
            confidence=confidence,  # type: ignore[arg-type]
            origin=origin,  # type: ignore[arg-type]
            reason=reason,
            provenance=provenance,  # type: ignore[arg-type]
        )
    )
    tgt.wikilinks.append(back_wl)
    src.wikilinks = dedupe_wikilinks(src.wikilinks)
    tgt.wikilinks = dedupe_wikilinks(tgt.wikilinks)


@dataclass
class DBLinkerResult:
    nodes: List[TableNode]
    ai_warnings: List[str] = field(default_factory=list)
    explicit_count: int = 0
    implicit_count: int = 0


def link_database_tables(
    *,
    catalog_records: Iterable[Dict[str, Any]],
    standalone_paths: Iterable[Path] = (),
    config_filter: Optional[str] = None,
    instance_filter: Optional[str] = None,
    use_ai: bool = False,
    ai_model: Optional[str] = None,
) -> DBLinkerResult:
    """Index DB tables (catalog + standalone .md) and link explicit, heuristic, and AI PK/FKs."""
    nodes_by_key: Dict[Tuple[str, str, str, str], TableNode] = {}

    for rec in catalog_records:
        if not all(rec.get(k) for k in ("config_name", "instance_name", "schema_name", "table_name")):
            continue
        node = _node_from_catalog_record(rec)
        if config_filter and node.config_name != config_filter:
            continue
        if instance_filter and node.instance_name != instance_filter:
            continue
        nodes_by_key[node.full_key] = node

    # Discover standalone DB Markdown docs under provided paths
    for p in standalone_paths:
        md_files = [p] if p.is_file() and p.suffix.lower() == ".md" else (sorted(p.rglob("*.md")) if p.is_dir() else [])
        for md_path in md_files:
            # Skip generated Irides export directories so we do not double-process exports
            parts_low = {part.lower() for part in md_path.parts}
            if "exports" in parts_low and ("okf" in parts_low or "markdown" in parts_low):
                continue
            parsed = _parse_standalone_db_markdown(md_path)
            if parsed is None:
                continue
            if config_filter and parsed.config_name != config_filter:
                continue
            if instance_filter and parsed.instance_name != instance_filter:
                continue
            if parsed.full_key not in nodes_by_key:
                nodes_by_key[parsed.full_key] = parsed

    nodes = list(nodes_by_key.values())
    by_instance: Dict[Tuple[str, str], List[TableNode]] = defaultdict(list)
    for node in nodes:
        node.wikilinks.extend(
            make_base_db_wikilinks(node.config_name, node.instance_name, node.schema_name)
        )
        by_instance[node.instance_group_key].append(node)

    explicit_count = 0
    implicit_count = 0
    ai_warnings: List[str] = []

    llm_client: Optional[LLMJsonClient] = None
    if use_ai:
        candidate = LLMJsonClient(model_name=ai_model)
        if candidate.has_api_key():
            llm_client = candidate
        else:
            ai_warnings.append(
                "use_ai=True requested for DB PK/FK enrichment, but no LLM API key is configured; falling back to deterministic linking."
            )

    for _inst_key, inst_nodes in by_instance.items():
        known_pairs_for_src: Dict[Tuple[str, str, str, str], Set[Tuple[str, str, str]]] = defaultdict(set)
        known_edge_tuples: Set[Tuple[str, str, str, str, str]] = set()

        # Pass A: Explicit FKs
        for src in inst_nodes:
            for fk in src.foreign_keys:
                col_name = str(fk.get("column_name") or "").strip()
                ref_tbl = str(fk.get("referenced_table") or "").strip()
                ref_sch = fk.get("referenced_schema")
                ref_col = str(fk.get("referenced_column") or "").strip()
                if not col_name or not ref_tbl:
                    continue
                tgt = _resolve_target_in_instance(
                    inst_nodes,
                    source_schema=src.schema_name,
                    ref_schema=str(ref_sch) if ref_sch else None,
                    ref_table=ref_tbl,
                )
                if tgt is None or tgt.full_key == src.full_key:
                    continue

                known_pairs_for_src[src.full_key].add(
                    (col_name.lower(), tgt.schema_name.lower(), tgt.table_name.lower())
                )
                known_edge_tuples.add(
                    (
                        src.schema_name.lower(),
                        src.table_name.lower(),
                        col_name.lower(),
                        tgt.schema_name.lower(),
                        tgt.table_name.lower(),
                    )
                )

                out_wl = make_table_wikilink(
                    tgt.config_name,
                    tgt.instance_name,
                    tgt.schema_name,
                    tgt.table_name,
                    relation="fk",
                    source_column=col_name,
                    target_column=ref_col or None,
                    confidence="high",
                    origin="explicit",
                )
                src.wikilinks.append(out_wl)
                src.explicit_relationships.append(
                    InferredRelationship(
                        source_table_key=src.metadata_key,
                        source_column=col_name,
                        target_table_key=tgt.metadata_key,
                        target_column=ref_col or "",
                        target_wikilink=out_wl.to_wikilink(),
                        confidence="high",
                        origin="explicit",
                    )
                )
                tgt.wikilinks.append(
                    make_table_wikilink(
                        src.config_name,
                        src.instance_name,
                        src.schema_name,
                        src.table_name,
                        relation="pk_referenced_by",
                        source_column=col_name,
                        target_column=ref_col or None,
                        confidence="high",
                        origin="explicit",
                    )
                )
                explicit_count += 1

        # Pass B: Heuristic implicit FKs (zero-AI)
        for src in inst_nodes:
            for tgt, src_col, tgt_col, reason in _infer_heuristic_implicit_fks(
                src, inst_nodes, known_pairs_for_src[src.full_key]
            ):
                known_edge_tuples.add(
                    (
                        src.schema_name.lower(),
                        src.table_name.lower(),
                        src_col.lower(),
                        tgt.schema_name.lower(),
                        tgt.table_name.lower(),
                    )
                )
                out_wl = make_table_wikilink(
                    tgt.config_name,
                    tgt.instance_name,
                    tgt.schema_name,
                    tgt.table_name,
                    relation="implicit_fk",
                    source_column=src_col,
                    target_column=tgt_col,
                    confidence="medium",
                    origin="heuristic",
                    reason=reason,
                )
                src.wikilinks.append(out_wl)
                src.implicit_relationships.append(
                    InferredRelationship(
                        source_table_key=src.metadata_key,
                        source_column=src_col,
                        target_table_key=tgt.metadata_key,
                        target_column=tgt_col,
                        target_wikilink=out_wl.to_wikilink(),
                        confidence="medium",
                        origin="heuristic",
                        reason=reason,
                    )
                )
                tgt.wikilinks.append(
                    make_table_wikilink(
                        src.config_name,
                        src.instance_name,
                        src.schema_name,
                        src.table_name,
                        relation="pk_referenced_by",
                        source_column=src_col,
                        target_column=tgt_col,
                        confidence="medium",
                        origin="heuristic",
                        reason=reason,
                    )
                )
                implicit_count += 1

        # Pass C: Opt-in AI implicit FKs & TL;DRs
        if llm_client is not None and len(inst_nodes) >= 2:
            try:
                ai_edges, ai_tldrs = _ai_infer_instance_links(
                    inst_nodes, known_edge_tuples, llm_client, ai_warnings
                )
                for src_node, src_col, tgt_node, tgt_col, conf, reason in ai_edges:
                    out_wl = make_table_wikilink(
                        tgt_node.config_name,
                        tgt_node.instance_name,
                        tgt_node.schema_name,
                        tgt_node.table_name,
                        relation="implicit_fk",
                        source_column=src_col,
                        target_column=tgt_col,
                        confidence=conf,  # type: ignore[arg-type]
                        origin="ai",
                        reason=reason,
                    )
                    src_node.wikilinks.append(out_wl)
                    src_node.implicit_relationships.append(
                        InferredRelationship(
                            source_table_key=src_node.metadata_key,
                            source_column=src_col,
                            target_table_key=tgt_node.metadata_key,
                            target_column=tgt_col,
                            target_wikilink=out_wl.to_wikilink(),
                            confidence=conf,  # type: ignore[arg-type]
                            origin="ai",
                            reason=reason,
                        )
                    )
                    tgt_node.wikilinks.append(
                        make_table_wikilink(
                            src_node.config_name,
                            src_node.instance_name,
                            src_node.schema_name,
                            src_node.table_name,
                            relation="pk_referenced_by",
                            source_column=src_col,
                            target_column=tgt_col,
                            confidence=conf,  # type: ignore[arg-type]
                            origin="ai",
                            reason=reason,
                        )
                    )
                    implicit_count += 1

                for node in inst_nodes:
                    tldr = ai_tldrs.get(f"{node.schema_name}.{node.table_name}".lower()) or ai_tldrs.get(
                        node.table_name.lower()
                    )
                    if tldr:
                        node.tldr = tldr
            except Exception as exc:
                ai_warnings.append(
                    f"AI PK/FK enrichment failed for instance '{inst_nodes[0].instance_name}': {exc}"
                )

    # Pass D: opt-in AI cross-instance implicit FKs within the same configuration
    if llm_client is not None and len({n.instance_group_key for n in nodes}) > 1:
        try:
            cross_edges = _ai_infer_cross_instance_links(
                nodes, existing_edge_keys(nodes), llm_client, ai_warnings
            )
            for src_node, src_col, tgt_node, tgt_col, conf, reason in cross_edges:
                add_implicit_relationship(
                    src_node,
                    tgt_node,
                    src_col,
                    tgt_col,
                    confidence=conf,
                    reason=reason,
                    origin="ai",
                    provenance="ai-unverified",
                )
                implicit_count += 1
        except Exception as exc:
            ai_warnings.append(f"AI cross-instance PK/FK enrichment failed: {exc}")

    for node in nodes:
        node.wikilinks = dedupe_wikilinks(node.wikilinks)

    return DBLinkerResult(
        nodes=nodes,
        ai_warnings=ai_warnings,
        explicit_count=explicit_count,
        implicit_count=implicit_count,
    )
