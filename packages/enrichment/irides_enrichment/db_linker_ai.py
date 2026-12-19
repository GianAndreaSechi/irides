"""AI-assisted intra-instance (batched) and cross-instance implicit FK inference for DB tables."""

from __future__ import annotations

from collections import defaultdict
import json
import os
import re
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from irides_core.ai.ai_service import LLMJsonClient

if TYPE_CHECKING:
    from .db_linker import TableNode

DEFAULT_LINKER_BATCH_CHARS = 160_000
DEFAULT_LINKER_BATCH_TABLES = 120
DEFAULT_LINKER_MAX_BATCHES = 40


def _positive_int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _table_payload(node: "TableNode") -> Dict[str, Any]:
    return {
        "schema": node.schema_name,
        "table": node.table_name,
        "primary_key": node.primary_key_cols,
        "columns": [
            {"name": c.get("name"), "type": c.get("data_type")}
            for c in node.columns[:40]
        ],
        "explicit_fks": [
            {
                "column": fk.get("column_name"),
                "to": f"{fk.get('referenced_schema') or node.schema_name}.{fk.get('referenced_table')}.{fk.get('referenced_column')}",
            }
            for fk in node.foreign_keys
        ],
    }


def _plan_batches(
    instance_name: str,
    ordered_nodes: Sequence["TableNode"],
    payloads: Sequence[Dict[str, Any]],
    *,
    max_chars: int,
    max_tables: int,
) -> List[List[int]]:
    """Pack table indices into batches bounded by table count and serialized payload size."""
    base_chars = len(json.dumps({"instance": instance_name, "tables": []}, ensure_ascii=False))
    other_index_chars = len(
        json.dumps(
            [
                {
                    "schema": n.schema_name,
                    "table": n.table_name,
                    "primary_key": n.primary_key_cols,
                }
                for n in ordered_nodes
            ],
            ensure_ascii=False,
        )
    )
    base_chars += other_index_chars
    batches: List[List[int]] = []
    current: List[int] = []
    current_chars = base_chars
    for idx, payload in enumerate(payloads):
        payload_chars = len(json.dumps(payload, ensure_ascii=False))
        would_exceed = (
            len(current) >= max_tables
            or (current and current_chars + payload_chars + 2 > max_chars)
        )
        if would_exceed and current:
            batches.append(current)
            current = []
            current_chars = base_chars
        current.append(idx)
        current_chars += payload_chars + 2
    if current:
        batches.append(current)
    return batches


