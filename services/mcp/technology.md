---
managed_by: irides
generated_by: irides-prism
doc_type: technology
schema_version: '1'
project: mcp
repository: https://github.com/GianAndreaSechi/irides.git
project_path: services/mcp
mode: static
technologies:
- canonical_id: fastmcp
  name: FastMCP
  category: Frameworks & Runtime
  purpose: Model Context Protocol server framework
  confidence: high
  evidence:
  - path: requirements.txt
    symbol: fastmcp
    detail: requirements
  - path: irides_mcp/server.py
    symbol: fastmcp
    detail: python import
  - path: irides_mcp/tools/database_tools.py
    symbol: fastmcp
    detail: python import
  - path: irides_mcp/tools/healtz_tools.py
    symbol: fastmcp
    detail: python import
- canonical_id: pydantic
  name: Pydantic
  category: Frameworks & Runtime
  purpose: Data validation and settings modeling
  confidence: medium
  evidence:
  - path: irides_mcp/models/requests/describe_table_request.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/requests/export_options.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/requests/instance_request.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/requests/prism_scan_request.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/requests/scan_request.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/requests/schema_request.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/requests/table_request.py
    symbol: pydantic
    detail: python import
  - path: irides_mcp/models/responses/generic_response.py
    symbol: pydantic
    detail: python import
- canonical_id: docker
  name: Docker
  category: Infrastructure & DevOps
  purpose: Container packaging and runtime
  confidence: high
  evidence:
  - path: Dockerfile
    detail: config/project file
- canonical_id: docker-compose
  name: Docker Compose
  category: Infrastructure & DevOps
  purpose: Multi-container service orchestration
  confidence: high
  evidence:
  - path: docker-compose.yml
    detail: config/project file
---

# Technology Overview — mcp

## Frameworks & Runtime

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| FastMCP |  | Model Context Protocol server framework | high | `requirements.txt (fastmcp)`, `irides_mcp/server.py (fastmcp)`, `irides_mcp/tools/database_tools.py (fastmcp)`, +1 more |
| Pydantic |  | Data validation and settings modeling | medium | `irides_mcp/models/requests/describe_table_request.py (pydantic)`, `irides_mcp/models/requests/export_options.py (pydantic)`, `irides_mcp/models/requests/instance_request.py (pydantic)`, +5 more |

## Infrastructure & DevOps

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Docker |  | Container packaging and runtime | high | `Dockerfile` |
| Docker Compose |  | Multi-container service orchestration | high | `docker-compose.yml` |
