from fastapi import APIRouter, FastAPI, HTTPException, Request, Header, Depends
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from typing import Optional, Dict, Any, List
from pathlib import Path
from pydantic import BaseModel
from loguru import logger
from datetime import datetime, timezone
import asyncio
import os
import secrets

_STATIC_DIR = Path(__file__).parent / "static"
_UI_FILE = _STATIC_DIR / "index.html"

from irides_core.config.configurations import ensure_dotenv_loaded
from irides_core.db.manager import ConnectorManager
from irides_core.db.models import (
    Instance, Schema, Table,
    TableDescription
)
from irides_core.config.cache_manager import CacheManager
from irides_core.config.config_service import ConfigService
from api.irides_api.services.instance_service import InstanceService
from api.irides_api.services.schema_service import SchemaService
from api.irides_api.services.table_service import TableService
from api.irides_api.services.describe_table_service import DescribeTableService

from api.irides_api.models.requests.connection_request import ConnectionRequest
from api.irides_api.models.requests.instance_request import InstanceRequest
from api.irides_api.models.requests.schema_request import SchemaRequest
from api.irides_api.models.requests.table_request import TableRequest
from api.irides_api.models.requests.describe_table_request import DescribeTableRequest
from api.irides_api.models.requests.scan_request import ScanRequest
from api.irides_api.services.catalog_service import CatalogExplorerService  # noqa: F401
from api.irides_api.services.redis_health import (
    check_redis_status,
    format_redis_unavailable_detail,
    is_redis_unavailable_error,
)
from api.irides_api.services.response_service import api_response
from api.irides_api.services.scan_service import ScanService
from irides_core.jobs.job_store import JobStore
from api.irides_api.routers.catalog_router import router as catalog_router
from api.irides_api.routers.enrichment_router import router as enrichment_router
from api.irides_api.routers.metadata_router import router as metadata_router
from api.irides_api.routers.prism_router import router as prism_router

ensure_dotenv_loaded()

app = FastAPI(
    title="Irides API",
    description="API for connecting to various databases, performing introspection, and running repository discovery.",
    version="0.4.0",
)
app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

# Lazily initialized singletons (no Redis/network calls at module import time)
cache_manager: Optional[CacheManager] = None
connector_manager: Optional[ConnectorManager] = None
config_service: Optional[ConfigService] = None
instance_service: Optional[InstanceService] = None
schema_service: Optional[SchemaService] = None
table_service: Optional[TableService] = None
describe_table_service: Optional[DescribeTableService] = None
job_store: Optional[JobStore] = None
scan_service: Optional[ScanService] = None


def _get_connector_manager() -> ConnectorManager:
    global cache_manager, connector_manager
    if connector_manager is None:
        if cache_manager is None:
            cache_manager = CacheManager(
                host=os.getenv("REDIS_HOST", "localhost"),
                port=int(os.getenv("REDIS_PORT", 6379)),
                db=int(os.getenv("REDIS_DB", 0)),
                ttl_seconds=int(os.getenv("REDIS_TTL_SECONDS", 86400)),
                socket_connect_timeout=float(os.getenv("REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", 2)),
                socket_timeout=float(os.getenv("REDIS_CACHE_SOCKET_TIMEOUT_SECONDS", 2)),
            )
        connector_manager = ConnectorManager(cache_manager)
    return connector_manager


def get_config_service() -> ConfigService:
    global config_service
    if config_service is None:
        config_service = ConfigService(_get_connector_manager())
    return config_service


def get_instance_service() -> InstanceService:
    global instance_service
    if instance_service is None:
        instance_service = InstanceService(get_config_service(), _get_connector_manager())
    return instance_service


def get_schema_service() -> SchemaService:
    global schema_service
    if schema_service is None:
        schema_service = SchemaService(get_config_service(), _get_connector_manager())
    return schema_service


def get_table_service() -> TableService:
    global table_service
    if table_service is None:
        table_service = TableService(get_config_service(), _get_connector_manager())
    return table_service


def get_describe_table_service() -> DescribeTableService:
    global describe_table_service
    if describe_table_service is None:
        describe_table_service = DescribeTableService(get_config_service(), _get_connector_manager())
    return describe_table_service


