"""Pure data describing the AI documentation results of a ``describe`` run."""

from dataclasses import dataclass, field
from typing import Any, List


@dataclass(frozen=True)
class AIFailure:
    table: str  # config/instance/schema.table
    error: str


@dataclass
class AIReport:
    generated: int = 0
    reused: int = 0
    failed: int = 0
    failures: List[AIFailure] = field(default_factory=list)
    fail_on_ai_error: bool = False

    @property
    def total(self) -> int:
        return self.generated + self.reused + self.failed

    @property
    def should_fail(self) -> bool:
        return self.fail_on_ai_error and self.failed > 0

    @classmethod
    def from_outcomes(cls, outcomes: List[Any], fail_on_ai_error: bool = False) -> "AIReport":
        report = cls(fail_on_ai_error=fail_on_ai_error)
        for item in outcomes:
            desc = getattr(item, "description", None)
            if desc is None:
                continue
            status = getattr(desc, "ai_generation_status", None)
            if status == "generated":
                report.generated += 1
            elif status == "reused":
                report.reused += 1
            elif status == "failed":
                report.failed += 1
                report.failures.append(
                    AIFailure(
                        table=f"{item.config_name}/{item.instance_name}/"
                        f"{item.schema_name}.{item.table_name}",
                        error=str(getattr(desc, "ai_generation_error", None) or "unknown error"),
                    )
                )
        return report
