"""REST router for async `irides-prism` repository discovery jobs."""

from __future__ import annotations

import asyncio
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from loguru import logger

from api.irides_api.models.requests.prism_scan_request import PrismScanRequest
from api.irides_api.services.prism_scan_service import PrismScanService
from api.irides_api.services.redis_health import (
    format_redis_unavailable_detail,
    is_redis_unavailable_error,
)
from api.irides_api.services.response_service import api_response
from core.db_connector.models.prism_job import PrismJobScope
from core.db_connector.prism_job_store import PrismJobStore

router = APIRouter(prefix="/prism", tags=["prism"])

_prism_scan_service: Optional[PrismScanService] = None


def get_prism_scan_service() -> PrismScanService:
    global _prism_scan_service
    if _prism_scan_service is None:
        store = PrismJobStore(
            host=os.getenv("REDIS_HOST", "localhost"),
            port=int(os.getenv("REDIS_PORT", 6379)),
            db=int(os.getenv("REDIS_DB", 0)),
            prefix=os.getenv("CACHE_KEY_PREFIX", "irides"),
            socket_connect_timeout=float(os.getenv("REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", 2)),
        )
        _prism_scan_service = PrismScanService(store)
    return _prism_scan_service


@router.post("/scan", status_code=202)
async def enqueue_prism_scan(
    req: PrismScanRequest,
    http_request: Request,
    svc: PrismScanService = Depends(get_prism_scan_service),
):
    """Enqueue an asynchronous `irides-prism` repository discovery job."""
    logger.info(
        f"API: Enqueuing prism scan paths={req.paths}, mode={req.mode}, "
        f"use_ai={req.use_ai}, open_pr={req.open_pr}"
    )
    try:
        scope = PrismJobScope(**req.model_dump())
        job = await asyncio.to_thread(svc.enqueue_scan, scope)
        return api_response(
            http_request,
            "Prism scan job enqueued successfully.",
            job.model_dump(mode="json"),
            status_code=202,
        )
    except ConnectionError as exc:
        logger.error(f"API: Prism scan enqueue failed — Redis unreachable: {exc}")
        raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
    except ValueError as exc:
        logger.error(f"API: Prism scan enqueue rejected: {exc}")
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        if is_redis_unavailable_error(exc):
            logger.error(f"API: Prism scan enqueue failed — Redis unreachable: {exc}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
        logger.exception("API: Unexpected error while enqueuing prism scan job")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {exc}")


@router.get("/scan/{job_id}")
async def get_prism_scan_job(
    job_id: str,
    http_request: Request,
    include_results: bool = False,
    svc: PrismScanService = Depends(get_prism_scan_service),
):
    """Get status (and optionally results) for an async `irides-prism` job."""
    try:
        job = await asyncio.to_thread(svc.get_job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Prism job '{job_id}' not found.")

        data = job.model_dump(mode="json")
        if include_results:
            data["results"] = await asyncio.to_thread(svc.get_job_results, job_id)

        return api_response(http_request, "Prism job retrieved successfully.", data)
    except HTTPException:
        raise
    except Exception as exc:
        if is_redis_unavailable_error(exc):
            logger.error(f"API: Retrieving prism job {job_id} failed — Redis unreachable: {exc}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
        logger.exception(f"API: Unexpected error retrieving prism job {job_id}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {exc}")


@router.get("/scans")
async def list_prism_scan_jobs(
    http_request: Request,
    limit: int = 50,
    svc: PrismScanService = Depends(get_prism_scan_service),
):
    """List recent `irides-prism` scan jobs (newest first)."""
    try:
        jobs = await asyncio.to_thread(svc.list_jobs, limit=limit)
        return api_response(
            http_request,
            "Prism jobs retrieved successfully.",
            [j.model_dump(mode="json") for j in jobs],
        )
    except Exception as exc:
        if is_redis_unavailable_error(exc):
            logger.error(f"API: Listing prism jobs failed — Redis unreachable: {exc}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(exc))
        logger.exception("API: Unexpected error listing prism jobs")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {exc}")
