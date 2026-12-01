"""REST router for async `irides-enrichment` jobs."""

from __future__ import annotations

import asyncio
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from loguru import logger

from api.irides_api.models.requests.enrichment_request import EnrichmentRequest
from api.irides_api.services.enrichment_service import EnrichmentService
from api.irides_api.services.redis_health import (
    format_redis_unavailable_detail,
    is_redis_unavailable_error,
)
from api.irides_api.services.response_service import api_response
from core.db_connector.enrichment_job_store import EnrichmentJobStore
from core.db_connector.models.enrichment_job import EnrichmentJobScope

router = APIRouter(prefix="/enrichment", tags=["enrichment"])

_enrichment_service: Optional[EnrichmentService] = None


def get_enrichment_service() -> EnrichmentService:
    global _enrichment_service
    if _enrichment_service is None:
        store = EnrichmentJobStore(
            host=os.getenv("REDIS_HOST", "localhost"),
            port=int(os.getenv("REDIS_PORT", 6379)),
            db=int(os.getenv("REDIS_DB", 0)),
            prefix=os.getenv("CACHE_KEY_PREFIX", "irides"),
            socket_connect_timeout=float(os.getenv("REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", 2)),
        )
        _enrichment_service = EnrichmentService(store)
    return _enrichment_service


@router.post("/run", status_code=202)
async def enqueue_enrichment_run(
    req: EnrichmentRequest,
    http_request: Request,
    svc: EnrichmentService = Depends(get_enrichment_service),
):
    """Enqueue an asynchronous `irides-enrichment` job."""
    logger.info(
        f"API: Enqueuing enrichment job paths={req.paths}, config={req.config_name}, "
        f"instance={req.instance_name}, use_ai={req.use_ai}, dry_run={req.dry_run}"
    )
    try:
        scope = EnrichmentJobScope(**req.model_dump())
        job = await asyncio.to_thread(svc.enqueue_run, scope)
        return api_response(
            http_request,
            "Enrichment job enqueued successfully.",
            job.model_dump(mode="json"),
            status_code=202,
        )
    except ConnectionError as exc:
        logger.error(f"API: Enrichment enqueue failed — Redis unreachable: {exc}")
        raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
    except ValueError as exc:
        logger.error(f"API: Enrichment enqueue rejected: {exc}")
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        if is_redis_unavailable_error(exc):
            logger.error(f"API: Enrichment enqueue failed — Redis unreachable: {exc}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
        logger.exception("API: Unexpected error while enqueuing enrichment job")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {exc}")


@router.get("/run/{job_id}")
async def get_enrichment_job(
    job_id: str,
    http_request: Request,
    include_results: bool = False,
    svc: EnrichmentService = Depends(get_enrichment_service),
):
    """Get status (and optionally results) for an async `irides-enrichment` job."""
    try:
        job = await asyncio.to_thread(svc.get_job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Enrichment job '{job_id}' not found.")

        data = job.model_dump(mode="json")
        if include_results:
            data["results"] = await asyncio.to_thread(svc.get_job_results, job_id)

        return api_response(http_request, "Enrichment job retrieved successfully.", data)
    except HTTPException:
        raise
    except Exception as exc:
        if is_redis_unavailable_error(exc):
            logger.error(f"API: Retrieving enrichment job {job_id} failed — Redis unreachable: {exc}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
        logger.exception(f"API: Unexpected error retrieving enrichment job {job_id}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {exc}")


@router.get("/runs")
async def list_enrichment_jobs(
    http_request: Request,
    limit: int = 50,
    svc: EnrichmentService = Depends(get_enrichment_service),
):
    """List recent async `irides-enrichment` jobs (newest first)."""
    try:
        jobs = await asyncio.to_thread(svc.list_jobs, limit=limit)
        return api_response(
            http_request,
            "Enrichment jobs retrieved successfully.",
            [j.model_dump(mode="json") for j in jobs],
        )
    except Exception as exc:
        if is_redis_unavailable_error(exc):
            logger.error(f"API: Listing enrichment jobs failed — Redis unreachable: {exc}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
        logger.exception("API: Unexpected error listing enrichment jobs")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {exc}")
