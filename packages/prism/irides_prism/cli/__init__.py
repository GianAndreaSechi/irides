"""CLI entry points for irides-prism: the ``irides prism`` plugin and the standalone binary."""

from .plugin import register_cli
from .standalone import build_standalone_parser, main, options_from_args

__all__ = [
    "build_standalone_parser",
    "main",
    "options_from_args",
    "register_cli",
]
