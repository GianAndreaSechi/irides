"""Typed results returned by services/controllers."""

from dataclasses import dataclass, field
from typing import Any, List, Optional

from irides_cli.dto.reports import AIReport


@dataclass
class DescribeResult:
    tables: List[Any]
    ai_report: Optional[AIReport] = None
    errors: List[str] = field(default_factory=list)
