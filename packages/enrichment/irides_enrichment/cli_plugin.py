"""CLI plugin registration for `irides enrich`."""

from __future__ import annotations

import argparse
from typing import Any

from irides_cli.plugins import CLIPlugin

from .cli_standalone import add_enrichment_arguments, options_from_args
from .runner import run_enrichment


def _handle_enrichment(args: argparse.Namespace) -> Any:
    return run_enrichment(options_from_args(args))


def register_cli(subparsers: argparse._SubParsersAction) -> CLIPlugin:
    """Register the `enrich` subcommand on `irides` CLI."""
    cmd = subparsers.add_parser(
        "enrich",
        help="Enrich catalog DB docs and database.md files with PK/FK wikilinks and optional AI TL;DR",
    )
    add_enrichment_arguments(cmd)

    return CLIPlugin(
        name="enrich",
        command="enrich",
        handler=_handle_enrichment,
    )
