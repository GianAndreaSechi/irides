"""MCP tools for asynchronous `irides-prism` repository discovery."""

from __future__ import annotations

import urllib.parse
from typing import Optional

from loguru import logger
import toons

from ..constants import JSON_RESPONSE_FORMAT
from ..models.requests.prism_scan_request import PrismScanRequest
from ..models.responses.generic_response import GenericResponse, ToonResponse, UnifiedResponse
from ..services.api_client import api_client


def register_tools(mcp) -> None:
    """Register async `irides-prism` tools on the FastMCP server."""

    @mcp.tool()
    async def enqueue_prism_scan(request: PrismScanRequest) -> UnifiedResponse:
        """
        Enqueue an async `irides-prism` repository discovery job.
        The Prism worker scans one or more repositories (Git URLs or local paths)
        to generate `database.md` and `technology.md`, optionally opening GitHub/GitLab PRs.
        Returns a job_id to poll via `get_prism_job`.
        """
        logger.info(
            f"MCP: Enqueueing prism scan job paths={request.paths}, mode={request.mode}, "
            f"use_ai={request.use_ai}, open_pr={request.open_pr}"
        )
        api_response = await api_client.post(
            "/prism/scan",
            payload=request.model_dump(),
            response_format=JSON_RESPONSE_FORMAT,
        )
        if "error" in api_response:
            return GenericResponse(message=api_response["error"], error=api_response["error"])

        return GenericResponse(
            message="Prism scan job enqueued. Use get_prism_job(job_id) to poll status.",
            data=api_response.get("data"),
        )

    @mcp.tool()
    async def get_prism_job(
        job_id: str,
        include_results: Optional[bool] = False,
    ) -> UnifiedResponse:
        """
        Get the status of an async `irides-prism` job by job_id.
        Set include_results=True to retrieve the full generated repository reports (TOON-encoded).
        """
        logger.info(f"MCP: Getting prism job {job_id} (include_results={include_results})")
        encoded_job_id = urllib.parse.quote(str(job_id), safe="")
        endpoint = f"/prism/scan/{encoded_job_id}?include_results={str(bool(include_results)).lower()}"
        api_response = await api_client.get(endpoint, response_format=JSON_RESPONSE_FORMAT)
        if "error" in api_response:
            return GenericResponse(message=api_response["error"], error=api_response["error"])

        data = api_response.get("data", {})
        if include_results and data.get("results"):
            results = data.pop("results")
            return ToonResponse(toon=toons.dumps({"job": data, "results": results}))

        return GenericResponse(message="Prism job retrieved successfully.", data=data)

    @mcp.tool()
    async def list_prism_jobs(limit: Optional[int] = 20) -> UnifiedResponse:
        """
        List recent async `irides-prism` scan jobs (newest first).
        """
        logger.info(f"MCP: Listing prism jobs (limit={limit})")
        api_response = await api_client.get(
            f"/prism/scans?limit={limit}",
            response_format=JSON_RESPONSE_FORMAT,
        )
        if "error" in api_response:
            return GenericResponse(message=api_response["error"], error=api_response["error"])

        return GenericResponse(
            message="Prism jobs retrieved successfully.",
            data=api_response.get("data"),
        )
