"""CLI composition root and process-level error handling."""

import json
import sys
from pathlib import Path
from typing import Any, List, Optional
from irides_core.config import load_cwd_dotenv, load_explicit_dotenv

from irides_core.security.redaction import redact_secrets
from irides_core.contracts.manifest import build_reverse_links, validate_project_manifest
from irides_cli.controllers.config_controller import ConfigController
from irides_cli.controllers.init_controller import InitController
from irides_cli.controllers.introspection_controller import IntrospectionController
from irides_cli.controllers.metadata_controller import MetadataController
from irides_cli.dto.results import DescribeResult
from irides_cli.exit_codes import EXIT_AI_FAILURE, EXIT_ERROR
from irides_cli.presentation.describe_report import format_describe_errors
from irides_cli.presentation.ai_report import format_ai_report
from irides_cli.presentation.parser import build_parser


def _json_default(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "dict"):
        return value.dict()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def print_json(data: Any) -> None:
    print(json.dumps(data, default=_json_default, ensure_ascii=False, indent=2))


def run(args: Any) -> Any:
    plugin_handlers = getattr(args, "_plugin_handlers", None) or {}
    if args.command in plugin_handlers:
        return plugin_handlers[args.command](args)
    if args.command == "init":
        return InitController().execute(fmt=args.format, force=args.force)
    if args.command == "config":
        return ConfigController().execute(args)
    if args.command == "metadata":
        return MetadataController().execute(args)
    if args.command == "manifest":
        if args.manifest_command == "validate":
            return validate_project_manifest(
                args.manifest_path,
                require_owner=bool(getattr(args, "require_owner", False)),
            )
        if args.manifest_command == "links":
            return build_reverse_links(args.manifest_paths)
        raise ValueError(f"Unsupported manifest command: {args.manifest_command}")

    config_file = getattr(args, "config_file", None)
    no_cache = bool(getattr(args, "no_cache", False))
    controller = IntrospectionController(config_file=config_file, no_cache=no_cache)
    result = controller.execute(args)
    if args.command == "configurations" and isinstance(result, list) and len(result) == 0:
        print(
            "irides: notice: no database targets configured. Run 'irides init' to generate a configuration template or check your .env.",
            file=sys.stderr,
        )
    return result


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    load_cwd_dotenv()

    env_file = getattr(args, "env_file", None)
    if env_file:
        env_path = Path(env_file)
        allows_create = (
            args.command == "config"
            and getattr(args, "config_command", None) in {"set-env", "set-target"}
        )
        if not env_path.is_file() and not allows_create:
            print(f"irides: Environment file not found: {env_file}", file=sys.stderr)
            return 1
        if env_path.is_file():
            load_explicit_dotenv(env_path)

    try:
        result = run(args)
        if result is None:
            raise ValueError("No metadata found.")
        ai_report = None
        describe_errors: List[str] = []
        if isinstance(result, DescribeResult):
            ai_report = result.ai_report
            describe_errors = result.errors
            result = result.tables
        print_json(result)
        if describe_errors:
            for line in format_describe_errors(describe_errors):
                print(line, file=sys.stderr)
            if not result:
                return EXIT_ERROR
        if ai_report is not None:
            for line in format_ai_report(ai_report):
                print(line, file=sys.stderr)
            if ai_report.should_fail:
                return EXIT_AI_FAILURE
        if getattr(result, "valid", True) is False or getattr(result, "ok", True) is False:
            return 1
        return 0
    except (ConnectionError, ValueError, FileNotFoundError, json.JSONDecodeError) as error:
        print(f"irides: {redact_secrets(str(error))}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"irides: unexpected error: {redact_secrets(str(error))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
