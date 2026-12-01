"""Core `irides.plugins` implementation for `irides-enrichment`."""

from __future__ import annotations

from typing import Any

from .models import EnrichmentOptions, EnrichmentReport
from .runner import run_enrichment


class EnrichmentPluginImpl:
    """EnrichmentPlugin implementation exposing `irides-enrichment` via `irides_core`."""

    name = "enrichment"
    version = "0.2.0"
    capability = "enrichment"

    def run(self, options: EnrichmentOptions | dict[str, Any]) -> EnrichmentReport:
        opts = (
            options
            if isinstance(options, EnrichmentOptions)
            else EnrichmentOptions(**options)
        )
        return run_enrichment(opts)


def get_plugin() -> EnrichmentPluginImpl:
    """Entry-point factory registered under `irides.plugins`."""
    return EnrichmentPluginImpl()
