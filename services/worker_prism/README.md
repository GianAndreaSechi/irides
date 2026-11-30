# Prism Worker (`services/worker_prism/`)

Dedicated async background worker that consumes `irides-prism` multi-repository discovery jobs from the `{prefix}:prism:queue` Redis Stream (`prism-workers` consumer group).

## Security Isolation

Unlike `services/worker/` (which holds database credentials to execute `describe` introspection), `services/worker_prism/` only requires `git`, `irides-prism`, optional `LITELLM_*` keys, and Git hosting tokens (`GITHUB_TOKEN` / `GITLAB_TOKEN` / `IRIDES_GIT_TOKEN`).

## Central Vault Output

By default, results are written into `STORAGE_PRISM_DIR` (`storage/prism` locally, `/app/storage/prism` in Docker) nested by project/repository so they sit alongside `irides describe` exports (`STORAGE_EXPORT_DIR=storage/exports` or `irides/database`).

## Running

See [infra/README.md](../../infra/README.md) for the shared Redis key architecture (`{prefix}:prism:*`), [api/README.md](../api/README.md) for `/api/v1/prism/*` endpoints, and [mcp/README.md](../mcp/README.md) for MCP tools (`enqueue_prism_scan`, `get_prism_job`, `list_prism_jobs`).

```bash
# Start shared Redis
docker compose -f ../../infra/docker-compose.infra.yml up -d

# Start Prism Worker
docker compose up -d
```

### Local Development

```bash
pip install -r requirements.txt
python -m worker_prism.irides_prism_worker.main
```
