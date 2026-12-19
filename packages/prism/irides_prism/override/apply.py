"""Deterministic application of a validated override file to the generated documents."""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from irides_core import (
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DocEvidence,
    TechnologyEntry,
    TechnologyOverviewDoc,
)

from ..models import OverrideApplied
from ..security import redact_secrets, sanitize_connection_uri
from .loader import LineMap, find_override_file
from .schema import DatabaseOverride, InstancesSection, OverrideFile, TablesSection, TechnologyOverride

MAX_REPORTED = 50

# --------------------------------------------------------------------------------------------------------------
@dataclass
class _Applier:
    file_name: str
    lines: LineMap
    summary: OverrideApplied
    notes: List[str] = field(default_factory=list)

    def evidence(self, path: Tuple[Any, ...], note: Optional[str] = None) -> DocEvidence:
        detail = "override" + (f": {redact_secrets(note)[:200]}" if note else "")
        return DocEvidence(path=self.file_name, line=self.lines.get(path) or None, detail=detail)

    def removed(self, label: str) -> None:
        self.summary.removed += 1
        if len(self.summary.removed_items) < MAX_REPORTED:
            self.summary.removed_items.append(label)

    def unmatched(self, label: str) -> None:
        if len(self.summary.unmatched) < MAX_REPORTED:
            self.summary.unmatched.append(label)


def _eq(a: Optional[str], b: Optional[str]) -> bool:
    return (a or "").lower() == (b or "").lower()


def _glob(name: Optional[str], pattern: str) -> bool:
    return fnmatch.fnmatchcase((name or "").lower(), pattern.lower())


def _clean_host(raw: str) -> Tuple[Optional[str], Optional[int]]:
    """Host (and port) of a user-given host value; URIs are reduced through ``sanitize_connection_uri`` (no credentials)."""
    value = raw.strip()
    if "://" in value:
        parsed = sanitize_connection_uri(value)
        if parsed:
            return parsed.get("host"), parsed.get("port")
        value = value.split("://", 1)[1]
    if "@" in value:
        value = value.rsplit("@", 1)[1]
    value = value.split("/", 1)[0]
    port: Optional[int] = None
    m = re.match(r"^([^\[\]:]+):(\d{1,5})$", value)  # host:port (IPv6 literals are left as they are)
    if m and 0 < int(m.group(2)) < 65536:
        value, port = m.group(1), int(m.group(2))
    return redact_secrets(value)[:300] or None, port


def _inst_matches(inst: DatabaseInstanceEntry, db_type: str, instance: Optional[str]) -> bool:
    return _eq(inst.db_type, db_type) and (instance is None or _eq(inst.instance, instance))


def _resolve_doubts_for(
    doc: DatabaseOverviewDoc,
    subject: str,
    resolution: str,
    ev: DocEvidence,
    *,
    kind: Optional[str] = None,
    only_open: bool = False,
) -> int:
    """Mark the doubts about ``subject`` (optionally of ``kind``) resolved; returns how many were touched."""
    count = 0
    for doubt in doc.doubts:
        if not _eq(doubt.subject, subject) or (kind is not None and doubt.kind != kind):
            continue
        if only_open and doubt.resolved:
            continue
        doubt.resolved = True
        doubt.resolution = redact_secrets(resolution)[:500]
        doubt.evidence = [ev, *doubt.evidence]
        count += 1
    return count


