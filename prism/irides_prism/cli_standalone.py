"""Standalone CLI entrypoint (`irides-prism`) usable without `irides-cli`."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, List, Optional

from dotenv import load_dotenv

from .models import PrismOptions
from .runner import run_prism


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
    """Build a PrismOptions DTO from parsed CLI arguments."""
    return PrismOptions(
        paths=list(args.paths or ["."]),
        mode=args.mode,
        project_dirs=list(args.project_dir or []),
        output_dir=args.output_dir,
        only=args.only,
        use_ai=bool(args.use_ai),
        ai_model=args.ai_model,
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
    parser.add_argument("--version", action="version", version="irides-prism 0.2.0")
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

    load_dotenv(dotenv_path=Path.cwd() / ".env")
    env_file = getattr(args, "env_file", None)
    if env_file:
        env_path = Path(env_file)
        if not env_path.is_file():
            print(f"irides-prism: Environment file not found: {env_file}", file=sys.stderr)
            return 1
        load_dotenv(dotenv_path=env_path, override=True)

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