def infer_instance_links_ai(
    instance_nodes: Sequence["TableNode"],
    known_explicit_or_heuristic: Set[Tuple[str, str, str, str, str]],
    llm_client: LLMJsonClient,
    warnings: Optional[List[str]] = None,
) -> Tuple[List[Tuple["TableNode", str, "TableNode", str, str, str]], Dict[str, str]]:
    """Ask LLMJsonClient for non-obvious implicit FKs and optional short TL;DRs within one instance.

    Tables are sent in token-bounded batches (``IRIDES_ENRICH_BATCH_CHARS``, ``IRIDES_ENRICH_BATCH_TABLES``);
    each batch also receives a compact index (schema, table, primary key) of the remaining tables of the
    instance so cross-schema/cross-batch relationships can still be proposed and validated.
    Instances needing more than ``IRIDES_ENRICH_MAX_BATCHES`` batches are skipped with a warning.
    """
    instance_name = instance_nodes[0].instance_name
    ordered_nodes = sorted(
        instance_nodes, key=lambda n: (n.schema_name.lower(), n.table_name.lower())
    )
    node_by_schema_table: Dict[Tuple[str, str], "TableNode"] = {}
    cols_by_node: Dict[Tuple[str, str], Dict[str, str]] = {}
    payloads: List[Dict[str, Any]] = []
    for node in ordered_nodes:
        key = (node.schema_name.lower(), node.table_name.lower())
        node_by_schema_table[key] = node
        cols_by_node[key] = {
            str(c.get("name") or "").lower(): str(c.get("name") or "")
            for c in node.columns
            if c.get("name")
        }
        payloads.append(_table_payload(node))

    max_chars = _positive_int_env("IRIDES_ENRICH_BATCH_CHARS", DEFAULT_LINKER_BATCH_CHARS)
    max_tables = _positive_int_env("IRIDES_ENRICH_BATCH_TABLES", DEFAULT_LINKER_BATCH_TABLES)
    max_batches = _positive_int_env("IRIDES_ENRICH_MAX_BATCHES", DEFAULT_LINKER_MAX_BATCHES)
    batches = _plan_batches(
        instance_name, ordered_nodes, payloads, max_chars=max_chars, max_tables=max_tables
    )
    if len(batches) > max_batches:
        if warnings is not None:
            warnings.append(
                f"AI PK/FK enrichment skipped for instance '{instance_name}': needs {len(batches)} "
                f"batches (> IRIDES_ENRICH_MAX_BATCHES={max_batches})"
            )
        return [], {}

    system_prompt = (
        "You analyze tables belonging to a SINGLE database instance. "
        "Identify implicit foreign-key relationships (columns referencing another table's key without an explicit FK constraint) "
        "and provide a concise 1-sentence TL;DR per table when helpful. "
        "Only cite schemas, tables, and column names present in the input JSON. "
        "'other_tables' lists the remaining tables of the same instance (schema, table, primary key only); "
        "implicit_fks may reference them. "
        "Return strict JSON matching: "
        '{"implicit_fks": [{"source_schema": str, "source_table": str, "source_column": str, '
        '"target_schema": str, "target_table": str, "target_column": str, '
        '"confidence": "high"|"medium"|"low", "reason": str}], '
        '"table_tldrs": {"schema.table": str}}.'
    )

    validated: List[Tuple["TableNode", str, "TableNode", str, str, str]] = []
    tldrs: Dict[str, str] = {}
    total_batches = len(batches)

    for batch_no, batch_indices in enumerate(batches, start=1):
        batch_set = set(batch_indices)
        other_tables = [
            {
                "schema": ordered_nodes[i].schema_name,
                "table": ordered_nodes[i].table_name,
                "primary_key": ordered_nodes[i].primary_key_cols,
            }
            for i in range(len(ordered_nodes))
            if i not in batch_set
        ]
        user_payload: Dict[str, Any] = {
            "instance": instance_name,
            "tables": [payloads[i] for i in batch_indices],
        }
        if other_tables:
            user_payload["other_tables"] = other_tables
        label = (
            f"db_linker:{instance_name}"
            if total_batches == 1
            else f"db_linker:{instance_name} [{batch_no}/{total_batches}]"
        )
        try:
            raw = (
                llm_client.complete_json(
                    system_prompt,
                    json.dumps(user_payload, ensure_ascii=False),
                    context_label=label,
                )
                or {}
            )
        except Exception as exc:
            if total_batches == 1:
                raise
            if warnings is not None:
                warnings.append(
                    f"AI PK/FK enrichment failed for instance '{instance_name}' "
                    f"batch {batch_no}/{total_batches}: {exc}"
                )
            continue

        for item in raw.get("implicit_fks") or []:
            if not isinstance(item, dict):
                continue
            s_sch = str(item.get("source_schema") or "").lower()
            s_tbl = str(item.get("source_table") or "").lower()
            s_col_in = str(item.get("source_column") or "").lower()
            t_sch = str(item.get("target_schema") or "").lower()
            t_tbl = str(item.get("target_table") or "").lower()
            t_col_in = str(item.get("target_column") or "").lower()

            src_node = node_by_schema_table.get((s_sch, s_tbl))
            tgt_node = node_by_schema_table.get((t_sch, t_tbl))
            if src_node is None or tgt_node is None or src_node.full_key == tgt_node.full_key:
                continue

            src_col = cols_by_node[(s_sch, s_tbl)].get(s_col_in)
            tgt_col = cols_by_node[(t_sch, t_tbl)].get(t_col_in)
            if not src_col or not tgt_col:
                continue

            dedupe_key = (s_sch, s_tbl, s_col_in, t_sch, t_tbl)
            if dedupe_key in known_explicit_or_heuristic:
                continue
            known_explicit_or_heuristic.add(dedupe_key)

            conf = str(item.get("confidence") or "medium").lower()
            if conf not in {"high", "medium", "low"}:
                conf = "medium"
            reason = str(item.get("reason") or "AI-inferred implicit relationship").strip()
            validated.append((src_node, src_col, tgt_node, tgt_col, conf, reason))

        raw_tldrs = raw.get("table_tldrs")
        if isinstance(raw_tldrs, dict):
            for k, v in raw_tldrs.items():
                if isinstance(v, str) and v.strip():
                    tldrs.setdefault(str(k).lower(), v.strip())

    return validated, tldrs


