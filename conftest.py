import sys
import os

_ROOT = os.path.dirname(__file__)

# Make packages and services importable from tests regardless of root layout
for subpath in (
    "",
    "packages",
    "services",
    "packages/core",
    "packages/cli",
    "packages/prism",
    "packages/enrichment",
    "services/api",
    "services/worker",
    "services/worker_prism",
    "services/worker_enrichment",
    "services/mcp",
):
    candidate = os.path.join(_ROOT, subpath) if subpath else _ROOT
    if candidate not in sys.path:
        sys.path.insert(0, candidate)