def get_scan_service() -> ScanService:
    global job_store, scan_service
    if scan_service is None:
        if job_store is None:
            job_store = JobStore(
                host=os.getenv("REDIS_HOST", "localhost"),
                port=int(os.getenv("REDIS_PORT", 6379)),
                db=int(os.getenv("REDIS_DB", 0)),
                prefix=os.getenv("CACHE_KEY_PREFIX", "irides"),
                socket_connect_timeout=float(os.getenv("REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", 2)),
            )
        scan_service = ScanService(job_store, get_config_service())
    return scan_service


def get_redis_status() -> Dict[str, Any]:
    return check_redis_status()


# Helper to extract no_cache header
def get_no_cache_header(no_cache: Optional[str] = Header(None)) -> bool:
    return no_cache is not None and no_cache.lower() == "true"


def verify_api_key(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None),
) -> None:
    expected = os.getenv("IRIDES_API_KEY")
    if not expected:
        return
    token = x_api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


# ---------------------------------------------------------------------------
# v1 router — all business routes live here
# ---------------------------------------------------------------------------

v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_api_key)])

@v1.get("/")
async def read_root(http_request: Request):
    logger.info("Root endpoint accessed.")
    return api_response(http_request, "Welcome to the Irides API!", None)

@v1.get("/ping")
async def ping(http_request: Request):
    logger.info("Ping endpoint accessed.")
    return api_response(
        http_request,
        "Pong!",
        {"status": "success", "timestamp": datetime.now(timezone.utc).isoformat()},
    )


@v1.get("/status")
async def api_status(
    http_request: Request,
    redis_status: Dict[str, Any] = Depends(get_redis_status),
):
    """Report API readiness and whether Redis is active for async queue operations."""
    return api_response(
        http_request,
        "API status retrieved successfully.",
        {
            "status": "ok",
            "async_enabled": bool(redis_status.get("available")),
            "redis": redis_status,
        },
    )

@v1.get("/configurations")
async def get_available_configurations(
    http_request: Request,
    no_cache: bool = Depends(get_no_cache_header),
    cs: ConfigService = Depends(get_config_service),
):
    """
    Get a list of all available database configurations.
    """
    logger.info("API: Fetching available configurations.")
    data = await asyncio.to_thread(cs.get_available_configurations)
    return api_response(http_request, "Available configurations retrieved successfully.", data)

