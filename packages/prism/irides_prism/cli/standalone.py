"""Standalone CLI entrypoint (`irides-prism`) usable without `irides-cli`."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, List, Optional

from irides_core import (
    PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
    PRISM_DISCOVERY_MAX_MAX_DEPTH,
    PRISM_DISCOVERY_MIN_MAX_DEPTH,
    PrismAiOptionsMixin,
)
from irides_core.config import load_cwd_dotenv, load_explicit_dotenv

from ..models import PrismOptions
from ..pipeline.runner import run_prism


def _positive_int_arg(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a positive integer (got {value!r})") from None
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive integer (got {value!r})")
    return parsed


def _max_depth_arg(value: str) -> int:
    _lo, _hi = PRISM_DISCOVERY_MIN_MAX_DEPTH, PRISM_DISCOVERY_MAX_MAX_DEPTH
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be an integer between {_lo} and {_hi} (got {value!r})") from None
    if not _lo <= parsed <= _hi:
        raise argparse.ArgumentTypeError(f"must be an integer between {_lo} and {_hi} (got {value!r})")
    return parsed


def _positive_float_arg(value: str) -> float:
    try:
        parsed = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a positive number (got {value!r})") from None
    if not parsed > 0 or parsed == float("inf"):
        raise argparse.ArgumentTypeError(f"must be a positive number (got {value!r})")
    return parsed


def add_prism_arguments(parser: argparse.ArgumentParser) -> None:
    """Attach all `irides-prism` CLI arguments to an argparse parser."""
    parser.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="Local directories or Git repository URLs to scan (default: '.')",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "single", "monorepo"],
        default="auto",
        help="Project layout mode: auto (default), single, or monorepo",
    )
    parser.add_argument(
        "--project-dir",
        action="append",
        default=[],
        help="Explicit subproject directory within a monorepo (repeatable)",
    )
    parser.add_argument(
        "--max-depth",
        type=_max_depth_arg,
        default=PRISM_DISCOVERY_DEFAULT_MAX_DEPTH,
        help=(
            "Maximum directory depth for subproject discovery in auto/monorepo mode "
            f"({PRISM_DISCOVERY_MIN_MAX_DEPTH}-{PRISM_DISCOVERY_MAX_MAX_DEPTH}, default {PRISM_DISCOVERY_DEFAULT_MAX_DEPTH})"
        ),
    )
    parser.add_argument(
        "--output-dir",
        help="Optional directory to write generated files instead of project root(s)",
    )
    parser.add_argument(
        "--only",
        choices=["all", "database", "technology"],
        default="all",
        help="Limit output to database.md, technology.md, or both (default: all)",
    )
    parser.add_argument(
        "--use-ai",
        action="store_true",
        help="Enable optional 2-stage AI refinement via LiteLLM when an API key is available",
    )
    parser.add_argument(
        "--ai-model",
        help="Override LITELLM_MODEL for AI refinement",
    )
    parser.add_argument(
        "--ai-max-chars",
        type=_positive_int_arg,
        help="Total characters of code excerpts sent to the AI (env PRISM_AI_MAX_CHARS, default 16000)",
    )
    parser.add_argument(
        "--ai-max-files",
        type=_positive_int_arg,
        help="Maximum number of files sent to the AI (env PRISM_AI_MAX_FILES, default 12)",
    )
    parser.add_argument(
        "--ai-file-chars",
        type=_positive_int_arg,
        help="Maximum excerpt characters per file (env PRISM_AI_FILE_CHARS, default 2500)",
    )
    parser.add_argument(
        "--ai-strategy",
        choices=["single", "map-reduce"],
        help="AI strategy: one call (single, default) or one call per module plus a merge call (env PRISM_AI_STRATEGY)",
    )
    parser.add_argument(
        "--ai-max-calls",
        type=_positive_int_arg,
        help="Maximum number of per-module calls in map-reduce mode (env PRISM_AI_MAX_CALLS, default 8)",
    )
    parser.add_argument(
        "--ai-temperature",
        type=float,
        help="Sampling temperature for AI calls, 0-2 (env PRISM_AI_TEMPERATURE, default 0)",
    )
    parser.add_argument(
        "--ai-max-tokens",
        type=_positive_int_arg,
        help="Maximum completion tokens per AI call (env PRISM_AI_MAX_TOKENS / LITELLM_MAX_TOKENS, default 4096)",
    )
    parser.add_argument(
        "--ai-keep-unverified",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Keep AI additions whose citation cannot be verified (low confidence, flagged) instead of dropping them "
        "(env PRISM_AI_KEEP_UNVERIFIED; --no-ai-keep-unverified forces dropping). UNSAFE for untrusted repositories",
    )
    parser.add_argument(
        "--agentic",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Opt-in agentic mode: a bounded, read-only tool-calling agent (list_files/read_file/grep, confined to the "
        "scanned project) investigates the doubts report; independent from --use-ai (with both, the refiner runs first). "
        "Needs a model with solid tool calling (env PRISM_AGENTIC, default off; any failure falls back to the document it received)",
    )
    parser.add_argument(
        "--max-steps",
        dest="agent_max_steps",
        type=_positive_int_arg,
        help="Maximum agent steps / tool-calling rounds (env PRISM_AGENT_MAX_STEPS, default 15)",
    )
    parser.add_argument(
        "--agent-timeout",
        type=_positive_float_arg,
        help="Agent wall-clock timeout in seconds (env PRISM_AGENT_TIMEOUT, default 300)",
    )
    parser.add_argument(
        "--agent-max-tokens",
        type=_positive_int_arg,
        help="Agent total token budget, prompt+completion (env PRISM_AGENT_MAX_TOKENS, default 200000)",
    )
    parser.add_argument(
        "--agent-model",
        help="Model for the agent (env LITELLM_AGENT_MODEL, falling back to LITELLM_MODEL)",
    )
    parser.add_argument(
        "--override-file",
        metavar="PATH",
        help="Curated override file (YAML, see the prism README) applied LAST with the highest priority to every "
        "project, instead of each project's own irides.prism.yaml / .yml. An invalid file is reported and ignored",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing database.md/technology.md even if not managed by Irides",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview discovery results without writing files or pushing PRs",
    )
    parser.add_argument(
        "--open-pr",
        action="store_true",
        help="Commit generated files on a branch, push, and open/update a GitHub/GitLab PR",
    )
    parser.add_argument(
        "--git-provider",
        choices=["auto", "github", "gitlab"],
        default="auto",
        help="Git hosting provider for PR creation (default: auto)",
    )
    parser.add_argument(
        "--base-branch",
        help="Target base branch for Pull/Merge Request",
    )
    parser.add_argument(
        "--branch",
        default="irides/docs-update",
        help="Branch name for commits and Pull/Merge Requests (default: irides/docs-update)",
    )
    parser.add_argument(
        "--pr-title",
        help="Custom commit message and PR title",
    )
    parser.add_argument(
        "--pr-draft",
        action="store_true",
        help="Open Pull/Merge Request as draft",
    )
    parser.add_argument(
        "--no-save-metadata",
        dest="save_metadata",
        action="store_false",
        default=True,
        help="Skip saving canonical JSON metadata in STORAGE_METADATA_DIR",
    )
    parser.add_argument(
        "--no-export-markdown",
        dest="export_markdown",
        action="store_false",
        default=True,
        help="Disable the default Markdown export under STORAGE_EXPORT_DIR",
    )
    parser.add_argument(
        "--no-export-okf",
        dest="export_okf",
        action="store_false",
        default=True,
        help="Disable the default OKF v0.2 catalog bundle export",
    )


def options_from_args(args: argparse.Namespace) -> PrismOptions:
    """Build a PrismOptions DTO from parsed CLI arguments.

    The AI refinement / agentic limits are the fields of :class:`PrismAiOptionsMixin`; each is read from the namespace
    under its own name (``None`` when the flag is absent), so new mixin fields only need a CLI flag.
    """
    ai_limits = {name: getattr(args, name, None) for name in PrismAiOptionsMixin.model_fields}
    return PrismOptions(
        paths=list(args.paths or ["."]),
        mode=args.mode,
        project_dirs=list(args.project_dir or []),
        max_depth=getattr(args, "max_depth", PRISM_DISCOVERY_DEFAULT_MAX_DEPTH),
        output_dir=args.output_dir,
        only=args.only,
        use_ai=bool(args.use_ai),
        ai_model=args.ai_model,
        **ai_limits,
        override_file=getattr(args, "override_file", None),
        force=bool(args.force),
        dry_run=bool(args.dry_run),
        open_pr=bool(args.open_pr),
        git_provider=args.git_provider,
        base_branch=args.base_branch,
        branch=args.branch,
        pr_title=args.pr_title,
        pr_draft=bool(args.pr_draft),
        save_metadata=bool(args.save_metadata),
        export_markdown=bool(args.export_markdown),
        export_okf=bool(args.export_okf),
    )


def build_standalone_parser() -> argparse.ArgumentParser:
    """Create the standalone `irides-prism` CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="irides-prism",
        description="Scan local folders or Git repositories to generate database.md and technology.md.",
    )
    parser.add_argument("--version", action="version", version="irides-prism 0.3.1")
    parser.add_argument(
        "-e", "--env-file", dest="env_file", help="Path to .env file to load variables from"
    )
    add_prism_arguments(parser)
    return parser


def _json_default(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def main(argv: Optional[List[str]] = None) -> int:
    """Entrypoint for the standalone `irides-prism` CLI."""
    args = build_standalone_parser().parse_args(argv)

    load_cwd_dotenv()
    env_file = getattr(args, "env_file", None)
    if env_file:
        env_path = Path(env_file)
        if not env_path.is_file():
            print(f"irides-prism: Environment file not found: {env_file}", file=sys.stderr)
            return 1
        load_explicit_dotenv(env_path)

    try:
        report = run_prism(options_from_args(args))
        print(json.dumps(report, default=_json_default, ensure_ascii=False, indent=2))
        return 0 if report.ok else 1
    except (ValueError, FileNotFoundError) as exc:
        print(f"irides-prism: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"irides-prism: unexpected error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
