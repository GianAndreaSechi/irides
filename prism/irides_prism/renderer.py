"""Deterministic Markdown + YAML frontmatter renderers for database.md and technology.md."""

from __future__ import annotations

from irides_core import DatabaseOverviewDoc, TechnologyOverviewDoc
from irides_core.contracts.exporting.prism import (
    render_prism_database_markdown,
    render_prism_technology_markdown,
)


def render_database_markdown(doc: DatabaseOverviewDoc) -> str:
    """Render an at-a-glance, deterministic `database.md` with YAML frontmatter."""
    return render_prism_database_markdown(doc, include_frontmatter=True)


def render_technology_markdown(doc: TechnologyOverviewDoc) -> str:
    """Render an at-a-glance, deterministic `technology.md` with YAML frontmatter."""
    return render_prism_technology_markdown(doc, include_frontmatter=True)
