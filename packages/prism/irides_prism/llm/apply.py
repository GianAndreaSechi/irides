"""Verification and application of AI output to the static documents.

Shared by the single-call/map-reduce refiner and the agent: unverified additions are dropped or kept as
``ai-unverified``, removal suggestions become ``ai_suggested_removal`` doubts and doubts resolved with a verified
citation are marked ``resolved`` (never deleted).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from irides_core import (
    DatabaseInstanceEntry,
    DatabaseOverviewDoc,
    DatabaseTableEntry,
    DocEvidence,
    DoubtEntry,
    TechnologyEntry,
    TechnologyOverviewDoc,
)
from irides_core.contracts.discovery_models import Provenance

from ..models import AiRemoval
from ..scan.context import ScanContext
from ..scan.detectors.paths import is_fixture_path
from ..security import redact_secrets, sanitize_connection_uri
from .outcomes import RefinementReport
from .verification import (
    canonical_category,
    check_citation,
    db_type_aliases,
    known_db_types,
    resolve_cited_path,
)

_MAX_REASON_CHARS = 200
_MAX_ITEMS = 100  # per additional_* / remove_* list
_MAX_STRING_CHARS = 200
_MAX_SUMMARY_CHARS = 500
_COMMENT_PREFIXES = ("#", "//", "--", "/*", "*", ";", "<!--")

def apply_ai_result(
    ctx: ScanContext,
    db_doc: DatabaseOverviewDoc,
    tech_doc: TechnologyOverviewDoc,
    result: Dict[str, Any],
    keep_unverified: bool,
    report: RefinementReport,
) -> Tuple[DatabaseOverviewDoc, TechnologyOverviewDoc]:
    """Verify and apply a refinement result (refiner output or agent ``submit_result``) to the static docs.

    Shared by the single-call/map-reduce refiner and the agent: unverified additions are dropped or kept as
    ``ai-unverified``, removal suggestions become ``ai_suggested_removal`` doubts and doubts resolved with a verified
    citation are marked ``resolved`` (never deleted). Raises on unexpected errors; callers fall back to their input.
    """
    new_db = _apply_db_refinements(db_doc, result, ctx, keep_unverified, report)
    new_tech = _apply_tech_refinements(tech_doc, result, ctx, keep_unverified, report)
    if report.extra_doubts:  # technology-side unverified doubts live on the database doc
        new_db = new_db.model_copy(update={"doubts": [*new_db.doubts, *report.extra_doubts]})
    new_db = _apply_resolved_doubts(new_db, result, ctx, report)
    return new_db, new_tech

# --------------------------------------------------------------------------------------------------------------
# Applying + verifying AI output
# --------------------------------------------------------------------------------------------------------------
def _filter_doubts(
    doubts: List[DoubtEntry],
    instances: List[DatabaseInstanceEntry],
    tables: List[DatabaseTableEntry],
) -> List[DoubtEntry]:
    """Drop doubts whose subject (table / instance / inferred type) no longer exists after refinement."""
    instance_subjects = {f"{i.db_type}:{i.instance}" if i.instance else i.db_type for i in instances}
    table_subjects = {f"{t.schema_name}.{t.table}" if t.schema_name else t.table for t in tables}
    table_types = {t.db_type for t in tables if t.db_type}
    kept: List[DoubtEntry] = []
    for d in doubts:
        if d.kind in {"dependency_only_instance", "low_confidence_instance"}:
            ok = d.subject in instance_subjects
        elif d.kind in {"fixture_only_table", "dynamic_table"}:
            ok = d.subject in table_subjects
        elif d.kind == "inferred_db_type":
            ok = d.subject in table_types
        elif d.kind == "php_no_connection":
            ok = len(instances) == 0
        elif d.kind == "orm_no_tables":
            ok = len(tables) == 0
        else:
            ok = True
        if ok:
            kept.append(d)
    return kept


def _text(value: object, cap: int = _MAX_STRING_CHARS) -> Optional[str]:
    """Single-line, redacted, length-capped string from untrusted AI output (``None`` when empty/not a string)."""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    out = redact_secrets(" ".join(str(value).split()))[:cap].strip()
    return out or None


def _items(result: Dict[str, object], key: str, report: RefinementReport) -> List[Dict[str, Any]]:
    """The first ``_MAX_ITEMS`` dict items of a list-valued key."""
    raw = result.get(key)
    if not isinstance(raw, list):
        return []
    if len(raw) > _MAX_ITEMS:
        report.note(f"'{key}': {len(raw)} items returned, only the first {_MAX_ITEMS} were considered")
    return [i for i in raw[:_MAX_ITEMS] if isinstance(i, dict)]


def _summary(result: Dict[str, object], key: str, fallback: Optional[str]) -> Optional[str]:
    return _text(result.get(key), _MAX_SUMMARY_CHARS) or fallback


def _cite(
    ctx: Optional[ScanContext],
    item: Dict[str, Any],
    label: str,
    identifiers: List[Any],
    keep_unverified: bool,
    report: RefinementReport,
    forced_reason: Optional[str] = None,
) -> Optional[Tuple[Provenance, DocEvidence, Optional[str]]]:
    """Verify an AI item's citation. Returns ``(provenance, evidence, reason)`` or ``None`` when dropped.

    ``forced_reason`` marks the item unverified regardless of its citation (e.g. unknown db type / category).
    """
    path, line, quote = item.get("path"), item.get("line"), item.get("quote")
    if forced_reason:
        reason: Optional[str] = forced_reason
    elif ctx is None:
        reason = "no source available for verification"
    else:
        reason = check_citation(ctx, path, line, quote, identifiers)
    if reason is None and ctx is not None:
        _, _, rel = resolve_cited_path(ctx, path)
        report.verified += 1
        return "ai-verified", DocEvidence(path=rel, line=line, detail="AI-cited"), None

    if keep_unverified:
        ev_path = "."
        if ctx is not None:
            file_path, _, rel = resolve_cited_path(ctx, path)
            if file_path is not None:
                ev_path = rel
        ev_line = line if ev_path != "." and isinstance(line, int) and not isinstance(line, bool) and line > 0 else None
        report.unverified += 1
        report.note(f"kept unverified AI {label}: {reason}")
        return "ai-unverified", DocEvidence(path=ev_path, line=ev_line, detail="AI-unverified"), reason

    report.dropped += 1
    report.note(f"dropped AI {label}: {reason}")
    return None


def _unverified_doubt(kind_label: str, subject: str, reason: Optional[str], evidence: DocEvidence) -> DoubtEntry:
    return DoubtEntry(
        kind="ai_unverified",
        subject=subject,
        reason=f"AI-suggested {kind_label} could not be verified against the source ({reason}).",
        evidence=[evidence],
    )


def _short_reason(raw: object) -> Optional[str]:
    return _text(raw, _MAX_REASON_CHARS)


def _removal_specs(raw: object, key: str, report: RefinementReport, label: str) -> Dict[str, Dict[str, Any]]:
    """Normalise ``remove_*`` into ``{lowercase name: spec}``; entries without a reason are ignored (and noted)."""
    specs: Dict[str, Dict[str, Any]] = {}
    if not isinstance(raw, list):
        return specs
    if len(raw) > _MAX_ITEMS:
        report.note(f"'remove_{label}s': {len(raw)} items returned, only the first {_MAX_ITEMS} were considered")
    for item in raw[:_MAX_ITEMS]:
        name = (item.get(key) or item.get("name")) if isinstance(item, dict) else item
        name = _text(name)
        if not name:
            continue
        reason = _short_reason(item.get("reason")) if isinstance(item, dict) else None
        if reason is None:
            report.note(f"ignored AI removal suggestion for {label} '{name}': a short reason is required")
            continue
        specs[name.lower()] = {"reason": reason, **({k: item.get(k) for k in ("path", "line", "quote")} if isinstance(item, dict) else {})}
    return specs


def _cited_line_is_comment(ctx: ScanContext, path: Any, line: Any) -> bool:
    file_path, _, _ = resolve_cited_path(ctx, path)
    text = ctx.read_text(file_path) if file_path is not None else None
    if text is None or not isinstance(line, int) or isinstance(line, bool):
        return False
    lines = text.splitlines()
    return 1 <= line <= len(lines) and lines[line - 1].lstrip().startswith(_COMMENT_PREFIXES)


def _assess_removal(
    ctx: Optional[ScanContext], spec: Dict[str, Any], identifiers: List[Any]
) -> Tuple[str, Optional[DocEvidence]]:
    """Decide what a removal suggestion leads to: ``("downgrade", ev)`` when it cites a verified fixture/test/comment
    location, otherwise ``("suggest", ev_or_None)``. Entries are never deleted."""
    if ctx is None or not spec.get("path"):
        return "suggest", None
    if check_citation(ctx, spec.get("path"), spec.get("line"), spec.get("quote"), identifiers) is not None:
        return "suggest", None
    _, _, rel = resolve_cited_path(ctx, spec.get("path"))
    evidence = DocEvidence(path=rel, line=spec.get("line"), detail="AI-cited")
    if is_fixture_path(rel) or _cited_line_is_comment(ctx, spec.get("path"), spec.get("line")):
        return "downgrade", evidence
    return "suggest", evidence


def _removal_doubt(subject: str, reason: str, evidence: Optional[DocEvidence]) -> DoubtEntry:
    return DoubtEntry(
        kind="ai_suggested_removal",
        subject=subject,
        reason=f"AI suggests this entry is a false positive: {reason}",
        evidence=[evidence] if evidence else [],
    )


def _apply_db_refinements(
    doc: DatabaseOverviewDoc,
    result: Dict[str, object],
    ctx: Optional[ScanContext] = None,
    keep_unverified: bool = False,
    report: Optional[RefinementReport] = None,
) -> DatabaseOverviewDoc:
    report = report if report is not None else RefinementReport()
    remove_tables = _removal_specs(result.get("remove_tables"), "table", report, "table")
    new_doubts: List[DoubtEntry] = []
    instances = list(doc.instances)
    existing_inst_keys = {(i.db_type, i.instance, i.host) for i in instances}
    db_types = known_db_types()

    for item in _items(result, "additional_instances", report):
        db_type_raw = _text(item.get("db_type"))
        if not db_type_raw:
            continue
        raw_host = item.get("host")
        sanitized_host = None
        if isinstance(raw_host, str) and raw_host.strip():
            if "://" in raw_host:
                parsed = sanitize_connection_uri(raw_host)
                sanitized_host = parsed.get("host") if parsed else None
            else:
                sanitized_host = _text(raw_host)
        db_type = db_type_raw.lower()
        inst = _text(item.get("instance"))
        port = item.get("port") if isinstance(item.get("port"), int) and not isinstance(item.get("port"), bool) else None
        key = (db_type, inst, sanitized_host)
        if key in existing_inst_keys:
            continue
        identifiers: List[Any] = [x for x in (inst, sanitized_host) if x]
        if not identifiers:
            identifiers = [db_type_aliases(db_type)]
        forced = None if db_type in db_types else f"unknown db_type {db_type!r}"
        cited = _cite(ctx, item, f"instance '{db_type}'", identifiers, keep_unverified, report, forced)
        if cited is None:
            continue
        provenance, evidence, reason = cited
        existing_inst_keys.add(key)
        instances.append(
            DatabaseInstanceEntry(
                db_type=db_type,
                instance=inst,
                host=sanitized_host,
                port=port,
                confidence="medium" if provenance == "ai-verified" else "low",
                provenance=provenance,
                evidence=[evidence],
            )
        )
        if provenance == "ai-unverified":
            new_doubts.append(
                _unverified_doubt("instance", f"{db_type}:{inst}" if inst else db_type, reason, evidence)
            )

    # AI removal suggestions never delete entries: they become doubts, or a confidence downgrade when they cite a
    # verified fixture/test/comment location.
    tables: List[DatabaseTableEntry] = []
    for t in doc.tables:
        qualified = f"{t.schema_name}.{t.table}" if t.schema_name else t.table
        spec = remove_tables.get(t.table.lower()) or remove_tables.get(qualified.lower())
        if spec is None:
            tables.append(t)
            continue
        action, evidence = _assess_removal(ctx, spec, [t.table])
        if action == "downgrade":
            t = t.model_copy(update={"confidence": "low"})
            report.removed.append(AiRemoval(kind="table", name=qualified, reason=spec["reason"], action="downgraded"))
        else:
            report.removed.append(AiRemoval(kind="table", name=qualified, reason=spec["reason"], action="suggested"))
            new_doubts.append(_removal_doubt(qualified, spec["reason"], evidence))
        tables.append(t)

    existing_tbl_keys = {
        (t.table.lower(), (t.schema_name or "").lower() or None) for t in tables
    }
    for item in _items(result, "additional_tables", report):
        tbl_name = _text(item.get("table"))
        if not tbl_name:
            continue
        sch = _text(item.get("schema_name"))
        if (tbl_name.lower(), (sch or "").lower() or None) in existing_tbl_keys:
            continue
        subject = f"{sch}.{tbl_name}" if sch else tbl_name
        tbl_db_type = _text(item.get("db_type"))
        tbl_db_type = tbl_db_type.lower() if tbl_db_type else None
        forced = f"unknown db_type {tbl_db_type!r}" if tbl_db_type and tbl_db_type not in db_types else None
        identifiers = [p for p in tbl_name.split(".") if p.strip()] if "{" not in tbl_name else [tbl_name]
        if sch:
            identifiers.append(sch)
        cited = _cite(ctx, item, f"table '{subject}'", identifiers, keep_unverified, report, forced)
        if cited is None:
            continue
        provenance, evidence, reason = cited
        existing_tbl_keys.add((tbl_name.lower(), (sch or "").lower() or None))
        raw_usage = [
            u
            for u in (item.get("usage") if isinstance(item.get("usage"), list) else ["unknown"])
            if u in {"read", "write", "ddl", "unknown"}
        ]
        tables.append(
            DatabaseTableEntry(
                table=tbl_name,
                schema_name=sch,
                instance=_text(item.get("instance")),
                db_type=tbl_db_type,
                usage=raw_usage or ["unknown"],  # type: ignore[arg-type]
                confidence="medium" if provenance == "ai-verified" else "low",
                provenance=provenance,
                evidence=[evidence],
            )
        )
        if provenance == "ai-unverified":
            new_doubts.append(_unverified_doubt("table", subject, reason, evidence))

    return doc.model_copy(
        update={
            "mode": "ai",
            "summary": _summary(result, "database_summary", doc.summary),
            "instances": instances,
            "tables": tables,
            "doubts": [*_filter_doubts(doc.doubts, instances, tables), *new_doubts],
        }
    )


_UNRESOLVABLE_KINDS = {"ai_unverified", "ai_suggested_removal"}


def _doubt_identifiers(subject: str) -> List[Any]:
    """Any-of identifier alternatives derived from a doubt subject (``schema.table``, ``db_type:instance``...)."""
    parts = [p.strip() for p in re.split(r"[:.]", subject) if len(p.strip()) >= 3]
    alternatives: List[str] = []
    for part in [subject, *parts]:
        for alt in (part, *db_type_aliases(part.lower())):
            if alt and alt not in alternatives:
                alternatives.append(alt)
    return [tuple(alternatives)] if alternatives else []


def _apply_resolved_doubts(
    doc: DatabaseOverviewDoc,
    result: Dict[str, object],
    ctx: Optional[ScanContext],
    report: RefinementReport,
) -> DatabaseOverviewDoc:
    """Mark doubts as resolved when the AI explains them with a *verified* citation. Unverified claims are ignored."""
    raw = result.get("resolved_doubts")
    if not isinstance(raw, list) or ctx is None or not doc.doubts:
        return doc
    doubts = list(doc.doubts)
    for item in raw[:_MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        subject, kind = _text(item.get("subject")), _text(item.get("kind"))
        explanation = _text(item.get("explanation"), 300)
        if not subject or not explanation:
            report.note("ignored resolved doubt without subject/explanation")
            continue
        idx = next(
            (
                i
                for i, d in enumerate(doubts)
                if not d.resolved
                and d.kind not in _UNRESOLVABLE_KINDS
                and d.subject.lower() == subject.lower()
                and (kind is None or d.kind == kind)
            ),
            None,
        )
        if idx is None:
            report.note(f"ignored resolved doubt for unknown subject '{subject}'")
            continue
        reason = check_citation(ctx, item.get("path"), item.get("line"), item.get("quote"), _doubt_identifiers(doubts[idx].subject))
        if reason is not None:
            report.note(f"ignored resolution of doubt '{subject}': {reason}")
            continue
        _, _, rel = resolve_cited_path(ctx, item.get("path"))
        doubts[idx] = doubts[idx].model_copy(
            update={
                "resolved": True,
                "resolution": explanation,
                "evidence": [*doubts[idx].evidence, DocEvidence(path=rel, line=item.get("line"), detail="AI-cited resolution")],
            }
        )
        report.note(f"doubt '{subject}' resolved by AI (verified citation {rel}:{item.get('line')})")
    return doc.model_copy(update={"doubts": doubts})


def _apply_tech_refinements(
    doc: TechnologyOverviewDoc,
    result: Dict[str, object],
    ctx: Optional[ScanContext] = None,
    keep_unverified: bool = False,
    report: Optional[RefinementReport] = None,
) -> TechnologyOverviewDoc:
    report = report if report is not None else RefinementReport()
    remove_ids = _removal_specs(result.get("remove_technologies"), "canonical_id", report, "technology")
    purposes = result.get("technology_purposes") if isinstance(result.get("technology_purposes"), dict) else {}

    technologies: List[TechnologyEntry] = []
    seen_ids = set()
    for tech in doc.technologies:
        spec = remove_ids.get(tech.canonical_id.lower())
        if spec is not None:
            action, evidence = _assess_removal(ctx, spec, [tech.canonical_id])
            if action == "downgrade":
                tech = tech.model_copy(update={"confidence": "low"})
            else:
                report.extra_doubts.append(_removal_doubt(tech.canonical_id, spec["reason"], evidence))
            report.removed.append(
                AiRemoval(
                    kind="technology",
                    name=tech.canonical_id,
                    reason=spec["reason"],
                    action="downgraded" if action == "downgrade" else "suggested",
                )
            )
        new_purpose = _text(purposes.get(tech.canonical_id), _MAX_STRING_CHARS)
        if new_purpose:
            # AI-written text: marked as such so readers can tell it from the catalog purpose
            tech = tech.model_copy(update={"purpose": f"(AI) {new_purpose}"})
        technologies.append(tech)
        seen_ids.add(tech.canonical_id.lower())

    for item in _items(result, "additional_technologies", report):
        name = _text(item.get("name"))
        if not name:
            continue
        cid = _text(item.get("canonical_id")) or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if not cid or cid.lower() in seen_ids:
            continue
        category_raw = _text(item.get("category")) or ""
        category = canonical_category(category_raw)
        forced = None if category else f"unknown technology category {category_raw!r}"
        identifiers = [cid] if cid.lower() == name.lower() else [cid, name]
        cited = _cite(ctx, item, f"technology '{cid}'", identifiers, keep_unverified, report, forced)
        if cited is None:
            continue
        provenance, evidence, reason = cited
        seen_ids.add(cid.lower())
        purpose = _text(item.get("purpose"))
        technologies.append(
            TechnologyEntry(
                canonical_id=cid,
                name=name,
                category=category or category_raw or "Other",
                purpose=f"(AI) {purpose}" if purpose else None,
                confidence="medium" if provenance == "ai-verified" else "low",
                provenance=provenance,
                evidence=[evidence],
            )
        )
        if provenance == "ai-unverified":
            report.extra_doubts.append(_unverified_doubt("technology", cid, reason, evidence))

    return doc.model_copy(
        update={
            "mode": "ai",
            "summary": _summary(result, "technology_summary", doc.summary),
            "technologies": technologies,
        }
    )
