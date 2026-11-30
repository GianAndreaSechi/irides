"""MCP tools for asynchronous `irides-enrichment` catalog and Markdown enrichment."""

from __future__ import annotations

import urllib.parse
from typing import Optional

from loguru import logger
import toons

from ..constants import JSON_RESPONSE_FORMAT
from ..models.requests.enrichment_request import EnrichmentRequest
from ..models.responses.generic_response import GenericResponse, ToonResponse, UnifiedResponse
from ..services.api_client import api_client


def register_tools(mcp) -> None:
    """Register async `irides-enrichment` tools on the FastMCP server."""

    @mcp.tool()
    async def enqueue_enrichment(
        request: Optional[EnrichmentRequest] = None,
    ) -> UnifiedResponse:
        """
        Enqueue an async `irides-enrichment` job.
        Links explicit and implicit PK/FK relationships between DB tables in the same instance,
        links `database.md` files to catalog DB tables with `[[path|alias]]` wikilinks,
        ensures base preformatters, and optionally generates AI-inferred links and TL;DRs.
        Returns a job_id to poll via `get_enrichment_job`.
        """
        req = request or EnrichmentRequest()
        logger.info(
            f"MCP: Enqueueing enrichment job paths={req.paths}, config={req.config_name}, "
            f"instance={req.instance_name}, use_ai={req.use_ai}"
        )
        api_response = await api_client.post(
            "/enrichment/run",
            payload=req.model_dump(),
            response_format=JSON_RESPONSE_FORMAT,
        )
        if "error" in api_response:
            return GenericResponse(message=api_response["error"], error=api_response["error"])

        return GenericResponse(
            message="Enrichment job enqueued. Use get_enrichment_job(job_id) to poll status.",
            data=api_response.get("data"),
        )

    @mcp.tool()
    async def get_enrichment_job(
        job_id: str,
        include_results: Optional[bool] = False,
    ) -> UnifiedResponse:
        """
        Get the status of an async `irides-enrichment` job by job_id.
        Set include_results=True to retrieve the full enrichment report (TOON-encoded).
        """
        logger.info(f"MCP: Getting enrichment job {job_id} (include_results={include_results})")
        encoded_job_id = urllib.parse.quote(str(job_id), safe="")
        endpoint = f"/enrichment/run/{encoded_job_id}?include_results={str(bool(include_results)).lower()}"
        api_response = await api_client.get(endpoint, response_format=JSON_RESPONSE_FORMAT)
        if "error" in api_response:
            return GenericResponse(message=api_response["error"], error=api_response["error"])

        data = api_response.get("data", {})
        if include_results and data.get("results"):
            results = data.pop("results")
            return ToonResponse(toon=toons.dumps({"job": data, "results": results}))

        return GenericResponse(message="Enrichment job retrieved successfully.", data=data)

    @mcp.tool()
    async def list_enrichment_jobs(limit: Optional[int] = 20) -> UnifiedResponse:
        """
        List recent async `irides-enrichment` jobs (newest first).
        """
        logger.info(f"MCP: Listing enrichment jobs (limit={limit})")
        api_response = await api_client.get(
            f"/enrichment/runs?limit={limit}",
            response_format=JSON_RESPONSE_FORMAT,
        )
        if "error" in api_response:
            return GenericResponse(message=api_response["error"], error=api_response["error"])

        return GenericResponse(
            message="Enrichment jobs retrieved successfully.",
            data=api_response.get("data"),
        )