def _type_family(data_type: Any) -> str:
    t = re.sub(r"\(.*\)", "", str(data_type or "")).strip().lower()
    if any(k in t for k in ("int", "serial", "number", "numeric", "decimal", "real", "double", "float")):
        return "numeric"
    if any(k in t for k in ("char", "text", "string", "clob")):
        return "text"
    if "bool" in t:
        return "bool"
    if "uuid" in t or "uniqueidentifier" in t:
        return "uuid"
    if any(k in t for k in ("date", "time", "timestamp")):
        return "temporal"
    if any(k in t for k in ("json", "object", "struct", "array", "map")):
        return "complex"
    if "byte" in t or "blob" in t or "binary" in t:
        return "binary"
    return t or "unknown"


def _cross_instance_name_evidence(
    src_node: "TableNode",
    src_col: str,
    tgt_node: "TableNode",
    tgt_col: str,
    singular_variants_fn: Callable[[str], Set[str]],
) -> bool:
    s = src_col.lower()
    t = tgt_col.lower()
    if s == t:
        return True
    if s.endswith("_" + t):
        return True
    if t in {c.lower() for c in tgt_node.primary_key_cols}:
        stems = singular_variants_fn(tgt_node.table_name)
        return any(stem and stem in s for stem in stems)
    return False


