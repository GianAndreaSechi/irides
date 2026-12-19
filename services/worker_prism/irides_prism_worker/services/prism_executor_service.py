"""Execution service for async `irides-prism` jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from loguru import logger

from irides_core import PrismJobScope, PrismJobStore
from irides_core.jobs.limits import apply_remote_limits
from irides_prism import PrismOptions, run_prism


@dataclass
class PrismExecutionResult:
    count: int = 0
    errors: List[str] = field(default_factory=list)


class PrismExecutorService:
    """Executes multi-repository `irides-prism` discovery jobs and persists results to Redis."""

    def __init__(
        self,
        job_store: PrismJobStore,
        default_output_dir: Optional[str] = None,
    ):
        self.job_store = job_store
        self.default_output_dir = default_output_dir

    def execute(
        self,
        job_id: str,
        scope: PrismJobScope,
        *,
        consumer_name: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> PrismExecutionResult:
        result = PrismExecutionResult()
        effective_output_dir = scope.output_dir or self.default_output_dir
        # remote budgets are clamped to server ceilings; remote models need IRIDES_AGENT_MODEL_ALLOWLIST
        scope_values, job_warnings = apply_remote_limits(scope.model_dump(exclude={"paths", "output_dir"}))

        for target_path in scope.paths:
            self.job_store.heartbeat(
                job_id,
                consumer_name=consumer_name,
                message_id=message_id,
            )
            try:
                # every other scope field (AI/agent limits, git, export flags) maps 1:1 onto PrismOptions
                opts = PrismOptions(
                    **{
                        **scope_values,
                        "paths": [target_path],
                        "output_dir": effective_output_dir,
                    }
                )
                report = run_prism(opts)
                self.job_store.append_result(
                    job_id,
                    {
                        "source": target_path,
                        **({"job_warnings": job_warnings} if job_warnings else {}),
                        **report.model_dump(mode="json"),
                    },
                )
                result.count += len(report.targets)
                for err in report.errors:
                    result.errors.append(err)
                if not report.ok and not report.errors:
                    result.errors.append(f"{target_path}: prism run finished with ok=False")
            except Exception as exc:
                msg = f"{target_path}: {exc}"
                logger.warning(f"PrismExecutorService: failed processing '{target_path}': {exc}")
                result.errors.append(msg)

        return result