def _apply_instances(doc: DatabaseOverviewDoc, ov: InstancesSection, ap: _Applier) -> None:
    base = ("database", "instances")
    for i, rule in enumerate(ov.remove):
        label = f"instance {rule.db_type}" + (f"/{rule.instance}" if rule.instance else "")
        keep, dropped = [], []
        for inst in doc.instances:
            (dropped if _inst_matches(inst, rule.db_type, rule.instance) else keep).append(inst)
        if not dropped:
            ap.unmatched(f"{label} (remove)")
            continue
        doc.instances = keep
        for inst in dropped:
            name = f"instance {inst.db_type}" + (f"/{inst.instance}" if inst.instance else "")
            ap.removed(name)
            ap.summary.doubts_resolved += _resolve_doubts_for(
                doc, inst.instance or inst.db_type, "removed by override file", ap.evidence(base + ("remove", i)), only_open=True
            )
    for i, rule in enumerate(ov.set):
        hits = [x for x in doc.instances if _inst_matches(x, rule.match.db_type, rule.match.instance)]
        if not hits:
            ap.unmatched(f"instance {rule.match.db_type}" + (f"/{rule.match.instance}" if rule.match.instance else "") + " (set)")
            continue
        for inst in hits:
            old_name = inst.instance
            vals = rule.values
            if vals.instance is not None:
                inst.instance = vals.instance
                if old_name and not _eq(old_name, vals.instance):
                    for tbl in doc.tables:  # keep table references consistent with the renamed instance
                        if _eq(tbl.instance, old_name) and _eq(tbl.db_type, inst.db_type):
                            tbl.instance = vals.instance
            if vals.environment is not None:
                inst.environment = vals.environment
            if vals.host is not None:
                inst.host, port = _clean_host(vals.host)
                if port:
                    inst.port = port
            inst.confidence, inst.provenance = "high", "override"
            inst.evidence = [ap.evidence(base + ("set", i)), *inst.evidence]
            ap.summary.changed += 1
    for i, rule in enumerate(ov.add):
        host, port = _clean_host(rule.host) if rule.host else (None, None)
        port = rule.port or port
        existing = next((x for x in doc.instances if _eq(x.db_type, rule.db_type) and _eq(x.instance, rule.instance)), None)
        ev = ap.evidence(base + ("add", i), rule.note)
        if existing is not None:
            if host:
                existing.host = host
            if port:
                existing.port = port
            if rule.environment:
                existing.environment = rule.environment
            existing.confidence, existing.provenance, existing.dependency_only = "high", "override", False
            existing.evidence = [ev, *existing.evidence]
            ap.summary.changed += 1
        else:
            doc.instances.append(
                DatabaseInstanceEntry(
                    db_type=rule.db_type, instance=rule.instance, host=host, port=port, environment=rule.environment,
                    confidence="high", provenance="override", evidence=[ev],
                )
            )
            ap.summary.added += 1


def _table_label(table: str, schema: Optional[str]) -> str:
    return f"table {schema + '.' if schema else ''}{table}"


def _apply_tables(doc: DatabaseOverviewDoc, ov: TablesSection, ap: _Applier) -> None:
    base = ("database", "tables")

    def matches(tbl: DatabaseTableEntry, m: TableMatch) -> bool:
        return _glob(tbl.table, m.table) and (m.schema_name is None or _glob(tbl.schema_name, m.schema_name))

    for i, rule in enumerate(ov.remove):
        keep, dropped = [], []
        for tbl in doc.tables:
            (dropped if matches(tbl, rule) else keep).append(tbl)
        if not dropped:
            ap.unmatched(f"{_table_label(rule.table, rule.schema_name)} (remove)")
            continue
        doc.tables = keep
        for tbl in dropped:
            ap.removed(_table_label(tbl.table, tbl.schema_name))
            ap.summary.doubts_resolved += _resolve_doubts_for(
                doc, tbl.table, "removed by override file", ap.evidence(base + ("remove", i)), only_open=True
            )
    for i, rule in enumerate(ov.set):
        hits = [t for t in doc.tables if matches(t, rule.match)]
        if not hits:
            ap.unmatched(f"{_table_label(rule.match.table, rule.match.schema_name)} (set)")
            continue
        for tbl in hits:
            vals = rule.values
            if vals.db_type is not None:
                tbl.db_type = vals.db_type
            if vals.schema_name is not None:
                tbl.schema_name = vals.schema_name
            if vals.instance is not None:
                tbl.instance = vals.instance
            if vals.usage is not None:
                tbl.usage = list(vals.usage)
            tbl.confidence, tbl.provenance = "high", "override"
            tbl.evidence = [ap.evidence(base + ("set", i)), *tbl.evidence]
            ap.summary.changed += 1
    for i, rule in enumerate(ov.add):
        ev = ap.evidence(base + ("add", i), rule.note)
        existing = next((t for t in doc.tables if _eq(t.table, rule.table) and _eq(t.schema_name, rule.schema_name)), None)
        if existing is not None:
            existing.db_type = rule.db_type
            if rule.instance:
                existing.instance = rule.instance
            if rule.usage:
                existing.usage = list(rule.usage)
            existing.dynamic = rule.dynamic or existing.dynamic
            existing.from_fixtures = False
            existing.confidence, existing.provenance = "high", "override"
            existing.evidence = [ev, *existing.evidence]
            ap.summary.changed += 1
        else:
            doc.tables.append(
                DatabaseTableEntry(
                    table=rule.table, schema_name=rule.schema_name, instance=rule.instance, db_type=rule.db_type,
                    usage=list(rule.usage), confidence="high", dynamic=rule.dynamic, provenance="override", evidence=[ev],
                )
            )
            ap.summary.added += 1


