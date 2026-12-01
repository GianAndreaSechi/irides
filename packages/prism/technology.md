---
managed_by: irides
generated_by: irides-prism
doc_type: technology
schema_version: '1'
project: prism
repository: https://github.com/GianAndreaSechi/irides.git
project_path: packages/prism
mode: static
technologies:
- canonical_id: aws-s3
  name: AWS S3
  category: Cloud & Storage
  purpose: Object storage and data lake files
  confidence: medium
  evidence:
  - path: irides_prism/ai_refiner.py
    symbol: s3://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: s3://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: s3a://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: s3n://
    detail: URI reference
- canonical_id: azure-storage
  name: Azure Blob / ADLS
  category: Cloud & Storage
  purpose: Azure object and data lake storage
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: abfss://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: abfs://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: wasbs://
    detail: URI reference
- canonical_id: gcp-gcs
  name: Google Cloud Storage
  category: Cloud & Storage
  purpose: GCP object storage
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: gs://
    detail: URI reference
- canonical_id: databricks
  name: Databricks
  category: Data & Analytics
  purpose: Lakehouse analytics, jobs, and SQL platform
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: dbfs:/
    detail: URI reference
- canonical_id: snowflake
  name: Snowflake
  category: Data & Analytics
  purpose: Cloud data warehouse
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: snowflake://
    detail: URI reference
- canonical_id: mongodb
  name: MongoDB
  category: Databases & Caching
  purpose: Document NoSQL database
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: mongodb://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: mongodb+srv://
    detail: URI reference
- canonical_id: mysql
  name: MySQL / MariaDB
  category: Databases & Caching
  purpose: Relational database
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: mysql://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: mariadb://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: jdbc:mysql://
    detail: URI reference
- canonical_id: postgresql
  name: PostgreSQL
  category: Databases & Caching
  purpose: Relational database
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: postgresql://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: postgres://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: jdbc:postgresql://
    detail: URI reference
- canonical_id: redis
  name: Redis
  category: Databases & Caching
  purpose: In-memory cache, streams, and message broker
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: redis://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: rediss://
    detail: URI reference
- canonical_id: sqlite
  name: SQLite
  category: Databases & Caching
  purpose: Embedded relational database
  confidence: medium
  evidence:
  - path: irides_prism/security.py
    symbol: sqlite:///
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: sqlite:///
    detail: URI reference
- canonical_id: pydantic
  name: Pydantic
  category: Frameworks & Runtime
  purpose: Data validation and settings modeling
  confidence: medium
  evidence:
  - path: irides_prism/models.py
    symbol: pydantic
    detail: python import
- canonical_id: apache-kafka
  name: Apache Kafka
  category: Messaging & Streaming
  purpose: Distributed event streaming platform
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: kafka://
    detail: URI reference
- canonical_id: rabbitmq
  name: RabbitMQ
  category: Messaging & Streaming
  purpose: AMQP message broker
  confidence: medium
  evidence:
  - path: irides_prism/detectors/catalog.yaml
    symbol: amqp://
    detail: URI reference
  - path: irides_prism/detectors/catalog.yaml
    symbol: amqps://
    detail: URI reference
---

# Technology Overview — prism

## Cloud & Storage

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| AWS S3 |  | Object storage and data lake files | medium | `irides_prism/ai_refiner.py (s3://)`, `irides_prism/detectors/catalog.yaml (s3://)`, `irides_prism/detectors/catalog.yaml (s3a://)`, +1 more |
| Azure Blob / ADLS |  | Azure object and data lake storage | medium | `irides_prism/detectors/catalog.yaml (abfss://)`, `irides_prism/detectors/catalog.yaml (abfs://)`, `irides_prism/detectors/catalog.yaml (wasbs://)` |
| Google Cloud Storage |  | GCP object storage | medium | `irides_prism/detectors/catalog.yaml (gs://)` |

## Data & Analytics

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Databricks |  | Lakehouse analytics, jobs, and SQL platform | medium | `irides_prism/detectors/catalog.yaml (dbfs:/)` |
| Snowflake |  | Cloud data warehouse | medium | `irides_prism/detectors/catalog.yaml (snowflake://)` |

## Databases & Caching

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| MongoDB |  | Document NoSQL database | medium | `irides_prism/detectors/catalog.yaml (mongodb://)`, `irides_prism/detectors/catalog.yaml (mongodb+srv://)` |
| MySQL / MariaDB |  | Relational database | medium | `irides_prism/detectors/catalog.yaml (mysql://)`, `irides_prism/detectors/catalog.yaml (mariadb://)`, `irides_prism/detectors/catalog.yaml (jdbc:mysql://)` |
| PostgreSQL |  | Relational database | medium | `irides_prism/detectors/catalog.yaml (postgresql://)`, `irides_prism/detectors/catalog.yaml (postgres://)`, `irides_prism/detectors/catalog.yaml (jdbc:postgresql://)` |
| Redis |  | In-memory cache, streams, and message broker | medium | `irides_prism/detectors/catalog.yaml (redis://)`, `irides_prism/detectors/catalog.yaml (rediss://)` |
| SQLite |  | Embedded relational database | medium | `irides_prism/security.py (sqlite:///)`, `irides_prism/detectors/catalog.yaml (sqlite:///)` |

## Frameworks & Runtime

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Pydantic |  | Data validation and settings modeling | medium | `irides_prism/models.py (pydantic)` |

## Messaging & Streaming

| Technology | Version | Purpose | Confidence | Evidence |
| --- | --- | --- | --- | --- |
| Apache Kafka |  | Distributed event streaming platform | medium | `irides_prism/detectors/catalog.yaml (kafka://)` |
| RabbitMQ |  | AMQP message broker | medium | `irides_prism/detectors/catalog.yaml (amqp://)`, `irides_prism/detectors/catalog.yaml (amqps://)` |
