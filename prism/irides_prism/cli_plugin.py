"""CLI plugin registration for `irides prism`."""

from __future__ import annotations

import argparse
from typing import Any

from irides_cli.plugins import CLIPlugin

from .models import PrismOptions
from .runner import run_prism


def _handle_prism(args: argparse.Namespace) -> Any:
    options = PrismOptions(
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
    )
    return run_prism(options)


def register_cli(subparsers: argparse._SubParsersAction) -> CLIPlugin:
    """Register the `prism` subcommand on `irides` CLI."""
    cmd = subparsers.add_parser(
        "prism",
        help="Scan local folders or Git repos to generate database.md and technology.md",
    )
    cmd.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="Local directories or Git repository URLs to scan (default: '.')",
    )
    cmd.add_argument(
        "--mode",
        choices=["auto", "single", "monorepo"],
        default="auto",
        help="Project layout mode: auto (default), single, or monorepo",
    )
    cmd.add_argument(
        "--project-dir",
        action="append",
        default=[],
        help="Explicit subproject directory within a monorepo (repeatable)",
    )
    cmd.add_argument(
        "--output-dir",
        help="Optional directory to write generated files instead of project root(s)",
    )
    cmd.add_argument(
        "--only",
        choices=["all", "database", "technology"],
        default="all",
        help="Limit output to database.md, technology.md, or both (default: all)",
    )
    cmd.add_argument(
        "--use-ai",
        action="store_true",
        help="Enable optional 2-stage AI refinement via LiteLLM when an API key is available",
    )
    cmd.add_argument(
        "--ai-model",
        help="Override LITELLM_MODEL for AI refinement",
    )
    cmd.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing database.md/technology.md even if not managed by Irides",
    )
    cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview discovery results without writing files or pushing PRs",
    )
    cmd.add_argument(
        "--open-pr",
        action="store_true",
        help="Commit generated files on a branch, push, and open/update a GitHub/GitLab PR",
    )
    cmd.add_argument(
        "--git-provider",
        choices=["auto", "github", "gitlab"],
        default="auto",
        help="Git hosting provider for PR creation (default: auto)",
    )
    cmd.add_argument(
        "--base-branch",
        help="Target base branch for Pull/Merge Request",
    )
    cmd.add_argument(
        "--branch",
        default="irides/docs-update",
        help="Branch name for commits and Pull/Merge Requests (default: irides/docs-update)",
    )
    cmd.add_argument(
        "--pr-title",
        help="Custom commit message and PR title",
    )
    cmd.add_argument(
        "--pr-draft",
        action="store_true",
        help="Open Pull/Merge Request as draft",
    )

    return CLIPlugin(
        name="prism",
        command="prism",
        handler=_handle_prism,
    )
