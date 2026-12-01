---
managed_by: irides
generated_by: irides-prism
doc_type: database
schema_version: '1'
project: core
repository: https://github.com/GianAndreaSechi/irides.git
project_path: packages/core
mode: static
instances:
- db_type: duckdb
  confidence: medium
  evidence:
  - path: pyproject.toml
    detail: inferred from technology stack
- db_type: mongodb
  confidence: medium
  evidence:
  - path: pyproject.toml
    detail: inferred from technology stack
- db_type: mysql
  confidence: medium
  evidence:
  - path: pyproject.toml
    detail: inferred from technology stack
- db_type: postgres
  confidence: medium
  evidence:
  - path: pyproject.toml
    detail: inferred from technology stack
- db_type: redis
  host: localhost
  confidence: medium
  evidence:
  - path: .env.example
    symbol: REDIS_HOST
    detail: env template
- db_type: trino
  confidence: medium
  evidence:
  - path: pyproject.toml
    detail: inferred from technology stack
tables:
- table: job
  usage:
  - write
  confidence: medium
  evidence:
  - path: irides_core/jobs/job_store.py
    detail: embedded SQL
- table: sqlite_master
  usage:
  - read
  confidence: medium
  evidence:
  - path: irides_core/db/connectors/sqlite.py
    detail: embedded SQL
- table: nodes
  schema_name: runtime
  usage:
  - read
  confidence: medium
  evidence:
  - path: irides_core/db/connectors/trino.py
    detail: embedded SQL
- table: Name
  db_type: mongodb
  usage:
  - read
  - write
  confidence: medium
  evidence:
  - path: irides_core/db/connectors/athena.py
    symbol: Mongo collection
    detail: MongoDB collection
---

# Database Overview — core

## Database Instances

| Type | Instance / DB | Host | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| duckdb |  |  | medium | `pyproject.toml` |
| mongodb |  |  | medium | `pyproject.toml` |
| mysql |  |  | medium | `pyproject.toml` |
| postgres |  |  | medium | `pyproject.toml` |
| redis |  | `localhost` | medium | `.env.example (REDIS_HOST)` |
| trino |  |  | medium | `pyproject.toml` |

## Tables Involved

| DB Type | Instance | Schema | Table | Usage | Confidence | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
|  |  |  | `job` | write | medium | `irides_core/jobs/job_store.py` |
|  |  |  | `sqlite_master` | read | medium | `irides_core/db/connectors/sqlite.py` |
|  |  | `runtime` | `nodes` | read | medium | `irides_core/db/connectors/trino.py` |
| mongodb |  |  | `Name` | read, write | medium | `irides_core/db/connectors/athena.py (Mongo collection)` |