def apply_database_override(doc: DatabaseOverviewDoc, ov: DatabaseOverride, ap: _Applier) -> DatabaseOverviewDoc:
    """Apply the ``database`` section to a copy of ``doc``."""
    out = doc.model_copy(deep=True)
    _apply_instances(out, ov.instances, ap)
    _apply_tables(out, ov.tables, ap)
    for i, rule in enumerate(ov.doubts.resolve):
        n = _resolve_doubts_for(out, rule.subject, rule.resolution, ap.evidence(("database", "doubts", "resolve", i)), kind=rule.kind)
        if n:
            ap.summary.doubts_resolved += n
        else:
            ap.unmatched(f"doubt {rule.subject} (resolve)")
    if ov.summary is not None:
        out.summary = redact_secrets(ov.summary)
    return out


def apply_technology_override(doc: TechnologyOverviewDoc, ov: TechnologyOverride, ap: _Applier) -> TechnologyOverviewDoc:
    """Apply the ``technology`` section to a copy of ``doc``."""
    out = doc.model_copy(deep=True)
    for i, cid in enumerate(ov.remove):
        keep = [t for t in out.technologies if not _eq(t.canonical_id, cid)]
        if len(keep) == len(out.technologies):
            ap.unmatched(f"technology {cid} (remove)")
            continue
        for t in out.technologies:
            if _eq(t.canonical_id, cid):
                ap.removed(f"technology {t.canonical_id}")
        out.technologies = keep
    for i, rule in enumerate(ov.add):
        ev = ap.evidence(("technology", "add", i))
        existing = next((t for t in out.technologies if _eq(t.canonical_id, rule.canonical_id)), None)
        if existing is not None:
            existing.name, existing.category = rule.name, rule.category
            if rule.purpose:
                existing.purpose = redact_secrets(rule.purpose)
            existing.confidence, existing.provenance = "high", "override"
            existing.evidence = [ev, *existing.evidence]
            ap.summary.changed += 1
        else:
            out.technologies.append(
                TechnologyEntry(
                    canonical_id=rule.canonical_id, name=rule.name, category=rule.category,
                    purpose=redact_secrets(rule.purpose) if rule.purpose else None,
                    confidence="high", provenance="override", evidence=[ev],
                )
            )
            ap.summary.added += 1
    if ov.summary is not None:
        out.summary = redact_secrets(ov.summary)
    return out


def apply_override(
    db_doc: DatabaseOverviewDoc,
    tech_doc: TechnologyOverviewDoc,
    ov: OverrideFile,
    lines: LineMap,
    *,
    file_name: str,
) -> Tuple[DatabaseOverviewDoc, TechnologyOverviewDoc, OverrideApplied]:
    """Apply a validated override to copies of both documents; returns them plus the report entry."""
    summary = OverrideApplied(file=file_name)
    ap = _Applier(file_name=file_name, lines=lines, summary=summary)
    new_db = apply_database_override(db_doc, ov.database, ap)
    new_tech = apply_technology_override(tech_doc, ov.technology, ap)
    return new_db, new_tech, summary


def resolve_override_path(explicit: Optional[str], root: Path) -> Tuple[Optional[Path], bool]:
    """``(path, trusted)``: the explicit ``--override-file`` (trusted operator input) or the project's own file."""
    if explicit:
        return Path(os.path.expanduser(explicit)), True
    return find_override_file(root), False
