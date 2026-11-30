"""Execution service for async `irides-prism` jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from loguru import logger

from core.db_connector.models.prism_job import PrismJobScope
from core.db_connector.prism_job_store import PrismJobStore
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

        for target_path in scope.paths:
            self.job_store.heartbeat(
                job_id,
                consumer_name=consumer_name,
                message_id=message_id,
            )
            try:
                opts = PrismOptions(
                    paths=[target_path],
                    mode=scope.mode,
                    project_dirs=scope.project_dirs,
                    output_dir=effective_output_dir,
                    only=scope.only,
                    use_ai=scope.use_ai,
                    ai_model=scope.ai_model,
                    force=scope.force,
                    dry_run=scope.dry_run,
                    open_pr=scope.open_pr,
                    git_provider=scope.git_provider,
                    base_branch=scope.base_branch,
                    branch=scope.branch,
                    pr_title=scope.pr_title,
                    pr_draft=scope.pr_draft,
                    save_metadata=scope.save_metadata,
                    export_markdown=scope.export_markdown,
                    export_okf=scope.export_okf,
                )
                report = run_prism(opts)
                self.job_store.append_result(
                    job_id,
                    {
                        "source": target_path,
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
