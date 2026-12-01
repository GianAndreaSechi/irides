"""Catalog explorer, lightweight lexical search, and Obsidian-style wikilink graph service."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from irides_core.config.storage import BaseMetadataStore, FileMetadataStore
from irides_core.contracts.exporting.artifact_store import (
    FileArtifactStore,
    desanitize_segment,
    extract_frontmatter,
    sanitize_segment,
)
from irides_core.contracts.exporting.markdown import render_markdown
from irides_core.contracts.exporting.okf import render_okf
from irides_core.contracts.exporting.preformatters import essential_record
from irides_core.contracts.exporting.prism import render_prism_markdown, render_prism_okf

_WIKILINK_RE = re.compile(r"\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]")
_TOKEN_RE = re.compile(r"[a-z0-9_.\-]+")


def db_doc_id(config_name: str, instance_name: str, schema_name: str, table_name: str) -> str:
    """Build canonical catalog `doc_id` for a database table."""
    return "/".join(
        [
            "database",
            sanitize_segment(config_name),
            sanitize_segment(instance_name),
            sanitize_segment(schema_name),
            sanitize_segment(table_name),
        ]
    )


def prism_doc_id(project_key: str, doc_type: str = "database") -> str:
    """Build canonical catalog `doc_id` for a Prism overview document."""
    raw_segments = [seg for seg in str(project_key).split("/") if seg and seg != "."]
    if not raw_segments:
        raw_segments = ["unknown"]
    safe_segments = [sanitize_segment(seg) for seg in raw_segments]
    return f"prism/{'/'.join(safe_segments)}/{sanitize_segment(doc_type)}"


def _validate_doc_id(doc_id: str) -> List[str]:
    """Validate and split a canonical catalog `doc_id`, rejecting traversal attempts."""
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError("Document id must be a non-empty string.")
    if "\x00" in doc_id or "\\" in doc_id or doc_id.startswith("/") or doc_id.endswith("/"):
        raise ValueError(f"Invalid document id: '{doc_id}'.")
    parts = doc_id.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise ValueError(f"Invalid document id segment in '{doc_id}'.")
    if parts[0] == "database" and len(parts) != 5:
        raise ValueError(f"Database document id must have 5 segments: '{doc_id}'.")
    if parts[0] == "prism" and len(parts) < 3:
        raise ValueError(f"Prism document id must have at least 3 segments: '{doc_id}'.")
    if parts[0] not in {"database", "prism"}:
        raise ValueError(f"Document id must start with 'database/' or 'prism/': '{doc_id}'.")
    return parts


def _normalize_wikilink_target(target: str) -> str:
    """Normalize a wikilink target by stripping `.md` suffix and leading/trailing slashes."""
    cleaned = str(target or "").strip().strip("/")
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned


def _extract_markdown_wikilinks(text: Optional[str]) -> List[Dict[str, Any]]:
    """Extract `[[target|alias]]` wikilinks from rendered Markdown or OKF text."""
    if not text:
        return []
    found: List[Dict[str, Any]] = []
    for match in _WIKILINK_RE.finditer(text):
        target = _normalize_wikilink_target(match.group(1))
        if not target:
            continue
        alias = (match.group(2) or target.rsplit("/", 1)[-1]).strip()
        found.append(
            {
                "target": target,
                "alias": alias,
                "relation": "related",
                "origin": "explicit",
                "confidence": "high",
            }
        )
    return found


def _dedupe_wikilinks(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate wikilink dicts while preserving richest metadata first."""
    seen: Set[Tuple[str, str, Optional[str], Optional[str]]] = set()
    by_target_relation: Set[Tuple[str, str]] = set()
    result: List[Dict[str, Any]] = []
    for item in items:
        target = _normalize_wikilink_target(item.get("target", ""))
        if not target:
            continue
        relation = str(item.get("relation") or "related")
        src_col = item.get("source_column")
        tgt_col = item.get("target_column")
        if relation == "related" and any(t == target for t, _ in by_target_relation):
            continue
        key = (target, relation, src_col, tgt_col)
        if key in seen:
            continue
        seen.add(key)
        by_target_relation.add((target, relation))
        result.append({**item, "target": target, "relation": relation})
    return result


