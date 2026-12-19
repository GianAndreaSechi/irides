"""Standalone CLI (`irides-enrichment`) and shared argparse builder."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from irides_core import EnrichmentAgentOptionsMixin

from .models import EnrichmentOptions
from .runner import run_enrichment


def _positive_int_arg(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a positive integer (got {value!r})") from None
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive integer (got {value!r})")
    return parsed


def _positive_float_arg(value: str) -> float:
    try:
        parsed = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a positive number (got {value!r})") from None
    if not parsed > 0 or parsed == float("inf"):
        raise argparse.ArgumentTypeError(f"must be a positive number (got {value!r})")
    return parsed


def add_enrichment_arguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach `irides-enrichment` flags to a standalone parser or CLI subparser."""
    parser.add_argument(
        "paths",
        nargs="*",
        help="Optional standalone Markdown files or directories (including database.md files).",
    )
    parser.add_argument(
        "--metadata-dir",
        dest="metadata_dir",
        default=None,
        help="Override STORAGE_METADATA_DIR for canonical Irides JSON catalog.",
    )
    parser.add_argument(
        "--export-dir",
        dest="export_dir",
        default=None,
        help="Override STORAGE_EXPORT_DIR for Markdown/OKF catalog exports.",
    )
    parser.add_argument(
        "--config",
        "--target",
        dest="config_name",
        default=None,
        help="Filter catalog DB tables by target config name.",
    )
    parser.add_argument(
        "--instance",
        dest="instance_name",
        default=None,
        help="Filter catalog DB tables by instance name.",
    )
    parser.add_argument(
        "--no-database",
        action="store_true",
        help="Skip enriching catalog/standalone DB table docs.",
    )
    parser.add_argument(
        "--no-database-md",
        action="store_true",
        help="Skip enriching Prism/standalone database.md docs.",
    )
    parser.add_argument(
        "--use-ai",
        action="store_true",
        help="Enable opt-in LLM inference for implicit PK/FKs, missed links, and TL;DR.",
    )
    parser.add_argument(
        "--ai-model",
        dest="ai_model",
        default=None,
        help="Override LITELLM_MODEL for enrichment AI pass.",
    )
    parser.add_argument(
        "--agentic",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Opt-in agentic mode: a bounded, read-only tool-calling agent (list_tables/get_table/search_columns/"
        "read_database_md, confined to the loaded catalog metadata and database.md files) proposes implicit FKs and "
        "missed database.md links; every proposal is verified deterministically. Independent from --use-ai (with both, "
        "the single-call AI runs first). Needs a model with solid tool calling (env ENRICH_AGENTIC, default off; any "
        "failure keeps the deterministic result)",
    )
    parser.add_argument(
        "--max-steps",
        dest="agent_max_steps",
        type=_positive_int_arg,
        help="Maximum agent steps / tool-calling rounds (env ENRICH_AGENT_MAX_STEPS, default 15)",
    )
    parser.add_argument(
        "--agent-timeout",
        type=_positive_float_arg,
        help="Agent wall-clock timeout in seconds (env ENRICH_AGENT_TIMEOUT, default 300)",
    )
    parser.add_argument(
        "--agent-max-tokens",
        type=_positive_int_arg,
        help="Agent total token budget, prompt+completion (env ENRICH_AGENT_MAX_TOKENS, default 200000)",
    )
    parser.add_argument(
        "--agent-model",
        help="Model for the agent (env LITELLM_AGENT_MODEL, falling back to LITELLM_MODEL)",
    )
    parser.add_argument(
        "--ai-keep-unverified",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Keep agent proposals whose evidence cannot be verified (low confidence, flagged ai-unverified) instead of "
        "dropping them (env ENRICH_AI_KEEP_UNVERIFIED; --no-ai-keep-unverified forces dropping)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute enrichment and wikilinks without modifying files.",
    )
    parser.add_argument(
        "--no-export-markdown",
        action="store_true",
        help="Disable derived Markdown export updates.",
    )
    parser.add_argument(
        "--no-export-okf",
        action="store_true",
        help="Disable derived OKF v0.2 export updates.",
    )
    parser.add_argument(
        "--no-preformat",
        action="store_true",
        help="Export full DB table metadata instead of essential deterministic records.",
    )
    return parser


def options_from_args(args: argparse.Namespace) -> EnrichmentOptions:
    """Convert parsed argparse namespace into `EnrichmentOptions`.

    The agentic-mode controls are the fields of :class:`EnrichmentAgentOptionsMixin`, each read from the namespace under
    its own name (``None`` when the flag is absent)."""
    agent_opts = {name: getattr(args, name, None) for name in EnrichmentAgentOptionsMixin.model_fields}
    return EnrichmentOptions(
        **agent_opts,
        paths=list(getattr(args, "paths", None) or []),
        metadata_dir=getattr(args, "metadata_dir", None),
        export_dir=getattr(args, "export_dir", None),
        config_name=getattr(args, "config_name", None),
        instance_name=getattr(args, "instance_name", None),
        include_database=not bool(getattr(args, "no_database", False)),
        include_prism_docs=not bool(getattr(args, "no_database_md", False)),
        use_ai=bool(getattr(args, "use_ai", False)),
        ai_model=getattr(args, "ai_model", None),
        dry_run=bool(getattr(args, "dry_run", False)),
        export_markdown=not bool(getattr(args, "no_export_markdown", False)),
        export_okf=not bool(getattr(args, "no_export_okf", False)),
        preformat=not bool(getattr(args, "no_preformat", False)),
    )


def build_standalone_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="irides-enrichment",
        description="Enrich Irides database catalog & database.md docs with preformatters, PK/FK wikilinks, and optional AI TL;DR.",
    )
    return add_enrichment_arguments(parser)


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_standalone_parser()
    args = parser.parse_args(argv)
    try:
        report = run_enrichment(options_from_args(args))
        print(json.dumps(report.model_dump(mode="json"), indent=2, default=str))
        return 0 if report.ok else 1
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
