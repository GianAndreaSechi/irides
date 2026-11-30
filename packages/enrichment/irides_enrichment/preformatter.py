"""Idempotent YAML frontmatter preformatter & section upserter for standalone Markdown files."""

from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, List, Literal, Optional, Tuple

import yaml

ENRICHMENT_START = "<!-- irides:enrichment:start -->"
ENRICHMENT_END = "<!-- irides:enrichment:end -->"
_ENRICHMENT_BLOCK_RE = re.compile(
    r"\n*" + re.escape(ENRICHMENT_START) + r".*?" + re.escape(ENRICHMENT_END) + r"\n*",
    re.DOTALL,
)


def split_frontmatter(content: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Split optional YAML frontmatter from Markdown body without discarding prose."""
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, content
    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, content

    fm_text = "\n".join(lines[1:end_idx])
    try:
        parsed = yaml.safe_load(fm_text)
        fm = parsed if isinstance(parsed, dict) else {}
    except yaml.YAMLError:
        return None, content

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return fm, body


def ensure_base_frontmatter(
    existing_fm: Optional[Dict[str, Any]],
    *,
    kind: Literal["database_table", "database_md"],
    defaults: Dict[str, Any],
    wikilinks: List[str],
    tldr: Optional[str],
    enriched_at: str,
) -> Dict[str, Any]:
    """Ensure base Irides preformatter fields exist without clobbering human keys."""
    fm: Dict[str, Any] = dict(existing_fm) if existing_fm else {}

    if kind == "database_table":
        base_order = [
            ("type", defaults.get("type", "Database Table")),
            ("title", defaults.get("title")),
            ("managed_by", defaults.get("managed_by", "irides")),
            ("config", defaults.get("config")),
            ("instance", defaults.get("instance")),
            ("schema", defaults.get("schema")),
            ("table", defaults.get("table")),
        ]
    else:
        base_order = [
            ("managed_by", defaults.get("managed_by", "irides")),
            ("generated_by", defaults.get("generated_by", "irides-enrichment")),
            ("doc_type", "database"),
            ("schema_version", defaults.get("schema_version", "1")),
            ("project", defaults.get("project")),
            ("title", defaults.get("title")),
            ("instances", defaults.get("instances") or []),
            ("tables", defaults.get("tables") or []),
        ]

    for key, val in base_order:
        if val in (None, "") and key not in fm:
            continue
        if key not in fm or fm[key] in (None, ""):
            fm[key] = val

    # Fill empty list defaults (instances/tables) when parsed from Markdown body
    if kind == "database_md":
        if not fm.get("instances") and defaults.get("instances"):
            fm["instances"] = defaults["instances"]
        if not fm.get("tables") and defaults.get("tables"):
            fm["tables"] = defaults["tables"]

    if tldr:
        fm["tldr"] = tldr
    if wikilinks:
        fm["wikilinks"] = wikilinks
    fm["enriched_at"] = enriched_at
    return fm


def render_standalone_enrichment_section(
    *,
    tldr: Optional[str] = None,
    bullet_lines: Optional[List[str]] = None,
    heading: str = "## Irides Enrichment",
) -> str:
    """Render an idempotent enrichment block wrapped in HTML markers."""
    inner: List[str] = [heading]
    if tldr:
        inner.extend(["", f"**TL;DR:** {tldr}"])
    if bullet_lines:
        inner.extend(["", "### Wikilinks & Relationships", ""] + bullet_lines)
    if len(inner) == 1:
        return ""
    body = "\n".join(inner).rstrip()
    return f"{ENRICHMENT_START}\n{body}\n{ENRICHMENT_END}"


def upsert_enrichment_section(body: str, rendered_section: str) -> str:
    """Insert or replace the `<!-- irides:enrichment:* -->` block idempotently."""
    cleaned_body = _ENRICHMENT_BLOCK_RE.sub("\n\n", body).strip()
    if not rendered_section:
        return (cleaned_body + "\n") if cleaned_body else ""
    if not cleaned_body:
        return rendered_section.strip() + "\n"
    return f"{cleaned_body}\n\n{rendered_section.strip()}\n"


def compose_markdown_document(frontmatter: Dict[str, Any], body: str) -> str:
    """Serialize YAML frontmatter and body deterministically."""
    fm_text = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).rstrip()
    clean_body = body.lstrip("\n")
    if clean_body:
        return f"---\n{fm_text}\n---\n\n{clean_body.rstrip()}\n"
    return f"---\n{fm_text}\n---\n"


def write_atomic(path: Path, content: str) -> None:
    """Write text atomically with readable `0644` permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_path = Path(tmp.name)
        tmp_path.chmod(0o644)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
