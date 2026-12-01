# Infra — Shared Infrastructure

Provides the shared Redis instance and Docker network (`irides-net`) used by the **API** (introspection cache + job producer), the **DB Worker** (`services/worker/`), the **Prism Worker** (`services/worker_prism/`), the **Enrichment Worker** (`services/worker_enrichment/`), and the **MCP Server**.

> ⚠️ Redis must be started **before** launching the API, Workers, or MCP services.

---

## Why a Shared Infrastructure

The API writes DB scan jobs to `{prefix}:scan:queue`, repository discovery jobs to `{prefix}:prism:queue`, and catalog/Markdown enrichment jobs to `{prefix}:enrichment:queue`, while the respective workers (`worker`, `worker_prism`, and `worker_enrichment`) read from those streams. Placing Redis and the services in a shared Docker network (`irides-net`) guarantees seamless service discovery (`REDIS_HOST=redis`) across containers.

---

## Docker Compose Setup

```bash
# From the project root
docker compose -f infra/docker-compose.infra.yml up -d
```

This starts:
- Redis container listening on port `6379`.
- Docker bridge network `irides-net`. All other component `docker-compose.yml` files declare `external: true` for this network.

To verify status:
```bash
docker compose -f infra/docker-compose.infra.yml ps
redis-cli -h localhost ping   # Returns PONG
```

---

## Redis Key Architecture & Retention

All keys are namespaced using `CACHE_KEY_PREFIX` (default: `irides`).

| Key Pattern | Redis Data Type | Purpose & Lifecycle |
|---|---|---|
| `{prefix}:{connector}_*` | String | Introspection Cache (TTL: `REDIS_TTL_SECONDS`, default 1 day) |
| `{prefix}:scan:queue` | Stream | Job Queue (consumed by `scan-workers` consumer group) |
| `{prefix}:scan:job:{id}` | Hash | Scan Job Metadata (TTL: `SCAN_RESULTS_TTL_SECONDS`, default 7 days) |
| `{prefix}:scan:results:{id}` | List | Scanned `TableDescription` Payloads (TTL: `SCAN_RESULTS_TTL_SECONDS`, default 7 days) |
| `{prefix}:scan:jobs` | Sorted Set | DB Scan Job Index ordered by creation timestamp (auto-pruned via `zremrangebyscore`) |
| `{prefix}:prism:queue` | Stream | Prism Repo Discovery Queue (consumed by `prism-workers` consumer group) |
| `{prefix}:prism:job:{id}` | Hash | Prism Job Metadata (TTL: `SCAN_RESULTS_TTL_SECONDS`, default 7 days) |
| `{prefix}:prism:results:{id}` | List | Prism Repository Discovery Payloads (TTL: `SCAN_RESULTS_TTL_SECONDS`, default 7 days) |
| `{prefix}:prism:jobs` | Sorted Set | Prism Job Index ordered by creation timestamp (auto-pruned via `zremrangebyscore`) |
| `{prefix}:enrichment:queue` | Stream | Enrichment Job Queue (consumed by `enrichment-workers` consumer group) |
| `{prefix}:enrichment:job:{id}` | Hash | Enrichment Job Metadata (TTL: `SCAN_RESULTS_TTL_SECONDS`, default 7 days) |
| `{prefix}:enrichment:results:{id}` | List | Enrichment Report Payloads (TTL: `SCAN_RESULTS_TTL_SECONDS`, default 7 days) |
| `{prefix}:enrichment:jobs` | Sorted Set | Enrichment Job Index ordered by creation timestamp (auto-pruned via `zremrangebyscore`) |

