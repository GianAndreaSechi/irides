# Irides Enrichment (`irides-enrichment`)

Satellite package for **Irides** that enriches database table metadata (`database/*`) and `database.md` overview files with base preformatters, bidirectional path-qualified wikilinks (`[[path|alias]]`), PK/FK linking, and optional AI inference & TL;DRs.

## Features

- **Base preformatter & wikilinks**: Ensures standalone Markdown files include normalized YAML frontmatter and base instance/schema wikilinks without overwriting manual governance/notes.
- **Same-instance PK/FK graph linking**: Connects explicit foreign keys and heuristic implicit foreign keys (`customer_id -> customers.id`) within each `(config, instance)` scope.
- **Opt-in AI relationship & TL;DR discovery (`--use-ai`)**: Discovers missed implicit FKs, deduces missed `database.md` ↔ catalog links, and writes concise TL;DR summaries (strictly validated against real catalog tables).
- **`database.md` catalog correlation**: Links repository `database.md` files (both Prism catalog records and standalone manifests/Markdown) to DB catalog tables and adds reverse `used_by` backlinks on those tables.
- **Dual-mode persistence**:
  - For catalog records: saves into canonical JSON (`FileMetadataStore.save_table_enrichment` / `save_prism_enrichment`) and regenerates Markdown + OKF v0.2 via `FileArtifactStore`.
  - For standalone `.md` files: inserts/updates frontmatter and idempotent `<!-- irides:enrichment:start -->` sections in-place.

## Installation

```bash
pip install irides-enrichment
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
