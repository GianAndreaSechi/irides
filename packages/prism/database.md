---
managed_by: irides
generated_by: irides-prism
doc_type: database
schema_version: '1'
project: prism
repository: https://github.com/GianAndreaSechi/irides.git
project_path: packages/prism
mode: static
instances:
- db_type: mongodb
  confidence: low
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    detail: inferred from technology stack
- db_type: mysql
  confidence: low
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    detail: inferred from technology stack
- db_type: postgres
  confidence: low
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    detail: inferred from technology stack
- db_type: redis
  confidence: low
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    detail: inferred from technology stack
- db_type: snowflake
  confidence: low
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    detail: inferred from technology stack
- db_type: sqlite
  instance: ':memory:'
  confidence: high
  evidence:
  - path: irides_prism/security.py
    detail: connection URI
  - path: irides_prism/detectors/catalog.yaml
    detail: connection URI
tables: []
---

# Database Overview — prism

## Database Instances

| Type | Instance / DB | Host | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| mongodb |  |  | low | `irides_prism/detectors/catalog.yaml` |
| mysql |  |  | low | `irides_prism/detectors/catalog.yaml` |
| postgres |  |  | low | `irides_prism/detectors/catalog.yaml` |
| redis |  |  | low | `irides_prism/detectors/catalog.yaml` |
| snowflake |  |  | low | `irides_prism/detectors/catalog.yaml` |
| sqlite | `:memory:` |  | high | `irides_prism/security.py`, `irides_prism/detectors/catalog.yaml` |

## Tables Involved

_No tables detected._
