"""Static-document summary shared by the refiner prompt and the agent seed.

One place describes how the deterministic documents (instances, tables, technologies, doubts) are shown to a model:
``full`` rows are the complete (``exclude_none``) models used by the refiner bundle, ``compact`` rows carry provenance
and evidence references and are used to seed the agent.
"""

from __future__ import annotations

from typing import Any, Dict, List

from irides_core import DatabaseOverviewDoc, TechnologyOverviewDoc

REFINER_MAX_DOUBTS = 30
AGENT_MAX_TABLES = 150
AGENT_MAX_DOUBTS = 60


def evidence_refs(items: Any, limit: int = 3) -> List[str]:
    return [f"{e.path}:{e.line}" if e.line else e.path for e in list(items)[:limit]]


def instance_rows(db_doc: DatabaseOverviewDoc, *, compact: bool) -> List[Dict[str, Any]]:
    if not compact:
        return [i.model_dump(exclude_none=True) for i in db_doc.instances]
    return [
        {"db_type": i.db_type, "instance": i.instance, "host": i.host, "confidence": i.confidence,
         "provenance": i.provenance, "evidence": evidence_refs(i.evidence)}
        for i in db_doc.instances
    ]


def table_rows(db_doc: DatabaseOverviewDoc, *, compact: bool, limit: "int | None" = None) -> List[Dict[str, Any]]:
    tables = db_doc.tables if limit is None else db_doc.tables[:limit]
    if not compact:
        return [t.model_dump(exclude_none=True) for t in tables]
    return [
        {"table": t.table, "schema": t.schema_name, "db_type": t.db_type, "confidence": t.confidence,
         "provenance": t.provenance, "from_fixtures": t.from_fixtures, "dynamic": t.dynamic,
         "evidence": evidence_refs(t.evidence, 2)}
        for t in tables
    ]


def technology_rows(tech_doc: TechnologyOverviewDoc, *, compact: bool) -> List[Dict[str, Any]]:
    if not compact:
        return [t.model_dump(exclude_none=True) for t in tech_doc.technologies]
    return [
        {"canonical_id": t.canonical_id, "category": t.category, "provenance": t.provenance, "confidence": t.confidence}
        for t in tech_doc.technologies
    ]


def doubt_rows(db_doc: DatabaseOverviewDoc, *, compact: bool) -> List[Dict[str, Any]]:
    if not compact:
        return [{"kind": d.kind, "subject": d.subject, "reason": d.reason} for d in db_doc.doubts[:REFINER_MAX_DOUBTS]]
    return [
        {"n": n, "kind": d.kind, "subject": d.subject, "reason": d.reason, "evidence": evidence_refs(d.evidence)}
        for n, d in enumerate(db_doc.doubts[:AGENT_MAX_DOUBTS], start=1)
        if not d.resolved
    ]


def refiner_bundle(db_doc: DatabaseOverviewDoc, tech_doc: TechnologyOverviewDoc) -> Dict[str, Any]:
    """Complete static bundle sent with the single-call / merge prompts."""
    return {
        "project": db_doc.project,
        "static_database": {
            "instances": instance_rows(db_doc, compact=False),
            "tables": table_rows(db_doc, compact=False),
        },
        "static_technology": {"technologies": technology_rows(tech_doc, compact=False)},
        "doubts": doubt_rows(db_doc, compact=False),
    }


def agent_seed_payload(db_doc: DatabaseOverviewDoc, tech_doc: TechnologyOverviewDoc, hints: List[str]) -> Dict[str, Any]:
    """Compact static summary with provenance, the doubts to-do list and the suggested starting files."""
    return {
        "project": db_doc.project,
        "static_database": {
            "instances": instance_rows(db_doc, compact=True),
            "tables": table_rows(db_doc, compact=True, limit=AGENT_MAX_TABLES),
        },
        "static_technology": technology_rows(tech_doc, compact=True),
        "doubts_todo": doubt_rows(db_doc, compact=True),
        "suggested_starting_files": hints,
    }
