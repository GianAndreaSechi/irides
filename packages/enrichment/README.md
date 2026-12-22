# Irides Enrichment (`irides-enrichment`)

Satellite package for **Irides** that enriches database table metadata (`database/*`) and `database.md` overview files with base preformatters, bidirectional path-qualified wikilinks (`[[path|alias]]`), PK/FK linking, and optional AI inference & TL;DRs.

## Features

- **Base preformatter & wikilinks**: Ensures standalone Markdown files include normalized YAML frontmatter and base instance/schema wikilinks without overwriting manual governance/notes.
- **Same-instance PK/FK graph linking**: Connects explicit foreign keys and heuristic implicit foreign keys (`customer_id -> customers.id`) within each `(config, instance)` scope.
- **Opt-in AI relationship & TL;DR discovery (`--use-ai`)**: Discovers missed implicit FKs, deduces missed `database.md` ↔ catalog links, and writes concise TL;DR summaries (strictly validated against real catalog tables).
- **Opt-in agentic enrichment (`--agentic`)**: a bounded, read-only tool-calling agent explores the loaded catalog and the `database.md` files and proposes implicit FKs and missed `database.md` -> catalog links; every proposal is verified deterministically and carries a provenance (see below).
- **`database.md` catalog correlation**: Links repository `database.md` files (both Prism catalog records and standalone manifests/Markdown) to DB catalog tables and adds reverse `used_by` backlinks on those tables.
- **Dual-mode persistence**:
  - For catalog records: saves into canonical JSON (`FileMetadataStore.save_table_enrichment` / `save_prism_enrichment`) and regenerates Markdown + OKF v0.2 via `FileArtifactStore`.
  - For standalone `.md` files: inserts/updates frontmatter and idempotent `<!-- irides:enrichment:start -->` sections in-place.

## Installation

```bash
pip install "irides-enrichment>=0.4.0"
# Opt-in agentic mode (--agentic): google-re2 + litellm
pip install "irides-enrichment[agent]"
# Or via the unified CLI: pip install "irides-cli[all]" / "irides-cli[agent]"
# With AI support (LiteLLM):
pip install "irides-enrichment[ai]"
# Or together with Irides CLI (`irides enrich`):
pip install "irides-cli[enrichment]"
```

## Usage

```bash
# Enrich the entire Irides catalog (STORAGE_METADATA_DIR + STORAGE_EXPORT_DIR)
irides-enrichment
# or via the unified CLI:
irides enrich

# Also include standalone Markdown / database.md files
irides enrich ./examples/sqlite_demo ./services/checkout/database.md

# Enable AI implicit FK discovery + TL;DR
irides enrich --use-ai

# Dry-run preview
irides enrich --dry-run
```

## CLI Options Reference (`irides-enrichment` / `irides enrich`)

| Flag / Argument | Description |
|---|---|
| `paths` *(positional)* | Optional standalone Markdown files or directories (including `database.md` files) |
| `--metadata-dir` | Override `STORAGE_METADATA_DIR` for canonical Irides JSON catalog |
| `--export-dir` | Override `STORAGE_EXPORT_DIR` for Markdown/OKF catalog exports |
| `--config`, `--target` | Filter catalog DB tables by target config name |
| `--instance` | Filter catalog DB tables by instance name |
| `--no-database` | Skip enriching catalog/standalone DB table docs |
| `--no-database-md` | Skip enriching Prism/standalone `database.md` docs |
| `--use-ai` | Enable opt-in LLM inference for implicit PK/FKs, missed links, and TL;DR |
| `--ai-model` | Override `LITELLM_MODEL` for enrichment AI pass |
| `--agentic` / `--no-agentic` | Opt-in agent (env `ENRICH_AGENTIC`, default off; independent from `--use-ai`) |
| `--max-steps N` | Maximum agent steps (env `ENRICH_AGENT_MAX_STEPS`, default 15) |
| `--agent-timeout S` | Agent wall-clock seconds (env `ENRICH_AGENT_TIMEOUT`, default 300) |
| `--agent-max-tokens N` | Agent total token budget (env `ENRICH_AGENT_MAX_TOKENS`, default 200000) |
| `--agent-model M` | Agent model (env `LITELLM_AGENT_MODEL`, then `LITELLM_MODEL`) |
| `--ai-keep-unverified` / `--no-ai-keep-unverified` | Keep agent proposals that cannot be verified, flagged `ai-unverified` (env `ENRICH_AI_KEEP_UNVERIFIED`, default off) |
| `--dry-run` | Compute enrichment and wikilinks without modifying files |
| `--no-export-markdown` | Disable derived Markdown export updates |
| `--no-export-okf` | Disable derived OKF v0.2 export updates |
| `--no-preformat` | Export full DB table metadata instead of essential deterministic records |

## Agentic enrichment (`--agentic`, opt-in)

| Flags | What runs |
| --- | --- |
| neither | deterministic linking only (output unchanged) |
| `--use-ai` | current single-call AI (implicit FKs, missed links, TL;DR) |
| `--agentic` | only the agent, on the deterministic result |
| `--use-ai --agentic` | single-call AI first, then the agent |

