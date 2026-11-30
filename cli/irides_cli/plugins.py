"""Plugin discovery for satellite Irides packages via Python entry points."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from importlib.metadata import entry_points
import sys
from typing import Any, Callable, Dict, List


CLI_PLUGIN_GROUP = "irides.cli_plugins"


@dataclass(frozen=True)
class CLIPlugin:
    """Registered CLI extension providing a top-level `irides <command>` subparser."""

    name: str
    command: str
    handler: Callable[[argparse.Namespace], Any]


def discover_cli_plugins() -> List[Callable[[argparse._SubParsersAction], CLIPlugin]]:
    """Load `irides.cli_plugins` entry-point registration callables."""
    registrars: List[Callable[[argparse._SubParsersAction], CLIPlugin]] = []
    try:
        eps = entry_points(group=CLI_PLUGIN_GROUP)
    except Exception as exc:
        print(f"irides: warning: failed to inspect CLI plugins: {exc}", file=sys.stderr)
        return registrars

    seen_names: set[str] = set()
    for ep in sorted(eps, key=lambda item: item.name):
        if ep.name in seen_names:
            continue
        seen_names.add(ep.name)
        try:
            registrar = ep.load()
            if callable(registrar):
                registrars.append(registrar)
        except Exception as exc:
            print(
                f"irides: warning: failed to load CLI plugin '{ep.name}': {exc}",
                file=sys.stderr,
            )
    return registrars


def register_cli_plugins(
    subparsers: argparse._SubParsersAction,
    registrars: List[Callable[[argparse._SubParsersAction], CLIPlugin]] | None = None,
) -> Dict[str, Callable[[argparse.Namespace], Any]]:
    """Register discovered CLI plugins onto `subparsers` and return command->handler map."""
    handlers: Dict[str, Callable[[argparse.Namespace], Any]] = {}
    active_registrars = registrars if registrars is not None else discover_cli_plugins()
    for registrar in active_registrars:
        try:
            plugin = registrar(subparsers)
            if isinstance(plugin, CLIPlugin):
                handlers[plugin.command] = plugin.handler
        except Exception as exc:
            print(f"irides: warning: failed to register CLI plugin: {exc}", file=sys.stderr)
    return handlers
