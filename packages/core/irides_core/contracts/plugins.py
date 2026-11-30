"""Plugin Protocols and entry-point discovery for satellite Irides packages."""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

PLUGIN_ENTRY_POINT_GROUP = "irides.plugins"


@runtime_checkable
class IridesPlugin(Protocol):
    """Base runtime protocol implemented by Irides satellite packages."""

    name: str
    version: str
    capability: str

    def run(self, options: Any) -> Any:
        """Execute the plugin with a typed options object or mapping."""
        ...


@runtime_checkable
class DiscoveryPlugin(IridesPlugin, Protocol):
    """Plugin interface for repository/technology discovery (e.g. `irides-prism`)."""


@runtime_checkable
class EnrichmentPlugin(IridesPlugin, Protocol):
    """Plugin interface for catalog/markdown enrichment (e.g. `irides-enrichment`)."""


def _materialize_plugin(loaded: Any) -> Any:
    """Call a zero-arg factory when an entry point exports `get_plugin`."""
    if isinstance(loaded, IridesPlugin):
        return loaded
    if callable(loaded):
        return loaded()
    return loaded


def discover_plugins(capability: Optional[str] = None) -> Dict[str, Any]:
    """Discover installed plugins registered under `irides.plugins`.

    Optionally filters by ``capability`` (e.g. ``"discovery"`` or ``"enrichment"``).
    """
    discovered: Dict[str, Any] = {}
    try:
        eps = entry_points(group=PLUGIN_ENTRY_POINT_GROUP)
    except Exception:
        return discovered

    for ep in sorted(eps, key=lambda item: item.name):
        if ep.name in discovered:
            continue
        try:
            instance = _materialize_plugin(ep.load())
        except Exception:
            continue
        if capability is not None and getattr(instance, "capability", None) != capability:
            continue
        discovered[ep.name] = instance
    return discovered


def load_plugin(name: str) -> Any:
    """Load a specific installed plugin by entry-point name."""
    plugins = discover_plugins()
    if name not in plugins:
        raise KeyError(
            f"Irides plugin '{name}' is not installed. "
            f"Available plugins: {sorted(plugins.keys())}"
        )
    return plugins[name]


def list_plugin_names(capability: Optional[str] = None) -> List[str]:
    """Return sorted names of available installed Irides plugins."""
    return sorted(discover_plugins(capability=capability).keys())
