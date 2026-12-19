"""Result containers shared by the AI refiner, the apply step and the agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from irides_core import DatabaseOverviewDoc, DoubtEntry, TechnologyOverviewDoc

from ..models import AiRemoval
from ..security import redact_secrets

_MAX_NOTES = 50

# --------------------------------------------------------------------------------------------------------------
# Result containers
# --------------------------------------------------------------------------------------------------------------
@dataclass
class RefinementReport:
    """Counters and notes collected while applying (and verifying) AI output."""

    verified: int = 0
    unverified: int = 0
    dropped: int = 0
    removed: List[AiRemoval] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    extra_doubts: List[DoubtEntry] = field(default_factory=list)

    def note(self, message: str) -> None:
        if len(self.notes) < _MAX_NOTES:
            self.notes.append(redact_secrets(message))
        elif len(self.notes) == _MAX_NOTES:
            self.notes.append("... further notes omitted")


@dataclass
class AiOutcome:
    """Full result of an AI refinement run."""

    db_doc: DatabaseOverviewDoc
    tech_doc: TechnologyOverviewDoc
    status: str
    error: Optional[str] = None
    report: RefinementReport = field(default_factory=RefinementReport)