**Tools** (read-only, no network, no writes, no shell): `list_tables(config?, instance?, schema?, prefix?, limit<=200)`, `get_table(config?, instance?, schema?, table)` (columns + types, primary key, explicit/implicit FKs, truncated documentation summary), `search_columns(pattern, limit<=100)` (RE2 or plain substring, never Python `re`), `read_database_md(project, start_line, end_line)` (line-numbered, max 200 lines / 20 KB) and `submit_result`. The tools work on the enrichment **inputs already loaded by the runner** (the catalog tables read from `STORAGE_METADATA_DIR` / standalone table docs, and the `database.md` documents being enriched - catalog records are rendered deterministically), so they take no path at all: nothing outside those inputs can be read, `..`/absolute names are just unknown projects/tables. Tool results and the seed are redacted (`redact_secrets`) and truncated; everything read is untrusted data (prompt injection) and the system prompt says so.

**Verification (deterministic, per proposal).**

- *Implicit FK* `a.col -> b.col`: both tables exist in the **same instance**, both columns exist, the types are compatible (number / float / string / time / bool families; unknown types only when equal), it is not a duplicate of an existing FK, and there is evidence: a naming relation (`customer_id -> customers.id`, shared key name) **or** a verified `database.md` citation (line exists and the quote is on it). Missing/mismatched columns or incompatible types are always dropped; a FK without evidence is `ai-unverified`.
- *`database.md` link*: must resolve to exactly one existing catalog table and cite a real line of that `database.md` with a verbatim quote that mentions the table; otherwise it is `ai-unverified` (a link to a non-existent table is always dropped).
- `ai-unverified` proposals are dropped unless `--ai-keep-unverified` (then kept with `confidence: low`). Verified ones get `confidence: medium`.

**Provenance and structures.** Agent-created relationships and links have `origin: ai` and an optional `provenance` (`ai-verified` / `ai-unverified`) on `WikiLink`, `InferredRelationship`, `linked_tables[]` and `used_by[]`; deterministic items carry no `provenance` key (the field is optional and omitted when unset, so existing records are unchanged). The single-call `--use-ai` results are not annotated.

**Fallback and report.** Any failure (no API key, untrusted configuration, provider error, timeout, exhausted steps/tokens) keeps the deterministic result, adds a warning to `ai_warnings` and never changes the exit code. The report gains `agent_status` (`completed`, `budget_exhausted`, `timeout`, `failed`, `skipped_no_api_key`, `skipped_untrusted_config`), `agent_steps`, `agent_tokens`, `agent_tool_calls`, `agent_error`, `agent_verified`, `agent_unverified`, `agent_dropped` and `agent_notes`; these keys are omitted when the agent is disabled. `implicit_relationships_inferred` / `catalog_links_created` include the agent's accepted items; `mode` is `ai` when the agent applied.

**Security.** The agent runs under the untrusted-`.env` guard (`irides_core.ai.env_guard`, shared with prism): LLM routing/credential variables loaded from a `.env` that lies **inside the enrichment inputs** (metadata dir, given paths) are hidden for the call, and the step is skipped (`skipped_untrusted_config`) when no trusted configuration remains. `IRIDES_LLM_API_BASE_ALLOWLIST` is honoured (a warning recommends setting it). Use a model with solid tool calling (set `LITELLM_AGENT_MODEL`); install `google-re2` (`pip install 'irides-enrichment[agent]'`) for regex support in `search_columns`. The same options exist on the job scope, the API/MCP request models and the worker (`agentic`, `agent_max_steps`, `agent_timeout`, `agent_max_tokens`, `agent_model`, `ai_keep_unverified`).

**Limits for remote callers.** The job scope / API / MCP models cap `agent_max_steps` (50), `agent_timeout` (900 s) and `agent_max_tokens` (1,000,000); the worker clamps to `IRIDES_AGENT_MAX_STEPS_CEILING`, `IRIDES_AGENT_TIMEOUT_CEILING`, `IRIDES_AGENT_MAX_TOKENS_CEILING` and honours `agent_model` / `ai_model` only if listed in `IRIDES_AGENT_MODEL_ALLOWLIST` (`job_warnings` in the result). The CLI uses the same bounds. Install the extras with `irides-enrichment[agent]` (pulls `irides-core[agent]`: litellm + google-re2).

## End-to-End Cycle (`describe` → `prism` → `enrich`)

```bash
export STORAGE_METADATA_DIR=/tmp/irides_demo/metadata
export STORAGE_EXPORT_DIR=/tmp/irides_demo/exports

python3 examples/sqlite_demo/setup_demo.py
irides -c examples/sqlite_demo/irides.yaml describe --target demo_sqlite
irides prism examples/sqlite_demo --output-dir /tmp/irides_demo/prism
irides enrich --dry-run
irides enrich
```

> **Note on report counters**: `database_md_processed` counts *write targets*, not distinct projects. When the same project is available both as a catalog record (`prism::<project>::database`, written to the metadata store) and as a standalone `database.md` file (found via the file path), both are enriched and counted, so the counter can be 2 for one project. They are separate artifacts, so this is intentional.

## Python Plugin & Library Usage

```python
from irides_core import load_plugin
from irides_enrichment import EnrichmentOptions, run_enrichment

# Direct import
report = run_enrichment(EnrichmentOptions(use_ai=False))

# Or via irides-core plugin registry (`irides.plugins`)
plugin = load_plugin("enrichment")
report = plugin.run({"use_ai": False})
```

## Async Platform Integration

For asynchronous enrichment runs triggered via REST API (`POST /api/v1/enrichment/run`) or MCP (`enqueue_enrichment`), see [services/worker_enrichment/README.md](https://github.com/GianAndreaSechi/irides/blob/main/services/worker_enrichment/README.md), [services/api/README.md](https://github.com/GianAndreaSechi/irides/blob/main/services/api/README.md), and [infra/README.md](https://github.com/GianAndreaSechi/irides/blob/main/infra/README.md).