def _make_snippet(text: str, query_lower: str, tokens: List[str], max_len: int = 160) -> str:
    """Extract a compact snippet around the earliest matching term."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return ""
    lower = clean.lower()
    pos = -1
    if query_lower:
        pos = lower.find(query_lower)
    if pos < 0:
        for tok in tokens:
            idx = lower.find(tok)
            if idx >= 0 and (pos < 0 or idx < pos):
                pos = idx
    if pos < 0:
        return clean[:max_len] + ("..." if len(clean) > max_len else "")
    start = max(0, pos - 48)
    end = min(len(clean), start + max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return f"{prefix}{clean[start:end]}{suffix}"


class CatalogExplorerService:
    """Unified catalog browser, lexical search, and wikilink graph builder."""

    def __init__(
        self,
        metadata_store: BaseMetadataStore,
        prism_dir: Optional[Path | str] = None,
    ):
        self.store = metadata_store
        self._prism_dir = Path(prism_dir) if prism_dir is not None else None

    def _get_artifact_store(self) -> FileArtifactStore:
        artifact_store = getattr(self.store, "artifact_store", None)
        if artifact_store is not None:
            return artifact_store
        return FileArtifactStore(os.getenv("STORAGE_EXPORT_DIR", "storage/exports"))

    def _get_prism_vault_dir(self) -> Optional[Path]:
        if self._prism_dir is not None:
            return self._prism_dir
        env_prism = os.getenv("STORAGE_PRISM_DIR")
        if env_prism:
            return Path(env_prism)
        base_dir = getattr(self.store, "base_dir", None)
        if isinstance(base_dir, Path):
            return base_dir.parent / "prism"
        return None

    def _read_prism_vault_doc(self, doc_id: str) -> Optional[str]:
        parts = _validate_doc_id(doc_id)
        if parts[0] != "prism":
            return None
        vault_dir = self._get_prism_vault_dir()
        if vault_dir is None or not vault_dir.is_dir():
            return None
        vault_root = vault_dir.resolve()
        raw_rel = Path(*parts[1:]).with_suffix(".md")
        desan_rel = Path(*(desanitize_segment(p) for p in parts[1:])).with_suffix(".md")
        for rel in (raw_rel, desan_rel):
            candidate = vault_dir / rel
            try:
                resolved = candidate.resolve()
                if not resolved.is_relative_to(vault_root):
                    continue
                if resolved.is_file():
                    return resolved.read_text(encoding="utf-8")
            except OSError:
                continue
        return None

    def _read_confined_text(self, artifact_store: FileArtifactStore, path: Path) -> Optional[str]:
        artifact_store._ensure_confined(path)
        if not path.is_file():
            return None
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None

    def _export_paths(
        self, artifact_store: FileArtifactStore, doc_id: str
    ) -> Tuple[Path, Path]:
        _validate_doc_id(doc_id)
        md_path = artifact_store._ensure_confined(artifact_store.base_dir / "markdown" / f"{doc_id}.md")
        okf_path = artifact_store._ensure_confined(
            artifact_store.base_dir / "okf" / "catalog" / f"{doc_id}.md"
        )
        return md_path, okf_path

    def _entry_from_db_record(
        self, record: Dict[str, Any], artifact_store: FileArtifactStore
    ) -> Dict[str, Any]:
        cfg = str(record.get("config_name") or "")
        inst = str(record.get("instance_name") or "")
        sch = str(record.get("schema_name") or "")
        tbl = str(record.get("table_name") or "")
        doc_id = db_doc_id(cfg, inst, sch, tbl)
        md_path, okf_path = self._export_paths(artifact_store, doc_id)
        enrichment = record.get("enrichment") if isinstance(record.get("enrichment"), dict) else {}
        wikilinks = enrichment.get("wikilinks") if isinstance(enrichment.get("wikilinks"), list) else []
        tags = record.get("tags") if isinstance(record.get("tags"), list) else []
        return {
            "doc_id": doc_id,
            "kind": "database",
            "title": f"{sch}.{tbl}" if sch else tbl,
            "subtitle": f"{cfg} · {inst}",
            "config_name": cfg,
            "instance_name": inst,
            "schema_name": sch,
            "table_name": tbl,
            "project_key": None,
            "project": None,
            "doc_type": None,
            "updated_at": record.get("updated_at"),
            "owner": record.get("owner"),
            "classification": record.get("classification") or record.get("data_classification"),
            "tags": [str(t) for t in tags],
            "tldr": enrichment.get("tldr"),
            "has_json": True,
            "has_markdown": md_path.is_file(),
            "has_okf": okf_path.is_file(),
            "enriched": bool(enrichment),
            "wikilink_count": len(wikilinks),
            "_record": record,
        }

    def _entry_from_prism_record(
        self, record: Dict[str, Any], artifact_store: FileArtifactStore
    ) -> Dict[str, Any]:
        project_key = str(record.get("project_key") or record.get("project") or "unknown")
        doc_type = str(record.get("doc_type") or "database")
        doc_id = prism_doc_id(project_key, doc_type)
        md_path, okf_path = self._export_paths(artifact_store, doc_id)
        enrichment = record.get("enrichment") if isinstance(record.get("enrichment"), dict) else {}
        wikilinks = enrichment.get("wikilinks") if isinstance(enrichment.get("wikilinks"), list) else []
        tags = record.get("tags") if isinstance(record.get("tags"), list) else []
        project = str(record.get("project") or project_key)
        return {
            "doc_id": doc_id,
            "kind": "prism",
            "title": f"{project} ({doc_type})",
            "subtitle": f"prism · {project_key}",
            "config_name": None,
            "instance_name": None,
            "schema_name": None,
            "table_name": None,
            "project_key": project_key,
            "project": project,
            "doc_type": doc_type,
            "updated_at": record.get("updated_at"),
            "owner": record.get("owner"),
            "classification": record.get("classification") or record.get("data_classification"),
            "tags": [str(t) for t in tags],
            "tldr": enrichment.get("tldr"),
            "has_json": True,
            "has_markdown": md_path.is_file(),
            "has_okf": okf_path.is_file(),
            "enriched": bool(enrichment),
            "wikilink_count": len(wikilinks),
            "_record": record,
        }

    def _entry_from_disk_export(
        self, doc_id: str, md_exists: bool, okf_exists: bool, sample_text: Optional[str]
    ) -> Dict[str, Any]:
        parts = _validate_doc_id(doc_id)
        fm = extract_frontmatter(sample_text or "") or {}
        if parts[0] == "database":
            cfg = desanitize_segment(parts[1])
            inst = desanitize_segment(parts[2])
            sch = desanitize_segment(parts[3])
            tbl = desanitize_segment(parts[4])
            return {
                "doc_id": doc_id,
                "kind": "database",
                "title": f"{sch}.{tbl}",
                "subtitle": f"{cfg} · {inst}",
                "config_name": cfg,
                "instance_name": inst,
                "schema_name": sch,
                "table_name": tbl,
                "project_key": None,
                "project": None,
                "doc_type": None,
                "updated_at": fm.get("updated_at"),
                "owner": fm.get("owner"),
                "classification": fm.get("classification"),
                "tags": [str(t) for t in (fm.get("tags") or [])] if isinstance(fm.get("tags"), list) else [],
                "tldr": None,
                "has_json": False,
                "has_markdown": md_exists,
                "has_okf": okf_exists,
                "enriched": bool(_extract_markdown_wikilinks(sample_text)),
                "wikilink_count": len(_extract_markdown_wikilinks(sample_text)),
                "_record": None,
            }

        project_key = "/".join(desanitize_segment(p) for p in parts[1:-1])
        doc_type = desanitize_segment(parts[-1])
        project = str(fm.get("project") or project_key)
        return {
            "doc_id": doc_id,
            "kind": "prism",
            "title": f"{project} ({doc_type})",
            "subtitle": f"prism · {project_key}",
            "config_name": None,
            "instance_name": None,
            "schema_name": None,
            "table_name": None,
            "project_key": project_key,
            "project": project,
            "doc_type": doc_type,
            "updated_at": fm.get("updated_at"),
            "owner": fm.get("owner"),
            "classification": fm.get("classification"),
            "tags": [str(t) for t in (fm.get("tags") or [])] if isinstance(fm.get("tags"), list) else [],
            "tldr": None,
            "has_json": False,
            "has_markdown": md_exists,
            "has_okf": okf_exists,
            "enriched": bool(_extract_markdown_wikilinks(sample_text)),
            "wikilink_count": len(_extract_markdown_wikilinks(sample_text)),
            "_record": None,
        }

    def _collect_catalog_entries(self) -> List[Dict[str, Any]]:
        artifact_store = self._get_artifact_store()
        by_id: Dict[str, Dict[str, Any]] = {}

        if isinstance(self.store, FileMetadataStore) or hasattr(self.store, "iter_all_metadata"):
            for rec in self.store.iter_all_metadata():  # type: ignore[attr-defined]
                if not isinstance(rec, dict) or not rec.get("table_name"):
                    continue
                entry = self._entry_from_db_record(rec, artifact_store)
                by_id[entry["doc_id"]] = entry

        if hasattr(self.store, "iter_all_prism_metadata"):
            for rec in self.store.iter_all_prism_metadata():  # type: ignore[attr-defined]
                if not isinstance(rec, dict) or not rec.get("project_key"):
                    continue
                entry = self._entry_from_prism_record(rec, artifact_store)
                by_id[entry["doc_id"]] = entry

        # Discover disk-only Markdown / OKF exports (e.g. generated with --no-save-metadata)
        roots = [
            ("md", artifact_store.base_dir / "markdown"),
            ("okf", artifact_store.base_dir / "okf" / "catalog"),
        ]
        disk_flags: Dict[str, Dict[str, Any]] = {}
        for fmt, root in roots:
            for ns in ("database", "prism"):
                ns_dir = root / ns
                if not ns_dir.is_dir():
                    continue
                for file_path in sorted(ns_dir.rglob("*.md")):
                    rel = file_path.relative_to(root).with_suffix("").as_posix()
                    try:
                        _validate_doc_id(rel)
                    except ValueError:
                        continue
                    slot = disk_flags.setdefault(rel, {"md": False, "okf": False, "sample": None})
                    slot[fmt] = True
                    if slot["sample"] is None:
                        slot["sample"] = self._read_confined_text(artifact_store, file_path)

        for doc_id, flags in disk_flags.items():
            if doc_id not in by_id:
                by_id[doc_id] = self._entry_from_disk_export(
                    doc_id, flags["md"], flags["okf"], flags["sample"]
                )

        # Also discover central Prism vault Markdown files under STORAGE_PRISM_DIR (e.g. storage/prism/)
        prism_vault = self._get_prism_vault_dir()
        if prism_vault is not None and prism_vault.is_dir():
            vault_root = prism_vault.resolve()
            for file_path in sorted(prism_vault.rglob("*.md")):
                if file_path.stem not in {"database", "technology"}:
                    continue
                try:
                    resolved = file_path.resolve()
                    if not resolved.is_relative_to(vault_root):
                        continue
                    rel_parts = file_path.relative_to(prism_vault).with_suffix("").parts
                except (ValueError, OSError):
                    continue
                if len(rel_parts) < 2:
                    continue
                project_key = "/".join(rel_parts[:-1])
                doc_type = rel_parts[-1]
                doc_id = prism_doc_id(project_key, doc_type)
                if doc_id in by_id:
                    if not by_id[doc_id].get("has_markdown"):
                        by_id[doc_id]["has_markdown"] = True
                    continue
                try:
                    sample = resolved.read_text(encoding="utf-8")
                except OSError:
                    sample = None
                by_id[doc_id] = self._entry_from_disk_export(doc_id, True, False, sample)

        return sorted(by_id.values(), key=lambda e: (e["kind"], str(e["title"]).lower(), e["doc_id"]))

    @staticmethod
    def _public_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in entry.items() if k != "_record"}

    def _find_record_by_doc_id(self, doc_id: str) -> Optional[Dict[str, Any]]:
        parts = _validate_doc_id(doc_id)
        if parts[0] == "database":
            cfg = desanitize_segment(parts[1])
            inst = desanitize_segment(parts[2])
            sch = desanitize_segment(parts[3])
            tbl = desanitize_segment(parts[4])
            return self.store.get_table_metadata(cfg, inst, sch, tbl)

        project_key = "/".join(desanitize_segment(p) for p in parts[1:-1])
        doc_type = desanitize_segment(parts[-1])
        if hasattr(self.store, "get_prism_metadata"):
            return self.store.get_prism_metadata(project_key, doc_type)  # type: ignore[attr-defined]
        return None

    def list_items(
        self, kind: Optional[str] = None, config_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """List catalog items across database and prism namespaces."""
        entries = self._collect_catalog_entries()
        configs = sorted(
            {str(e["config_name"]) for e in entries if e["kind"] == "database" and e.get("config_name")}
        )
        filtered = entries
        if config_name:
            filtered = [
                e for e in filtered if e["kind"] != "database" or e.get("config_name") == config_name
            ]
        if kind in {"database", "prism"}:
            filtered = [e for e in filtered if e["kind"] == kind]

        artifact_store = self._get_artifact_store()
        index_path = artifact_store.base_dir / "okf" / "catalog" / "index.md"
        return {
            "items": [self._public_entry(e) for e in filtered],
            "counts": {
                "total": len(filtered),
                "database": sum(1 for e in filtered if e["kind"] == "database"),
                "prism": sum(1 for e in filtered if e["kind"] == "prism"),
                "enriched": sum(1 for e in filtered if e.get("enriched")),
            },
            "configs": configs,
            "has_okf_index": index_path.is_file(),
        }

    def get_document(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve Markdown, OKF v0.2, JSON metadata, wikilinks, and backlinks for a doc."""
        artifact_store = self._get_artifact_store()
        if doc_id == "index":
            index_path = artifact_store._ensure_confined(
                artifact_store.base_dir / "okf" / "catalog" / "index.md"
            )
            content = self._read_confined_text(artifact_store, index_path)
            if content is None:
                return None
            return {
                "doc_id": "index",
                "kind": "index",
                "title": "Irides Catalog (OKF v0.2 Index)",
                "subtitle": "Unified OKF catalog index",
                "metadata": None,
                "markdown": content,
                "markdown_source": "disk",
                "okf": content,
                "okf_source": "disk",
                "wikilinks": [],
                "backlinks": [],
                "enrichment": None,
                "updated_at": None,
            }

        parts = _validate_doc_id(doc_id)
        record = self._find_record_by_doc_id(doc_id)
        md_path, okf_path = self._export_paths(artifact_store, doc_id)
        md_text = self._read_confined_text(artifact_store, md_path)
        okf_text = self._read_confined_text(artifact_store, okf_path)
        if md_text is None and parts[0] == "prism":
            md_text = self._read_prism_vault_doc(doc_id)

        if record is None and md_text is None and okf_text is None:
            return None

        md_source = "disk" if md_text is not None else "missing"
        okf_source = "disk" if okf_text is not None else "missing"

        if record is not None:
            if parts[0] == "database":
                if md_text is None:
                    md_text = render_markdown(essential_record(record))
                    md_source = "rendered"
                if okf_text is None:
                    okf_text = render_okf(essential_record(record))
                    okf_source = "rendered"
            else:
                if md_text is None:
                    md_text = render_prism_markdown(record)
                    md_source = "rendered"
                if okf_text is None:
                    okf_text = render_prism_okf(record)
                    okf_source = "rendered"

        entry = (
            self._entry_from_db_record(record, artifact_store)
            if (record is not None and parts[0] == "database")
            else self._entry_from_prism_record(record, artifact_store)
            if record is not None
            else self._entry_from_disk_export(doc_id, md_text is not None, okf_text is not None, md_text or okf_text)
        )

        enrichment = record.get("enrichment") if isinstance(record, dict) and isinstance(record.get("enrichment"), dict) else None
        structured_links = (
            [dict(wl) for wl in enrichment.get("wikilinks", []) if isinstance(wl, dict)]
            if enrichment
            else []
        )
        extracted_links = _extract_markdown_wikilinks(md_text or okf_text)
        wikilinks = _dedupe_wikilinks([*structured_links, *extracted_links])

        # Compute incoming backlinks from the graph
        graph = self.build_graph(include_structure=False)
        title_by_id = {n["id"]: n["label"] for n in graph["nodes"]}
        backlinks = [
            {
                "source": edge["source"],
                "source_label": title_by_id.get(edge["source"], edge["source"]),
                "relation": edge["relation"],
                "label": edge.get("label") or edge["relation"],
            }
            for edge in graph["edges"]
            if edge["target"] == doc_id and edge["source"] != doc_id
        ]

        return {
            "doc_id": doc_id,
            "kind": entry["kind"],
            "title": entry["title"],
            "subtitle": entry["subtitle"],
            "metadata": record,
            "markdown": md_text,
            "markdown_source": md_source,
            "okf": okf_text,
            "okf_source": okf_source,
            "wikilinks": wikilinks,
            "backlinks": backlinks,
            "enrichment": enrichment,
            "updated_at": entry.get("updated_at"),
        }

    def _build_search_fields(
        self, entry: Dict[str, Any], artifact_store: FileArtifactStore
    ) -> Dict[str, str]:
        rec = entry.get("_record") or {}
        md_path, okf_path = self._export_paths(artifact_store, entry["doc_id"])
        body_text = (
            self._read_confined_text(artifact_store, md_path)
            or self._read_confined_text(artifact_store, okf_path)
            or (self._read_prism_vault_doc(entry["doc_id"]) if entry["kind"] == "prism" else None)
            or ""
        )

        if entry["kind"] == "database":
            schema_desc = rec.get("schema_description") if isinstance(rec.get("schema_description"), dict) else {}
            cols = schema_desc.get("columns") if isinstance(schema_desc.get("columns"), list) else []
            col_text = " ".join(
                f"{c.get('name', '')} {c.get('data_type', '')} {c.get('description', '')}"
                for c in cols
                if isinstance(c, dict)
            )
            ai_doc = rec.get("ai_documentation") if isinstance(rec.get("ai_documentation"), dict) else {}
            ai_cols = ai_doc.get("column_descriptions") if isinstance(ai_doc.get("column_descriptions"), dict) else {}
            ai_text = f"{ai_doc.get('summary', '')} " + " ".join(
                f"{k} {v}" for k, v in ai_cols.items()
            )
            scope_text = " ".join(
                filter(None, [entry.get("config_name"), entry.get("instance_name"), entry.get("schema_name")])
            )
            detail_text = f"{col_text} {schema_desc.get('summary', '')}"
            notes_text = " ".join(
                filter(None, [entry.get("tldr"), rec.get("notes"), ai_text])
            )
        else:
            tables = rec.get("tables") if isinstance(rec.get("tables"), list) else []
            techs = rec.get("technologies") if isinstance(rec.get("technologies"), list) else []
            instances = rec.get("instances") if isinstance(rec.get("instances"), list) else []
            detail_text = " ".join(
                [
                    " ".join(
                        f"{t.get('name', '')} {t.get('schema_name', '')} {t.get('role', '')}"
                        for t in tables
                        if isinstance(t, dict)
                    ),
                    " ".join(
                        f"{tech.get('name', '')} {tech.get('category', '')} {tech.get('role', '')}"
                        for tech in techs
                        if isinstance(tech, dict)
                    ),
                    " ".join(
                        f"{inst.get('engine', '')} {inst.get('name', '')}"
                        for inst in instances
                        if isinstance(inst, dict)
                    ),
                ]
            )
            scope_text = " ".join(
                filter(None, [entry.get("project_key"), entry.get("doc_type"), rec.get("mode")])
            )
            notes_text = " ".join(
                filter(None, [entry.get("tldr"), rec.get("summary"), rec.get("notes")])
            )

        gov_text = " ".join(
            [
                str(entry.get("owner") or ""),
                str(entry.get("classification") or ""),
                " ".join(entry.get("tags") or []),
            ]
        )
        return {
            "title": str(entry.get("title") or ""),
            "scope": scope_text,
            "schema": detail_text,
            "governance": gov_text,
            "summary": notes_text,
            "markdown": body_text,
        }

    def search(
        self,
        query: str = "",
        *,
        kind: Optional[str] = None,
        config_name: Optional[str] = None,
        tag: Optional[str] = None,
        limit: int = 30,
    ) -> Dict[str, Any]:
        """Lightweight lexical search over catalog metadata, columns, tags, and Markdown."""
        artifact_store = self._get_artifact_store()
        entries = self._collect_catalog_entries()
        q_clean = (query or "").strip()
        q_lower = q_clean.lower()
        tokens = list(dict.fromkeys(_TOKEN_RE.findall(q_lower)))
        tag_lower = (tag or "").strip().lower()

        weights = {
            "title": 6.0,
            "scope": 5.0,
            "schema": 4.0,
            "governance": 4.0,
            "summary": 3.0,
            "markdown": 1.5,
        }

        scored: List[Dict[str, Any]] = []
        for entry in entries:
            if kind in {"database", "prism"} and entry["kind"] != kind:
                continue
            if config_name and entry.get("config_name") != config_name:
                continue
            if tag_lower and not any(tag_lower == str(t).lower() for t in (entry.get("tags") or [])):
                continue

            if not q_clean:
                scored.append(
                    {
                        **self._public_entry(entry),
                        "score": 1.0,
                        "snippet": entry.get("tldr") or entry.get("subtitle") or "",
                        "matched_fields": [],
                    }
                )
                continue

            fields = self._build_search_fields(entry, artifact_store)
            score = 0.0
            matched_fields: List[str] = []
            matched_tokens: Set[str] = set()
            best_text = ""
            best_field_score = 0.0

            title_lower = fields["title"].lower()
            if q_lower == title_lower or q_lower == str(entry.get("table_name") or "").lower():
                score += 10.0

            for fname, ftext in fields.items():
                if not ftext:
                    continue
                fl = ftext.lower()
                fscore = 0.0
                if q_lower in fl:
                    fscore += weights[fname] * 1.5
                for tok in tokens:
                    if tok in fl:
                        matched_tokens.add(tok)
                        fscore += weights[fname]
                if fscore > 0:
                    score += fscore
                    matched_fields.append(fname)
                    if fscore > best_field_score:
                        best_field_score = fscore
                        best_text = ftext

            if score <= 0:
                continue
            if tokens and len(matched_tokens) == len(tokens):
                score *= 1.5

            scored.append(
                {
                    **self._public_entry(entry),
                    "score": round(score, 2),
                    "snippet": _make_snippet(best_text or entry.get("tldr") or "", q_lower, tokens),
                    "matched_fields": matched_fields,
                }
            )

        scored.sort(key=lambda item: (-item["score"], str(item["title"]).lower(), item["doc_id"]))
        limited = scored[: max(1, min(limit, 200))]
        return {
            "query": q_clean,
            "total": len(scored),
            "engine": "lexical",
            "results": limited,
        }

    def build_graph(
        self,
        *,
        include_structure: bool = False,
        config_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build an Obsidian-style node/edge graph from enrichment wikilinks, FKs, and Markdown."""
        artifact_store = self._get_artifact_store()
        entries = self._collect_catalog_entries()
        if config_name:
            entries = [
                e for e in entries if e["kind"] != "database" or e.get("config_name") == config_name
            ]

        nodes_by_id: Dict[str, Dict[str, Any]] = {}
        table_lookup: Dict[Tuple[str, str, str], str] = {}

        for entry in entries:
            doc_id = entry["doc_id"]
            if entry["kind"] == "database":
                node_kind = "database_table"
                cfg = entry.get("config_name") or ""
                inst = entry.get("instance_name") or ""
                sch = entry.get("schema_name") or ""
                tbl = entry.get("table_name") or ""
                table_lookup[(cfg, inst, f"{sch}.{tbl}".lower())] = doc_id
                table_lookup[(cfg, inst, tbl.lower())] = doc_id
            elif entry.get("doc_type") == "technology":
                node_kind = "prism_technology"
            else:
                node_kind = "prism_database"

            nodes_by_id[doc_id] = {
                "id": doc_id,
                "label": entry["title"],
                "subtitle": entry["subtitle"],
                "kind": node_kind,
                "config_name": entry.get("config_name"),
                "instance_name": entry.get("instance_name"),
                "schema_name": entry.get("schema_name"),
                "project_key": entry.get("project_key"),
                "owner": entry.get("owner"),
                "tags": entry.get("tags") or [],
                "tldr": entry.get("tldr"),
                "enriched": entry.get("enriched", False),
                "degree": 0,
            }

        raw_edges: List[Dict[str, Any]] = []

        def ensure_node(target_id: str, relation: str, alias: Optional[str] = None) -> bool:
            if target_id in nodes_by_id:
                return True
            if relation in {"instance", "schema"}:
                if not include_structure:
                    return False
                parts = target_id.split("/")
                label = alias or desanitize_segment(parts[-1])
                nodes_by_id[target_id] = {
                    "id": target_id,
                    "label": label,
                    "subtitle": target_id,
                    "kind": relation,
                    "config_name": desanitize_segment(parts[1]) if len(parts) > 1 else None,
                    "instance_name": desanitize_segment(parts[2]) if len(parts) > 2 else None,
                    "schema_name": desanitize_segment(parts[3]) if len(parts) > 3 else None,
                    "project_key": None,
                    "owner": None,
                    "tags": [],
                    "tldr": None,
                    "enriched": False,
                    "degree": 0,
                }
                return True

            if target_id.startswith(("database/", "prism/")):
                nodes_by_id[target_id] = {
                    "id": target_id,
                    "label": alias or desanitize_segment(target_id.rsplit("/", 1)[-1]),
                    "subtitle": target_id,
                    "kind": "unresolved",
                    "config_name": None,
                    "instance_name": None,
                    "schema_name": None,
                    "project_key": None,
                    "owner": None,
                    "tags": [],
                    "tldr": None,
                    "enriched": False,
                    "degree": 0,
                }
                return True
            return False

        for entry in entries:
            doc_id = entry["doc_id"]
            rec = entry.get("_record") or {}
            enrichment = rec.get("enrichment") if isinstance(rec.get("enrichment"), dict) else {}
            wikilinks = enrichment.get("wikilinks") if isinstance(enrichment.get("wikilinks"), list) else []

            if include_structure and entry["kind"] == "database":
                cfg = entry.get("config_name") or ""
                inst = entry.get("instance_name") or ""
                sch = entry.get("schema_name") or ""
                inst_id = f"database/{sanitize_segment(cfg)}/{sanitize_segment(inst)}"
                sch_id = f"{inst_id}/{sanitize_segment(sch)}"
                if ensure_node(inst_id, "instance", inst) and ensure_node(sch_id, "schema", f"{inst}.{sch}"):
                    raw_edges.append(
                        {"source": inst_id, "target": sch_id, "relation": "schema", "label": "contains", "origin": "explicit", "confidence": "high"}
                    )
                    raw_edges.append(
                        {"source": sch_id, "target": doc_id, "relation": "schema", "label": "contains", "origin": "explicit", "confidence": "high"}
                    )

            for wl in wikilinks:
                if not isinstance(wl, dict):
                    continue
                target = _normalize_wikilink_target(wl.get("target", ""))
                relation = str(wl.get("relation") or "related")
                if not target:
                    continue
                if relation in {"instance", "schema"} and not include_structure:
                    continue

                # Normalize reverse edges to single canonical directed edge
                if relation == "pk_referenced_by":
                    src, dst, rel = target, doc_id, "fk"
                elif relation == "used_by_project":
                    src, dst, rel = target, doc_id, "uses_table"
                else:
                    src, dst, rel = doc_id, target, relation

                if not ensure_node(src, rel, wl.get("alias")) or not ensure_node(dst, rel, wl.get("alias")):
                    continue

                col_lbl = ""
                if wl.get("source_column") and wl.get("target_column"):
                    col_lbl = f"{wl['source_column']} -> {wl['target_column']}"
                elif wl.get("source_column"):
                    col_lbl = str(wl["source_column"])

                raw_edges.append(
                    {
                        "source": src,
                        "target": dst,
                        "relation": rel,
                        "label": col_lbl or rel,
                        "origin": wl.get("origin") or "explicit",
                        "confidence": wl.get("confidence") or "high",
                    }
                )

            # Fallback explicit FKs for non-enriched DB tables
            if entry["kind"] == "database":
                schema_desc = rec.get("schema_description") if isinstance(rec.get("schema_description"), dict) else {}
                fks = schema_desc.get("foreign_keys") if isinstance(schema_desc.get("foreign_keys"), list) else []
                cfg = entry.get("config_name") or ""
                inst = entry.get("instance_name") or ""
                sch = entry.get("schema_name") or ""
                for fk in fks:
                    if not isinstance(fk, dict):
                        continue
                    ref_table = str(fk.get("referred_table") or "")
                    ref_schema = str(fk.get("referred_schema") or sch)
                    target_id = (
                        table_lookup.get((cfg, inst, f"{ref_schema}.{ref_table}".lower()))
                        or table_lookup.get((cfg, inst, ref_table.lower()))
                    )
                    if not target_id:
                        continue
                    src_cols = ", ".join(fk.get("constrained_columns") or [])
                    dst_cols = ", ".join(fk.get("referred_columns") or [])
                    lbl = f"{src_cols} -> {dst_cols}".strip(" ->") or "fk"
                    raw_edges.append(
                        {
                            "source": doc_id,
                            "target": target_id,
                            "relation": "fk",
                            "label": lbl,
                            "origin": "explicit",
                            "confidence": "high",
                        }
                    )

            # Fallback Markdown/OKF wikilinks if enrichment JSON wasn't populated
            if not wikilinks:
                md_path, okf_path = self._export_paths(artifact_store, doc_id)
                text = (
                    self._read_confined_text(artifact_store, md_path)
                    or self._read_confined_text(artifact_store, okf_path)
                    or (self._read_prism_vault_doc(doc_id) if entry["kind"] == "prism" else None)
                )
                for wl in _extract_markdown_wikilinks(text):
                    target = wl["target"]
                    if ensure_node(target, "related", wl["alias"]):
                        raw_edges.append(
                            {
                                "source": doc_id,
                                "target": target,
                                "relation": "related",
                                "label": wl["alias"],
                                "origin": "explicit",
                                "confidence": "high",
                            }
                        )

            # Link Prism technology doc to matching Prism database doc in same project
            if entry["kind"] == "prism" and entry.get("doc_type") == "technology" and entry.get("project_key"):
                sibling_id = prism_doc_id(str(entry["project_key"]), "database")
                if sibling_id in nodes_by_id:
                    raw_edges.append(
                        {
                            "source": doc_id,
                            "target": sibling_id,
                            "relation": "same_project",
                            "label": "project",
                            "origin": "explicit",
                            "confidence": "high",
                        }
                    )

        # Deduplicate edges and compute node degrees
        seen_edges: Set[Tuple[str, str, str, str]] = set()
        edges: List[Dict[str, Any]] = []
        for edge in raw_edges:
            if edge["source"] == edge["target"]:
                continue
            key = (edge["source"], edge["target"], edge["relation"], edge["label"])
            if key in seen_edges:
                continue
            seen_edges.add(key)
            edges.append(edge)
            if edge["source"] in nodes_by_id:
                nodes_by_id[edge["source"]]["degree"] += 1
            if edge["target"] in nodes_by_id:
                nodes_by_id[edge["target"]]["degree"] += 1

        nodes = sorted(nodes_by_id.values(), key=lambda n: (n["kind"], n["label"].lower(), n["id"]))
        return {
            "nodes": nodes,
            "edges": edges,
            "stats": {
                "node_count": len(nodes),
                "edge_count": len(edges),
                "db_tables": sum(1 for n in nodes if n["kind"] == "database_table"),
                "prism_docs": sum(1 for n in nodes if n["kind"] in {"prism_database", "prism_technology"}),
                "orphan_count": sum(1 for n in nodes if n["degree"] == 0),
            },
        }
