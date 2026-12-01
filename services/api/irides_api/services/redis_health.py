"""Redis availability check and clear async-queue error formatting for the API."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

try:
    import redis
    from redis.exceptions import ConnectionError as RedisConnectionError
    from redis.exceptions import TimeoutError as RedisTimeoutError
except ImportError:  # pragma: no cover
    redis = None  # type: ignore[assignment]
    RedisConnectionError = ()  # type: ignore[assignment,misc]
    RedisTimeoutError = ()  # type: ignore[assignment,misc]

REDIS_ASYNC_UNAVAILABLE_DETAIL = (
    "Async operations (DB scan, Prism scan, and Enrichment jobs) cannot run because Redis is not "
    "active or reachable. Start Redis first (e.g. `docker compose -f infra/docker-compose.infra.yml up -d`)."
)


def is_redis_unavailable_error(exc: BaseException) -> bool:
    """Return True when `exc` indicates Redis cannot be reached or timed out."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    if RedisConnectionError and isinstance(exc, (RedisConnectionError, RedisTimeoutError)):
        return True
    return False


def format_redis_unavailable_detail(exc: Optional[BaseException] = None) -> str:
    """Build a clear HTTP 503 detail message explaining that async operations require Redis."""
    if exc is None:
        return REDIS_ASYNC_UNAVAILABLE_DETAIL
    return f"{REDIS_ASYNC_UNAVAILABLE_DETAIL} Details: {exc}"


def check_redis_status(
    host: Optional[str] = None,
    port: Optional[int] = None,
    db: Optional[int] = None,
    timeout: float = 1.0,
) -> Dict[str, Any]:
    """Ping Redis with a short timeout and report async queue availability."""
    resolved_host = host or os.getenv("REDIS_HOST", "localhost")
    resolved_port = int(port if port is not None else os.getenv("REDIS_PORT", 6379))
    resolved_db = int(db if db is not None else os.getenv("REDIS_DB", 0))

    if redis is None:
        return {
            "available": False,
            "async_enabled": False,
            "host": resolved_host,
            "port": resolved_port,
            "db": resolved_db,
            "message": REDIS_ASYNC_UNAVAILABLE_DETAIL,
            "error": "The 'redis' Python package is not installed.",
        }

    client = None
    try:
        client = redis.Redis(
            host=resolved_host,
            port=resolved_port,
            db=resolved_db,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
        )
        ok = bool(client.ping())
        return {
            "available": ok,
            "async_enabled": ok,
            "host": resolved_host,
            "port": resolved_port,
            "db": resolved_db,
            "message": (
                "Redis is active and ready for async jobs."
                if ok
                else REDIS_ASYNC_UNAVAILABLE_DETAIL
            ),
            "error": None if ok else "Redis ping returned False.",
        }
    except Exception as exc:
        return {
            "available": False,
            "async_enabled": False,
            "host": resolved_host,
            "port": resolved_port,
            "db": resolved_db,
            "message": REDIS_ASYNC_UNAVAILABLE_DETAIL,
            "error": str(exc),
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
