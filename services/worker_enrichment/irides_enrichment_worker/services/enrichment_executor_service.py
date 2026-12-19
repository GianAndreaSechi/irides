"""Execution service for async `irides-enrichment` jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from loguru import logger

from irides_core import EnrichmentAgentOptionsMixin
from irides_core.jobs.limits import apply_remote_limits
from irides_core.jobs.enrichment_job_store import EnrichmentJobStore
from irides_core.jobs.models.enrichment_job import EnrichmentJobScope
from irides_core.contracts.plugins import load_plugin
from irides_enrichment import EnrichmentOptions, run_enrichment


def _execute_enrichment_plugin(options: EnrichmentOptions):
    try:
        plugin = load_plugin("enrichment")
        return plugin.run(options)
    except KeyError:
        return run_enrichment(options)


@dataclass
class EnrichmentExecutionResult:
    count: int = 0
    errors: List[str] = field(default_factory=list)


class EnrichmentExecutorService:
    """Executes asynchronous `irides-enrichment` jobs and persists outcomes to Redis."""

    def __init__(
        self,
        job_store: EnrichmentJobStore,
        default_metadata_dir: Optional[str] = None,
        default_export_dir: Optional[str] = None,
    ):
        self.job_store = job_store
        self.default_metadata_dir = default_metadata_dir
        self.default_export_dir = default_export_dir

    def execute(
        self,
        job_id: str,
        scope: EnrichmentJobScope,
        *,
        consumer_name: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> EnrichmentExecutionResult:
        result = EnrichmentExecutionResult()
        self.job_store.heartbeat(
            job_id,
            consumer_name=consumer_name,
            message_id=message_id,
        )
        try:
            # agentic-mode controls map 1:1 from the scope onto the options (shared EnrichmentAgentOptionsMixin fields)
            agent_opts, job_warnings = apply_remote_limits(
                {name: getattr(scope, name) for name in EnrichmentAgentOptionsMixin.model_fields}
            )
            opts = EnrichmentOptions(
                **agent_opts,
                paths=scope.paths,
                metadata_dir=scope.metadata_dir or self.default_metadata_dir,
                export_dir=scope.export_dir or self.default_export_dir,
                config_name=scope.config_name,
                instance_name=scope.instance_name,
                include_database=scope.include_database,
                include_prism_docs=scope.include_prism_docs,
                use_ai=scope.use_ai,
                ai_model=apply_remote_limits({"ai_model": scope.ai_model})[0]["ai_model"],
                dry_run=scope.dry_run,
                export_markdown=scope.export_markdown,
                export_okf=scope.export_okf,
                preformat=scope.preformat,
            )
            report = _execute_enrichment_plugin(opts)
            payload = report.model_dump(mode="json")
            if job_warnings or scope.ai_model:
                payload["job_warnings"] = [
                    *job_warnings,
                    *apply_remote_limits({"ai_model": scope.ai_model})[1],
                ]
            self.job_store.append_result(job_id, payload)
            result.count = len(report.targets)
            result.errors.extend(report.errors)
            if not report.ok and not report.errors:
                result.errors.append("enrichment run finished with ok=False")
        except Exception as exc:
            logger.warning(f"EnrichmentExecutorService: failed processing job {job_id}: {exc}")
            result.errors.append(str(exc))

        return result
