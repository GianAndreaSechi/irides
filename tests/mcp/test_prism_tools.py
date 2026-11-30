import asyncio
import json
import sys
import types
from unittest.mock import AsyncMock, patch

from irides_mcp.models.requests.prism_scan_request import PrismScanRequest
from irides_mcp.models.responses.generic_response import GenericResponse, ToonResponse


class _FakeMCP:
    """Minimal stand-in capturing tools registered via `@mcp.tool()`."""

    def __init__(self) -> None:
        self.tools = {}

    def tool(self):
        def _decorator(fn):
            self.tools[fn.__name__] = fn
            return fn

        return _decorator


def _ensure_toons_module():
    if "toons" not in sys.modules:
        try:
            import toons  # noqa: F401
        except ImportError:
            sys.modules["toons"] = types.SimpleNamespace(dumps=lambda obj: json.dumps(obj))


def test_mcp_prism_tools_enqueue_get_and_list():
    _ensure_toons_module()
    from irides_mcp.tools.prism_tools import register_tools

    mcp = _FakeMCP()
    register_tools(mcp)
    tools = mcp.tools

    assert {"enqueue_prism_scan", "get_prism_job", "list_prism_jobs"} <= set(tools.keys())

    enqueue_fn = tools["enqueue_prism_scan"]
    get_fn = tools["get_prism_job"]
    list_fn = tools["list_prism_jobs"]

    with patch("irides_mcp.tools.prism_tools.api_client") as mock_client:
        mock_client.post = AsyncMock(return_value={"data": {"job_id": "pj-1", "status": "pending"}})
        res_enqueue = asyncio.run(
            enqueue_fn(PrismScanRequest(paths=["https://github.com/org/repo.git"], open_pr=True))
        )
        assert isinstance(res_enqueue, GenericResponse)
        assert res_enqueue.data["job_id"] == "pj-1"

        mock_client.get = AsyncMock(
            return_value={
                "data": {
                    "job_id": "pj-1",
                    "status": "completed",
                    "results": [{"project": "repo", "ok": True}],
                }
            }
        )
        res_get = asyncio.run(get_fn("pj-1", include_results=True))
        assert isinstance(res_get, ToonResponse)
        assert "pj-1" in res_get.toon

        mock_client.get = AsyncMock(return_value={"data": [{"job_id": "pj-1"}]})
        res_list = asyncio.run(list_fn(limit=10))
        assert isinstance(res_list, GenericResponse)
        assert res_list.data[0]["job_id"] == "pj-1"
