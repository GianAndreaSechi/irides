# Enrichment Worker (`services/worker_enrichment/`)

Dedicated async background worker that consumes `irides-enrichment` jobs from the `{prefix}:enrichment:queue` Redis Stream (`enrichment-workers` consumer group).

## Running

See [infra/README.md](../../infra/README.md) for the shared Redis key architecture (`{prefix}:enrichment:*`), [api/README.md](../api/README.md) for `/api/v1/enrichment/*` endpoints, and [mcp/README.md](../mcp/README.md) for MCP tools (`enqueue_enrichment`, `get_enrichment_job`, `list_enrichment_jobs`).

```bash
# Start shared Redis
docker compose -f ../../infra/docker-compose.infra.yml up -d

# Start Enrichment Worker
docker compose up -d
```

### Local Development

```bash
pip install -r requirements.txt
python -m worker_enrichment.irides_enrichment_worker.main
```
