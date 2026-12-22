"""Core `irides.plugins` implementation for `irides-prism`."""

from __future__ import annotations

from typing import Any

from .models import PrismOptions, PrismReport
from .pipeline.runner import run_prism


class PrismPlugin:
    """DiscoveryPlugin implementation exposing `irides-prism` via `irides_core`."""

    name = "prism"
    version = "0.4.1"
    capability = "discovery"

    def run(self, options: PrismOptions | dict[str, Any]) -> PrismReport:
        opts = options if isinstance(options, PrismOptions) else PrismOptions(**options)
        return run_prism(opts)


def get_plugin() -> PrismPlugin:
    """Entry-point factory registered under `irides.plugins`."""
    return PrismPlugin()
