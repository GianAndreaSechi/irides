---
managed_by: irides
generated_by: irides-prism
doc_type: technology
schema_version: '1'
project: core
repository: https://github.com/GianAndreaSechi/irides.git
project_path: packages/core
mode: static
technologies:
- canonical_id: aws-s3
  name: AWS S3
  category: Cloud & Storage
  version: 1.26.0
  purpose: Object storage and data lake files
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: boto3
    detail: pyproject.toml
  - path: requirements.txt
    symbol: boto3
    detail: requirements
  - path: irides_core/db/connectors/athena.py
    symbol: boto3
    detail: python import
  - path: irides_core/db/connectors/dynamodb.py
    symbol: boto3
    detail: python import
- canonical_id: duckdb
  name: DuckDB
  category: Data & Analytics
  version: 1.1.0
  purpose: Embedded analytical SQL engine
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: duckdb
    detail: pyproject.toml
  - path: requirements.txt
    symbol: duckdb
    detail: requirements
  - path: irides_core/db/connectors/duckdb.py
    symbol: duckdb
    detail: python import
- canonical_id: trino
  name: Trino / Presto
  category: Data & Analytics
  version: 0.320.0
  purpose: Distributed SQL query engine
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: trino
    detail: pyproject.toml
  - path: requirements.txt
    symbol: trino
    detail: requirements
  - path: irides_core/db/connectors/trino.py
    symbol: trino
    detail: python import
- canonical_id: mongodb
  name: MongoDB
  category: Databases & Caching
  version: 4.0.0
  purpose: Document NoSQL database
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: pymongo
    detail: pyproject.toml
  - path: requirements.txt
    symbol: pymongo
    detail: requirements
  - path: irides_core/db/connectors/mongodb.py
    symbol: mongodb://
    detail: URI reference
- canonical_id: mysql
  name: MySQL / MariaDB
  category: Databases & Caching
  version: 8.0.0
  purpose: Relational database
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: mysql-connector-python
    detail: pyproject.toml
  - path: requirements.txt
    symbol: mysql-connector-python
    detail: requirements
- canonical_id: postgresql
  name: PostgreSQL
  category: Databases & Caching
  version: 2.9.0
  purpose: Relational database
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: psycopg2-binary
    detail: pyproject.toml
  - path: requirements.txt
    symbol: psycopg2-binary
    detail: requirements
- canonical_id: redis
  name: Redis
  category: Databases & Caching
  version: '4.0'
  purpose: In-memory cache, streams, and message broker
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: redis
    detail: pyproject.toml
  - path: requirements.txt
    symbol: redis
    detail: requirements
- canonical_id: litellm
  name: LiteLLM
  category: Frameworks & Runtime
  version: 1.0.0
  purpose: Unified multi-provider LLM client
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: litellm
    detail: pyproject.toml
  - path: requirements.txt
    symbol: litellm
    detail: requirements
  - path: irides_core/ai/ai_service.py
    symbol: litellm
    detail: python import
- canonical_id: pydantic
  name: Pydantic
  category: Frameworks & Runtime
  version: '2.0'
  purpose: Data validation and settings modeling
  confidence: high
  evidence:
  - path: pyproject.toml
    symbol: pydantic
    detail: pyproject.toml
  - path: requirements.txt
    symbol: pydantic
    detail: requirements
  - path: irides_core/contracts/discovery_models.py
    symbol: pydantic
    detail: python import
  - path: irides_core/contracts/manifest.py
    symbol: pydantic
    detail: python import
  - path: irides_core/contracts/exporting/models.py
    symbol: pydantic
    detail: python import
  - path: irides_core/db/models/column.py
    symbol: pydantic
    detail: python import
  - path: irides_core/db/models/instance.py
    symbol: pydantic
    detail: python import
  - path: irides_core/db/models/schema.py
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

# Technology Overview — core

## Cloud & Storage

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| AWS S3 | `1.26.0` | Object storage and data lake files | high | `pyproject.toml (boto3)`, `requirements.txt (boto3)`, `irides_core/db/connectors/athena.py (boto3)`, +1 more |

## Data & Analytics

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| DuckDB | `1.1.0` | Embedded analytical SQL engine | high | `pyproject.toml (duckdb)`, `requirements.txt (duckdb)`, `irides_core/db/connectors/duckdb.py (duckdb)` |
| Trino / Presto | `0.320.0` | Distributed SQL query engine | high | `pyproject.toml (trino)`, `requirements.txt (trino)`, `irides_core/db/connectors/trino.py (trino)` |

## Databases & Caching

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| MongoDB | `4.0.0` | Document NoSQL database | high | `pyproject.toml (pymongo)`, `requirements.txt (pymongo)`, `irides_core/db/connectors/mongodb.py (mongodb://)` |
| MySQL / MariaDB | `8.0.0` | Relational database | high | `pyproject.toml (mysql-connector-python)`, `requirements.txt (mysql-connector-python)` |
| PostgreSQL | `2.9.0` | Relational database | high | `pyproject.toml (psycopg2-binary)`, `requirements.txt (psycopg2-binary)` |
| Redis | `4.0` | In-memory cache, streams, and message broker | high | `pyproject.toml (redis)`, `requirements.txt (redis)` |

## Frameworks & Runtime

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| LiteLLM | `1.0.0` | Unified multi-provider LLM client | high | `pyproject.toml (litellm)`, `requirements.txt (litellm)`, `irides_core/ai/ai_service.py (litellm)` |
| Pydantic | `2.0` | Data validation and settings modeling | high | `pyproject.toml (pydantic)`, `requirements.txt (pydantic)`, `irides_core/contracts/discovery_models.py (pydantic)`, +5 more |

## Infrastructure & DevOps

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Docker |  | Container packaging and runtime | high | `Dockerfile` |
| Docker Compose |  | Multi-container service orchestration | high | `docker-compose.yml` |
