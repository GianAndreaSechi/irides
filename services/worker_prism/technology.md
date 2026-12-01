---
managed_by: irides
generated_by: irides-prism
doc_type: technology
schema_version: '1'
project: worker_prism
repository: https://github.com/GianAndreaSechi/irides.git
project_path: services/worker_prism
mode: static
technologies:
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

# Technology Overview — worker_prism

## Infrastructure & DevOps

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Docker |  | Container packaging and runtime | high | `Dockerfile` |
| Docker Compose |  | Multi-container service orchestration | high | `docker-compose.yml` |
