"""REST router for unified catalog browsing, Markdown/OKF docs, lexical search, and wikilink graph."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.irides_api.services.catalog_service import CatalogExplorerService
from api.irides_api.services.response_service import api_response
from irides_core.config.storage import get_metadata_store

router = APIRouter(prefix="/catalog", tags=["catalog"])

_catalog_service: Optional[CatalogExplorerService] = None


def get_catalog_service() -> CatalogExplorerService:
    """Return a lazily initialized CatalogExplorerService singleton."""
    global _catalog_service
    if _catalog_service is None:
        _catalog_service = CatalogExplorerService(get_metadata_store())
    return _catalog_service


@router.get("/items")
async def list_catalog_items(
    http_request: Request,
    kind: Optional[str] = Query(None, description="Filter by kind: database or prism"),
    config_name: Optional[str] = Query(None, description="Optional database target config filter"),
    svc: CatalogExplorerService = Depends(get_catalog_service),
):
    """List all catalog items across database tables and Prism repository overviews."""
    if kind is not None and kind not in {"database", "prism"}:
        raise HTTPException(status_code=400, detail="Parameter 'kind' must be 'database' or 'prism'.")
    data = await asyncio.to_thread(svc.list_items, kind=kind, config_name=config_name)
    return api_response(http_request, "Catalog items retrieved successfully.", data)


@router.get("/doc")
async def get_catalog_document(
    http_request: Request,
    id: str = Query(..., description="Canonical catalog doc_id or 'index'"),
    svc: CatalogExplorerService = Depends(get_catalog_service),
):
    """Retrieve Markdown, OKF v0.2, canonical JSON, wikilinks, and backlinks for a catalog doc."""
    try:
        data = await asyncio.to_thread(svc.get_document, id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if data is None:
        raise HTTPException(status_code=404, detail=f"Catalog document '{id}' not found.")
    return api_response(http_request, "Catalog document retrieved successfully.", data)


@router.get("/search")
async def search_catalog(
    http_request: Request,
    q: str = Query("", description="Search query across tables, columns, tags, and Markdown/OKF"),
    kind: Optional[str] = Query(None, description="Optional filter: database or prism"),
    config_name: Optional[str] = Query(None, description="Optional database target config filter"),
    tag: Optional[str] = Query(None, description="Optional exact tag filter"),
    limit: int = Query(30, ge=1, le=200, description="Maximum number of ranked results"),
    svc: CatalogExplorerService = Depends(get_catalog_service),
):
    """Run lightweight lexical search over the Irides catalog."""
    if kind is not None and kind not in {"database", "prism"}:
        raise HTTPException(status_code=400, detail="Parameter 'kind' must be 'database' or 'prism'.")
    data = await asyncio.to_thread(
        svc.search,
        q,
        kind=kind,
        config_name=config_name,
        tag=tag,
        limit=limit,
    )
    return api_response(http_request, "Catalog search completed.", data)


@router.get("/graph")
async def get_catalog_graph(
    http_request: Request,
    include_structure: bool = Query(
        False, description="Include instance and schema hierarchy nodes/edges"
    ),
    config_name: Optional[str] = Query(None, description="Optional database target config filter"),
    svc: CatalogExplorerService = Depends(get_catalog_service),
):
    """Return nodes and edges for an Obsidian-style wikilink and relationship graph."""
    data = await asyncio.to_thread(
        svc.build_graph,
        include_structure=include_structure,
        config_name=config_name,
    )
    return api_response(http_request, "Catalog graph retrieved successfully.", data)
