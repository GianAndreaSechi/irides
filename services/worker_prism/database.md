---
managed_by: irides
generated_by: irides-prism
doc_type: database
schema_version: '1'
project: worker_prism
repository: https://github.com/GianAndreaSechi/irides.git
project_path: services/worker_prism
mode: static
instances:
- db_type: redis
  host: localhost
  confidence: medium
  evidence:
  - path: .env.example
    symbol: REDIS_HOST
    detail: env template
tables: []
---

# Database Overview — worker_prism

## Database Instances

| Type | Instance / DB | Host | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| redis |  | `localhost` | medium | `.env.example (REDIS_HOST)` |

## Tables Involved

_No tables detected._
