---
managed_by: irides
generated_by: irides-prism
doc_type: technology
schema_version: '1'
project: api
repository: https://github.com/GianAndreaSechi/irides.git
project_path: services/api
mode: static
technologies:
- canonical_id: fastapi
  name: FastAPI
  category: Frameworks & Runtime
  purpose: Asynchronous Python web/API framework
  confidence: high
  evidence:
  - path: requirements.txt
    symbol: fastapi
    detail: requirements
  - path: irides_api/main.py
    symbol: fastapi
    detail: python import
  - path: irides_api/main.py
    symbol: fastapi.responses
    detail: python import
  - path: irides_api/main.py
    symbol: fastapi.staticfiles
    detail: python import
  - path: irides_api/routers/metadata_router.py
    symbol: fastapi
    detail: python import
  - path: irides_api/routers/prism_router.py
    symbol: fastapi
    detail: python import
  - path: irides_api/services/response_service.py
    symbol: fastapi
    detail: python import
  - path: irides_api/services/response_service.py
    symbol: fastapi.responses
    detail: python import
- canonical_id: pydantic
  name: Pydantic
  category: Frameworks & Runtime
  purpose: Data validation and settings modeling
  confidence: medium
  evidence:
  - path: irides_api/main.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/connection_request.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/describe_table_request.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/instance_request.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/prism_scan_request.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/scan_request.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/schema_request.py
    symbol: pydantic
    detail: python import
  - path: irides_api/models/requests/table_request.py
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

# Technology Overview — api

## Frameworks & Runtime

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| FastAPI |  | Asynchronous Python web/API framework | high | `requirements.txt (fastapi)`, `irides_api/main.py (fastapi)`, `irides_api/main.py (fastapi.responses)`, +5 more |
| Pydantic |  | Data validation and settings modeling | medium | `irides_api/main.py (pydantic)`, `irides_api/models/requests/connection_request.py (pydantic)`, `irides_api/models/requests/describe_table_request.py (pydantic)`, +5 more |

## Infrastructure & DevOps

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Docker |  | Container packaging and runtime | high | `Dockerfile` |
| Docker Compose |  | Multi-container service orchestration | high | `docker-compose.yml` |
