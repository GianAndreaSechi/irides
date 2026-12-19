"""Human-readable rendering of describe errors (written to stderr)."""

from typing import List

MAX_LISTED_ERRORS = 20
MAX_ERROR_LENGTH = 300


def _short(error: str) -> str:
    text = " ".join(error.split())
    return text if len(text) <= MAX_ERROR_LENGTH else text[: MAX_ERROR_LENGTH - 3] + "..."


def format_describe_errors(errors: List[str]) -> List[str]:
    lines = [f"irides: describe errors: {len(errors)}"]
    for error in errors[:MAX_LISTED_ERRORS]:
        lines.append(f"irides:   {_short(error)}")
    extra = len(errors) - MAX_LISTED_ERRORS
    if extra > 0:
        lines.append(f"irides:   ... and {extra} more")
    return lines
