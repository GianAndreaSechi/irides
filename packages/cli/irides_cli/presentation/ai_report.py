"""Human-readable rendering of an AIReport (written to stderr)."""

from typing import List

from irides_cli.dto.reports import AIReport

MAX_LISTED_FAILURES = 10
MAX_ERROR_LENGTH = 160


def _short(error: str) -> str:
    text = " ".join(error.split())
    return text if len(text) <= MAX_ERROR_LENGTH else text[: MAX_ERROR_LENGTH - 3] + "..."


def format_ai_report(report: AIReport) -> List[str]:
    lines = [
        f"irides: AI generated: {report.generated}, reused: {report.reused}, "
        f"failed: {report.failed} / {report.total} tables"
    ]
    for failure in report.failures[:MAX_LISTED_FAILURES]:
        lines.append(f"irides:   AI failed: {failure.table}: {_short(failure.error)}")
    extra = len(report.failures) - MAX_LISTED_FAILURES
    if extra > 0:
        lines.append(f"irides:   ... and {extra} more")
    return lines
