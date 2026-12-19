"""CLI plugin registration for `irides prism`."""

from __future__ import annotations

import argparse
from typing import Any

from irides_cli.plugins import CLIPlugin

from .standalone import add_prism_arguments, options_from_args
from ..pipeline.runner import run_prism


def _handle_prism(args: argparse.Namespace) -> Any:
    return run_prism(options_from_args(args))


def register_cli(subparsers: argparse._SubParsersAction) -> CLIPlugin:
    """Register the `prism` subcommand on `irides` CLI."""
    cmd = subparsers.add_parser(
        "prism",
        help="Scan local folders or Git repos to generate database.md and technology.md",
    )
    add_prism_arguments(cmd)

    return CLIPlugin(
        name="prism",
        command="prism",
        handler=_handle_prism,
    )