@v1.post("/connect")
async def test_connection(
    req: ConnectionRequest,
    http_request: Request,
    cs: ConfigService = Depends(get_config_service),
):
    """
    Test a connection to a specified database configuration.
    """
    logger.info(f"API: Attempting to test connection for config: {req.config_name}")
    try:
        data = await asyncio.to_thread(cs.test_connection, req.config_name)
        return api_response(http_request, "Connection test successful.", data)
    except ValueError as e:
        logger.error(f"API: Connection test failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except ConnectionError as e:
        logger.error(f"API: Connection test failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect: {e}")
    except Exception as e:
        logger.exception(f"API: An unexpected error occurred during connection test for config: {req.config_name}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")

@v1.post("/instances")
async def list_instances_route(
    req: InstanceRequest,
    http_request: Request,
    no_cache: bool = Depends(get_no_cache_header),
    svc: InstanceService = Depends(get_instance_service),
):
    """
    List all instances (e.g., hosts for MySQL, database files for SQLite)
    for a given connector type. If no connector types are specified,
    instances for all available connector types will be returned.
    """
    logger.info(f"API: Listing instances for config name: {req.config_name}")
    try:
        config_names = [req.config_name] if req.config_name else None
        data = await asyncio.to_thread(svc.list_instances, config_names, no_cache=no_cache)
        return api_response(http_request, "Instances retrieved successfully.", data)
    except ValueError as e:
        logger.error(f"API: Listing instances failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except ConnectionError as e:
        logger.error(f"API: Listing instances failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect: {e}")
    except Exception as e:
        logger.exception(f"API: An unexpected error occurred while listing instances for config name: {req.config_name}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")

@v1.post("/schemas")
async def list_schemas_route(
    req: SchemaRequest,
    http_request: Request,
    no_cache: bool = Depends(get_no_cache_header),
    svc: SchemaService = Depends(get_schema_service),
):
    """
    List all schemas (databases) for a given instance and configuration.
    If config_name is not specified, lists schemas for all available configurations.
    If instance_name is not specified, lists schemas for all instances within the specified configuration(s).
    """
    logger.info(f"API: Listing schemas for config: {req.config_name if req.config_name else 'all'}, instance: {req.instance_name if req.instance_name else 'all'}")
    try:
        data = await asyncio.to_thread(
            svc.list_schemas,
            req.config_name,
            req.instance_name,
            no_cache=no_cache,
        )
        return api_response(http_request, "Schemas retrieved successfully.", data)
    except ValueError as e:
        logger.error(f"API: Listing schemas failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except ConnectionError as e:
        logger.error(f"API: Listing schemas failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect: {e}")
    except Exception as e:
        logger.exception(f"API: An unexpected error occurred while listing schemas for config: {req.config_name}, instance: {req.instance_name}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")

@v1.post("/tables")
async def list_tables_route(
    req: TableRequest,
    http_request: Request,
    no_cache: bool = Depends(get_no_cache_header),
    svc: TableService = Depends(get_table_service),
):
    """
    List all tables for a given schema, instance, and configuration.
    If config_name is not specified, lists tables for all available configurations.
    If instance_name is not specified, lists tables for all instances within the specified configuration(s).
    If schema_name is not specified, lists tables for all schemas within the specified instance(s).
    """
    logger.info(f"API: Listing tables for config: {req.config_name if req.config_name else 'all'}, instance: {req.instance_name if req.instance_name else 'all'}, schema: {req.schema_name if req.schema_name else 'all'}, limit: {req.limit if req.limit else 'none'}, offset: {req.offset if req.offset else 'none'}")
    try:
        data = await asyncio.to_thread(
            svc.list_tables,
            req.config_name,
            req.instance_name,
            req.schema_name,
            req.limit,
            req.offset,
            no_cache=no_cache,
        )
        return api_response(http_request, "Tables retrieved successfully.", data)
    except ValueError as e:
        logger.error(f"API: Listing tables failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except ConnectionError as e:
        logger.error(f"API: Listing tables failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect: {e}")
    except Exception as e:
        logger.exception(f"API: An unexpected error occurred while listing tables for config: {req.config_name}, instance: {req.instance_name}, schema: {req.schema_name}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")

@v1.post("/describe")
async def describe_table_route(
    req: DescribeTableRequest,
    http_request: Request,
    no_cache: bool = Depends(get_no_cache_header),
    svc: DescribeTableService = Depends(get_describe_table_service),
):
    """
    Get a detailed description of a specific table, including columns,
    primary keys, foreign keys, and other indexes.
    If config_name is not specified, describes tables for all available configurations.
    If instance_name is not specified, describes tables for all instances within the specified configuration(s).
    If schema_name is not specified, describes tables for all schemas within the specified instance(s).
    If table_name is not specified, describes all tables within the specified schema(s).
    """
    logger.info(
        f"API: Describing table for config: {req.config_name if req.config_name else 'all'}, "
        f"instance: {req.instance_name if req.instance_name else 'all'}, "
        f"schema: {req.schema_name if req.schema_name else 'all'}, "
        f"table: {req.table_name if req.table_name else 'all'}, "
        f"generate_ai_docs={req.generate_ai_docs}, save_metadata={req.save_metadata}, "
        f"only_if_changed={req.only_if_changed}, export_options={req.export_options.model_dump(mode='json')}"
    )
    try:
        data = await asyncio.to_thread(
            svc.describe_table,
            req.config_name,
            req.instance_name,
            req.schema_name,
            req.table_name,
            no_cache=no_cache,
            generate_ai_docs=req.generate_ai_docs,
            save_metadata=req.save_metadata,
            only_if_changed=req.only_if_changed,
            export_options=req.export_options,
        )
        return api_response(http_request, "Table description retrieved successfully.", data)
    except ValueError as e:
        logger.error(f"API: Describing table failed: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except ConnectionError as e:
        logger.error(f"API: Describing table failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to connect: {e}")
    except Exception as e:
        logger.exception(f"API: An unexpected error occurred while describing table for config: {req.config_name}, instance: {req.instance_name}, schema: {req.schema_name}, table: {req.table_name}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")


# ---------------------------------------------------------------------------
# Async scan endpoints
# ---------------------------------------------------------------------------

@v1.post("/scan", status_code=202)
async def enqueue_scan(
    req: ScanRequest,
    http_request: Request,
    no_cache: bool = Depends(get_no_cache_header),
    svc: ScanService = Depends(get_scan_service),
):
    """
    Enqueue an async scan job.
    The worker will describe all tables matching the given scope and store results.
    Returns a job_id that can be polled via GET /scan/{job_id}.

    Scope resolution (all None = scan everything):
    - config_name=None   → all configurations
    - instance_name=None → all instances within each config
    - schema_name=None   → all schemas within each instance
    """
    logger.info(
        f"API: Enqueuing scan job config={req.config_name}, "
        f"instance={req.instance_name}, schema={req.schema_name}, no_cache={no_cache}, "
        f"generate_ai_docs={req.generate_ai_docs}, save_metadata={req.save_metadata}, "
        f"only_if_changed={req.only_if_changed}, export_options={req.export_options.model_dump(mode='json')}"
    )
    try:
        job = await asyncio.to_thread(
            svc.enqueue_scan,
            req.config_name,
            req.instance_name,
            req.schema_name,
            no_cache=no_cache,
            generate_ai_docs=req.generate_ai_docs,
            save_metadata=req.save_metadata,
            only_if_changed=req.only_if_changed,
            export_options=req.export_options,
        )
        return api_response(
            http_request,
            "Scan job enqueued successfully.",
            job.model_dump(mode="json"),
            status_code=202,
        )

    except ConnectionError as e:
        logger.error(f"API: Scan enqueue failed — Redis unreachable: {e}")
        raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(e))
    except ValueError as e:
        logger.error(f"API: Scan enqueue rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        if is_redis_unavailable_error(e):
            logger.error(f"API: Scan enqueue failed — Redis unreachable: {e}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(e))
        logger.exception("API: Unexpected error while enqueuing scan job")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")


@v1.get("/scan/{job_id}")
async def get_scan_job(
    job_id: str,
    http_request: Request,
    include_results: bool = False,
    svc: ScanService = Depends(get_scan_service),
):
    """
    Get the status (and optionally results) of a scan job.
    Add ?include_results=true to retrieve the full list of TableDescriptions.
    """
    try:
        job = await asyncio.to_thread(svc.get_job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Scan job '{job_id}' not found.")

        data = job.model_dump(mode="json")
        if include_results:
            data["results"] = await asyncio.to_thread(svc.get_job_results, job_id)

        return api_response(http_request, "Scan job retrieved successfully.", data)
    except HTTPException:
        raise
    except Exception as e:
        if is_redis_unavailable_error(e):
            logger.error(f"API: Retrieving scan job {job_id} failed — Redis unreachable: {e}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(e))
        logger.exception(f"API: Unexpected error retrieving scan job {job_id}")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")


@v1.get("/scans")
async def list_scan_jobs(
    http_request: Request,
    limit: int = 50,
    svc: ScanService = Depends(get_scan_service),
):
    """
    List recent scan jobs (newest first, no results payload).
    """
    try:
        jobs = await asyncio.to_thread(svc.list_jobs, limit=limit)
        return api_response(
            http_request,
            "Scan jobs retrieved successfully.",
            [j.model_dump(mode="json") for j in jobs],
        )
    except Exception as e:
        if is_redis_unavailable_error(e):
            logger.error(f"API: Listing scan jobs failed — Redis unreachable: {e}")
            raise HTTPException(status_code=503, detail=format_redis_unavailable_detail(e))
        logger.exception("API: Unexpected error listing scan jobs")
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")


v1.include_router(catalog_router)
v1.include_router(metadata_router)
v1.include_router(prism_router)
v1.include_router(enrichment_router)
app.include_router(v1)


@app.get("/ui", response_class=HTMLResponse, include_in_schema=False)
async def serve_ui():
    return _UI_FILE.read_text(encoding="utf-8")


def create_app() -> FastAPI:
    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api.irides_api.main:app", host="0.0.0.0", port=8000)