def infer_cross_instance_links_ai(
    nodes: Sequence["TableNode"],
    known_edges: Set[Tuple[str, str, str, str, str, str]],
    llm_client: LLMJsonClient,
    *,
    singular_variants_fn: Callable[[str], Set[str]],
    warnings: Optional[List[str]] = None,
) -> List[Tuple["TableNode", str, "TableNode", str, str, str]]:
    """Hypothesize implicit FKs across different instances of the same config (bounded, validated)."""
    by_config: Dict[str, List["TableNode"]] = defaultdict(list)
    for node in nodes:
        by_config[node.config_name.lower()].append(node)
    max_chars = _positive_int_env("IRIDES_ENRICH_BATCH_CHARS", DEFAULT_LINKER_BATCH_CHARS)
    max_tables = _positive_int_env("IRIDES_ENRICH_BATCH_TABLES", DEFAULT_LINKER_BATCH_TABLES)
    max_batches = _positive_int_env("IRIDES_ENRICH_MAX_BATCHES", DEFAULT_LINKER_MAX_BATCHES)
    system_prompt = (
        "You analyze database tables coming from DIFFERENT instances of the same configuration. "
        "Hypothesize cross-instance foreign-key relationships (same logical entity replicated across databases) "
        "only when column names, types or table names support it. "
        "Only cite instances, schemas, tables and columns present in the input JSON. "
        "Return strict JSON matching: "
        '{"cross_instance_fks": [{"source_instance": str, "source_schema": str, "source_table": str, '
        '"source_column": str, "target_instance": str, "target_schema": str, "target_table": str, '
        '"target_column": str, "confidence": "high"|"medium"|"low", "reason": str}]}'
    )
    out: List[Tuple["TableNode", str, "TableNode", str, str, str]] = []
    for cfg, cfg_nodes in sorted(by_config.items()):
        instances = {n.instance_name.lower() for n in cfg_nodes}
        if len(instances) < 2:
            continue
        ordered = sorted(cfg_nodes, key=lambda n: (n.instance_name.lower(), n.schema_name.lower(), n.table_name.lower()))
        lookup: Dict[Tuple[str, str, str], "TableNode"] = {
            (n.instance_name.lower(), n.schema_name.lower(), n.table_name.lower()): n for n in ordered
        }
        cols_by: Dict[Tuple[str, str, str], Dict[str, str]] = {
            k: {str(c.get("name") or "").lower(): str(c.get("name") or "") for c in n.columns if c.get("name")}
            for k, n in lookup.items()
        }
        types_by: Dict[Tuple[str, str, str], Dict[str, str]] = {
            k: {str(c.get("name") or "").lower(): str(c.get("data_type") or "") for c in n.columns if c.get("name")}
            for k, n in lookup.items()
        }
        payloads = []
        for n in ordered:
            p = _table_payload(n)
            p["instance"] = n.instance_name
            payloads.append(p)
        base_chars = len(json.dumps({"config": cfg, "tables": []}, ensure_ascii=False))
        batches: List[List[int]] = []
        cur: List[int] = []
        cur_chars = base_chars
        for idx, p in enumerate(payloads):
            pc = len(json.dumps(p, ensure_ascii=False))
            if cur and (len(cur) >= max_tables or cur_chars + pc + 2 > max_chars):
                batches.append(cur)
                cur, cur_chars = [], base_chars
            cur.append(idx)
            cur_chars += pc + 2
        if cur:
            batches.append(cur)
        if len(batches) > max_batches:
            if warnings is not None:
                warnings.append(
                    f"AI cross-instance PK/FK enrichment skipped for config '{cfg}': needs {len(batches)} "
                    f"batches (> IRIDES_ENRICH_MAX_BATCHES={max_batches})"
                )
            continue
        for batch_no, idxs in enumerate(batches, start=1):
            payload = {"config": cfg, "tables": [payloads[i] for i in idxs]}
            label = (
                f"db_linker_cross:{cfg}" if len(batches) == 1 else f"db_linker_cross:{cfg} [{batch_no}/{len(batches)}]"
            )
            try:
                raw = llm_client.complete_json(
                    system_prompt, json.dumps(payload, ensure_ascii=False), context_label=label
                ) or {}
            except Exception as exc:
                if len(batches) == 1:
                    if warnings is not None:
                        warnings.append(f"AI cross-instance PK/FK enrichment failed for config '{cfg}': {exc}")
                elif warnings is not None:
                    warnings.append(
                        f"AI cross-instance PK/FK enrichment failed for config '{cfg}' "
                        f"batch {batch_no}/{len(batches)}: {exc}"
                    )
                continue
            for item in raw.get("cross_instance_fks") or []:
                if not isinstance(item, dict):
                    continue
                s_key = (
                    str(item.get("source_instance") or "").lower(),
                    str(item.get("source_schema") or "").lower(),
                    str(item.get("source_table") or "").lower(),
                )
                t_key = (
                    str(item.get("target_instance") or "").lower(),
                    str(item.get("target_schema") or "").lower(),
                    str(item.get("target_table") or "").lower(),
                )
                src_node = lookup.get(s_key)
                tgt_node = lookup.get(t_key)
                if src_node is None or tgt_node is None or src_node.full_key == tgt_node.full_key:
                    continue
                s_col_in = str(item.get("source_column") or "").lower()
                t_col_in = str(item.get("target_column") or "").lower()
                src_col = cols_by[s_key].get(s_col_in)
                tgt_col = cols_by[t_key].get(t_col_in)
                if not src_col or not tgt_col:
                    continue
                src_family = _type_family(types_by[s_key].get(s_col_in))
                tgt_family = _type_family(types_by[t_key].get(t_col_in))
                if src_family != tgt_family or src_family == "unknown":
                    continue
                if not _cross_instance_name_evidence(
                    src_node, src_col, tgt_node, tgt_col, singular_variants_fn
                ):
                    continue
                edge_key = (
                    src_node.instance_name.lower(),
                    src_node.schema_name.lower(),
                    src_node.table_name.lower(),
                    src_col.lower(),
                    tgt_node.schema_name.lower(),
                    tgt_node.table_name.lower(),
                )
                if edge_key in known_edges:
                    continue
                known_edges.add(edge_key)
                conf = str(item.get("confidence") or "low").lower()
                if conf not in {"high", "medium", "low"}:
                    conf = "low"
                reason = str(item.get("reason") or "AI-inferred cross-instance relationship").strip()
                out.append((src_node, src_col, tgt_node, tgt_col, conf, reason))
    return out
