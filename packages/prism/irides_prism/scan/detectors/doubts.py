# irides-prism: ignore-file
"""Doubts report: things the static scan could not establish with confidence."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from irides_core import DatabaseInstanceEntry, DatabaseTableEntry, DocEvidence, DoubtEntry

from ...security import redact_secrets
from .paths import truncate_words


JS_ORM_TECH_IDS = frozenset({"typeorm", "sequelize", "objection", "knex", "drizzle-orm", "mongoose"})  # not prisma: schema.prisma always yields tables
_JS_ORM_LABELS = {"typeorm": "TypeORM", "sequelize": "Sequelize", "objection": "Objection", "knex": "Knex", "drizzle-orm": "Drizzle", "mongoose": "Mongoose"}


def build_doubts(
    instances: List[DatabaseInstanceEntry],
    tables: List[DatabaseTableEntry],
    *,
    inferred_type: Optional[str],
    inferred_tables: List[DatabaseTableEntry],
    unparsed: Dict[Tuple[str, int], str],
    system_access: Optional[List[Tuple[str, int]]] = None,
    php_project: Optional[DocEvidence] = None,
    php_orm_techs: Optional[Dict[str, Optional[DocEvidence]]] = None,
    js_project: Optional[DocEvidence] = None,
    js_orm_techs: Optional[Dict[str, Optional[DocEvidence]]] = None,
) -> List[DoubtEntry]:
    doubts: List[DoubtEntry] = []
    if php_project is not None and not instances:
        doubts.append(
            DoubtEntry(
                kind="php_no_connection",
                subject="php",
                reason="PHP project: no database connection found statically (check .env / secrets / runtime config).",
                evidence=[php_project],
            )
        )
    if php_project is not None and php_orm_techs and not tables:
        names = sorted(php_orm_techs)
        doubts.append(
            DoubtEntry(
                kind="orm_no_tables",
                subject=", ".join(names),
                reason=(
                    "Doctrine/Laravel detected but no table found (entities without explicit table names, "
                    "or XML/YAML mappings, are not parsed)."
                ),
                evidence=[php_orm_techs[n] for n in names if php_orm_techs[n] is not None][:3],
            )
        )
    if js_project is not None and js_orm_techs and not tables:
        # Separate from the PHP doubt (a polyglot project gets one `orm_no_tables` per ecosystem; both are pruned together by AI).
        names = sorted(js_orm_techs)
        label = "/".join(_JS_ORM_LABELS.get(n, n) for n in names)
        doubts.append(
            DoubtEntry(
                kind="orm_no_tables",
                subject=", ".join(names),
                reason=f"{label} detected but no table found statically (dynamic table names, or patterns not supported).",
                evidence=[js_orm_techs[n] for n in names if js_orm_techs[n] is not None][:3],
            )
        )
    for inst in instances:
        subject = f"{inst.db_type}:{inst.instance}" if inst.instance else inst.db_type
        if inst.dependency_only:
            doubts.append(
                DoubtEntry(
                    kind="dependency_only_instance",
                    subject=subject,
                    reason="Only declared as a dependency (manifest / technology stack); no code, config or infrastructure usage was found.",
                    evidence=inst.evidence[:3],
                )
            )
        elif inst.confidence == "low":
            doubts.append(
                DoubtEntry(
                    kind="low_confidence_instance",
                    subject=subject,
                    reason="Only low-confidence evidence (e.g. tests/fixtures paths or weak hints).",
                    evidence=inst.evidence[:3],
                )
            )
    for tbl in tables:
        subject = f"{tbl.schema_name}.{tbl.table}" if tbl.schema_name else tbl.table
        if tbl.from_fixtures:
            doubts.append(
                DoubtEntry(
                    kind="fixture_only_table",
                    subject=subject,
                    reason="All evidence is under tests/fixtures/examples paths; it may not be used by production code.",
                    evidence=tbl.evidence[:3],
                )
            )
        if tbl.dynamic:
            doubts.append(
                DoubtEntry(
                    kind="dynamic_table",
                    subject=subject,
                    reason="Table name is a template resolved at runtime; the concrete tables cannot be determined statically.",
                    evidence=tbl.evidence[:3],
                )
            )
    if inferred_type and inferred_tables:
        evidence: List[DocEvidence] = []
        for tbl in inferred_tables[:3]:
            evidence.extend(tbl.evidence[:1])
        doubts.append(
            DoubtEntry(
                kind="inferred_db_type",
                subject=inferred_type,
                reason=(
                    f"{len(inferred_tables)} table(s) had no explicit database type; '{inferred_type}' was "
                    "assigned because it is the only instance with concrete usage evidence."
                ),
                evidence=evidence,
            )
        )
    if system_access:
        seen_paths: List[str] = []
        evidence_items: List[DocEvidence] = []
        for path, line in system_access:
            if path in seen_paths:
                continue
            seen_paths.append(path)
            evidence_items.append(
                DocEvidence(path=path, line=line or None, detail="system catalog query")
            )
            if len(evidence_items) >= 8:
                break
        doubts.append(
            DoubtEntry(
                kind="system_catalog_access",
                subject="system catalogs",
                reason=(
                    "The project queries database system catalogs (information_schema, pg_catalog, sqlite_master, ...); "
                    "these objects are excluded from the tables list."
                ),
                evidence=evidence_items,
            )
        )
    for (path, line), snippet in unparsed.items():
        collapsed = truncate_words(redact_secrets(" ".join(snippet.split())), 80)
        doubts.append(
            DoubtEntry(
                kind="unparsed_sql",
                subject=collapsed,
                reason="SQL string found but no table could be parsed (dynamic or unsupported SQL).",
                evidence=[DocEvidence(path=path, line=line, detail="embedded SQL")],
            )
        )

    order = [
        "dependency_only_instance",
        "low_confidence_instance",
        "inferred_db_type",
        "fixture_only_table",
        "dynamic_table",
        "unparsed_sql",
        "system_catalog_access",
        "php_no_connection",
        "orm_no_tables",
    ]

    order_map = {kind: idx for idx, kind in enumerate(order)}

    def sort_key(d: DoubtEntry) -> Tuple[int, str, str, int]:
        ev = d.evidence[0] if d.evidence else None
        return (order_map.get(d.kind, len(order)), d.subject, ev.path if ev else "", (ev.line or 0) if ev else 0)

    return sorted(doubts, key=sort_key)
