"""Path-qualified wikilink builders (`[[path|alias]]`) aligned with FileArtifactStore."""

from __future__ import annotations

from typing import Iterable, List, Optional

from irides_core.contracts.enrichment_models import (
    RelationshipOrigin,
    WikiLink,
    WikiLinkRelation,
)
from irides_core.contracts.exporting.artifact_store import sanitize_segment
from irides_core.contracts.discovery_models import ConfidenceLevel


def db_instance_target(config_name: str, instance_name: str) -> str:
    """Return canonical catalog path prefix for a database instance."""
    return f"database/{sanitize_segment(config_name)}/{sanitize_segment(instance_name)}"


def db_schema_target(config_name: str, instance_name: str, schema_name: str) -> str:
    """Return canonical catalog path prefix for a database schema."""
    return (
        f"database/{sanitize_segment(config_name)}/"
        f"{sanitize_segment(instance_name)}/{sanitize_segment(schema_name)}"
    )


def db_table_target(
    config_name: str, instance_name: str, schema_name: str, table_name: str
) -> str:
    """Return canonical catalog wikilink target (without `.md`) for a DB table."""
    return (
        f"database/{sanitize_segment(config_name)}/"
        f"{sanitize_segment(instance_name)}/{sanitize_segment(schema_name)}/"
        f"{sanitize_segment(table_name)}"
    )


def prism_doc_target(project_key: str, doc_type: str = "database") -> str:
    """Return canonical catalog wikilink target (without `.md`) for a Prism overview."""
    raw_segments = [seg for seg in str(project_key).split("/") if seg and seg != "."]
    if not raw_segments:
        raw_segments = ["unknown"]
    safe_segments = [sanitize_segment(seg) for seg in raw_segments]
    return f"prism/{'/'.join(safe_segments)}/{sanitize_segment(doc_type)}"


def make_table_wikilink(
    config_name: str,
    instance_name: str,
    schema_name: str,
    table_name: str,
    *,
    relation: WikiLinkRelation = "fk",
    source_column: Optional[str] = None,
    target_column: Optional[str] = None,
    confidence: ConfidenceLevel = "high",
    origin: RelationshipOrigin = "explicit",
    reason: Optional[str] = None,
) -> WikiLink:
    """Build a path-qualified table wikilink `[[database/cfg/inst/sch/tbl|sch.tbl]]`."""
    alias = f"{schema_name}.{table_name}" if schema_name else table_name
    return WikiLink(
        target=db_table_target(config_name, instance_name, schema_name, table_name),
        alias=alias,
        relation=relation,
        source_column=source_column,
        target_column=target_column,
        confidence=confidence,
        origin=origin,
        reason=reason,
    )


def make_base_db_wikilinks(
    config_name: str, instance_name: str, schema_name: str
) -> List[WikiLink]:
    """Build base structural wikilinks (`instance` and `schema`) for a DB doc."""
    return [
        WikiLink(
            target=db_instance_target(config_name, instance_name),
            alias=instance_name,
            relation="instance",
            confidence="high",
            origin="explicit",
        ),
        WikiLink(
            target=db_schema_target(config_name, instance_name, schema_name),
            alias=f"{instance_name}.{schema_name}",
            relation="schema",
            confidence="high",
            origin="explicit",
        ),
    ]


def make_prism_wikilink(
    project_key: str,
    *,
    project_name: Optional[str] = None,
    doc_type: str = "database",
    relation: WikiLinkRelation = "used_by_project",
    confidence: ConfidenceLevel = "high",
    origin: RelationshipOrigin = "explicit",
    reason: Optional[str] = None,
) -> WikiLink:
    """Build a path-qualified project overview wikilink `[[prism/proj/database|proj]]`."""
    alias = project_name or project_key
    return WikiLink(
        target=prism_doc_target(project_key, doc_type=doc_type),
        alias=alias,
        relation=relation,
        confidence=confidence,
        origin=origin,
        reason=reason,
    )


def dedupe_wikilinks(links: Iterable[WikiLink]) -> List[WikiLink]:
    """Deduplicate WikiLinks deterministically while preserving order."""
    seen = set()
    result: List[WikiLink] = []
    for wl in links:
        key = (wl.target, wl.relation, wl.source_column, wl.target_column)
        if key in seen:
            continue
        seen.add(key)
        result.append(wl)
    return result
