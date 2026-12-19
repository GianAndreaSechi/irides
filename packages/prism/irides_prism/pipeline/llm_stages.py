"""The optional LLM stages of a prism run: refiner (``--use-ai``) then agent (``--agentic``) for one project.

Both run inside the same untrusted-``.env`` window (``env_guard``). Any failure keeps the document the stage received;
warnings are appended to the run report.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from irides_core import DatabaseOverviewDoc, TechnologyOverviewDoc
from irides_core.config import llm_keys_from_cwd_dotenv

from .env_guard import ignore_env_keys, untrusted_config_block
from ..llm.agentic import AgentOutcome, run_agentic_refinement
from ..llm.outcomes import AiOutcome, RefinementReport
from ..llm.refiner import refine_with_ai_detailed
from ..ai_settings import AgentSettings, AiSettings
from ..scan.detectors import ScanContext
from ..models import PrismOptions, PrismReport, ProjectTarget


@dataclass
class LlmStageResult:
    """Documents after the LLM stages plus what the result model reports about them."""

    db_doc: DatabaseOverviewDoc
    tech_doc: TechnologyOverviewDoc
    ai_outcome: Optional[AiOutcome] = None
    agent_outcome: Optional[AgentOutcome] = None

    @property
    def ai_status(self) -> str:
        return self.ai_outcome.status if self.ai_outcome else "disabled"

    @property
    def agent_status(self) -> str:
        return self.agent_outcome.status if self.agent_outcome else "disabled"

    @property
    def mode(self) -> str:
        return "ai" if self.ai_status == "applied" or self.agent_status == "completed" else "static"

    def result_fields(self) -> Dict[str, Any]:
        """Keyword arguments for :class:`ProjectPrismResult` (agent additions count with the refiner's)."""
        reports: List[RefinementReport] = [o.report for o in (self.ai_outcome, self.agent_outcome) if o is not None]
        agent = self.agent_outcome
        return {
            "mode": self.mode,
            "ai_status": self.ai_status,
            "ai_error": self.ai_outcome.error if self.ai_outcome else None,
            "ai_verified": sum(r.verified for r in reports),
            "ai_unverified": sum(r.unverified for r in reports),
            "ai_dropped": sum(r.dropped for r in reports),
            "ai_removed": [x for r in reports for x in r.removed],
            "ai_notes": [x for r in reports for x in r.notes],
            "agent_status": self.agent_status,
            "agent_steps": agent.steps if agent else 0,
            "agent_tokens": agent.tokens_used if agent else 0,
            "agent_tool_calls": agent.tool_calls if agent else 0,
            "agent_error": agent.error if agent else None,
            "suggested_rules": agent.suggested_rules if agent else [],
        }


def _warn_ai(report: PrismReport, project: str, outcome: AiOutcome) -> None:
    if outcome.status == "skipped_untrusted_config":
        report.warnings.append(f"{project}: AI step skipped: {outcome.error}")
    elif outcome.status == "skipped_no_api_key":
        report.warnings.append(f"{project}: AI requested (--use-ai) but no API key is configured; used static mode.")
    elif outcome.status == "failed" and outcome.error:
        report.warnings.append(f"{project}: AI refinement failed ({outcome.error}); used static mode.")


def _warn_agent(report: PrismReport, project: str, outcome: AgentOutcome) -> None:
    if outcome.status == "skipped_untrusted_config":
        report.warnings.append(f"{project}: agent step skipped: {outcome.error}")
    elif outcome.status == "skipped_no_api_key":
        report.warnings.append(
            f"{project}: agentic mode requested (--agentic) but no API key is configured; "
            "used the deterministic document."
        )
    elif outcome.status != "completed":
        report.warnings.append(
            f"{project}: agent {outcome.status} ({outcome.error}); kept the document it received."
        )


def run_llm_stages(
    ctx: ScanContext,
    db_doc: DatabaseOverviewDoc,
    tech_doc: TechnologyOverviewDoc,
    *,
    opts: PrismOptions,
    target: ProjectTarget,
    ai_settings: Optional[AiSettings],
    agent_settings: AgentSettings,
    report: PrismReport,
) -> LlmStageResult:
    """Run the enabled stages (refiner first, then the agent on the refined documents) for one project."""
    result = LlmStageResult(db_doc, tech_doc)
    if not (opts.use_ai or agent_settings.enabled):
        return result

    # A .env inside the scanned tree is untrusted: it must not redirect the LLM endpoint/model.
    untrusted = llm_keys_from_cwd_dotenv(target.repo_root)
    if untrusted:
        report.warnings.append(
            f"{target.project_id}: ignoring {', '.join(untrusted)} loaded from the scanned "
            "project's .env (untrusted); using the process environment / --env-file only."
        )
    with ignore_env_keys(untrusted):
        blocked = untrusted_config_block(untrusted)
        if opts.use_ai:
            if blocked:
                result.ai_outcome = AiOutcome(db_doc, tech_doc, "skipped_untrusted_config", blocked)
            else:
                result.ai_outcome = refine_with_ai_detailed(
                    ctx, db_doc, tech_doc, model_name=opts.ai_model, settings=ai_settings
                )
            result.db_doc, result.tech_doc = result.ai_outcome.db_doc, result.ai_outcome.tech_doc
        if agent_settings.enabled:
            if blocked:
                result.agent_outcome = AgentOutcome(result.db_doc, result.tech_doc, "skipped_untrusted_config", blocked)
            else:
                # the agent works on the refined docs when --use-ai ran first
                result.agent_outcome = run_agentic_refinement(
                    ctx,
                    result.db_doc,
                    result.tech_doc,
                    ai_settings=ai_settings,  # type: ignore[arg-type]
                    agent_settings=agent_settings,
                )
            result.db_doc, result.tech_doc = result.agent_outcome.db_doc, result.agent_outcome.tech_doc
    if result.ai_outcome is not None:
        _warn_ai(report, target.project_id, result.ai_outcome)
    if result.agent_outcome is not None:
        _warn_agent(report, target.project_id, result.agent_outcome)
    return result
