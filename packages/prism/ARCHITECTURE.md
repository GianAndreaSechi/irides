# Architecture of `irides-prism`

This document is for developers reading the package for the first time: what the package does, how a run is
orchestrated, where each responsibility lives, and where to add new behaviour.

## Public API vs internals

Only two things are a public contract:

1. `irides_prism/__init__.py` — the exported names (`PrismOptions`, `PrismReport`, `run_prism`, `AiSettings`,
   `AgentSettings`, `refine_with_ai_detailed`, `run_agentic_refinement`, ...).
2. `irides_prism/models.py` and `irides_prism/ai_settings.py` — the options/report models and the settings resolvers
   (imported directly by the workers and the API/MCP request models).

Everything else (`scan/`, `llm/`, `pipeline/`, `override/`, `render/`, `cli/`) is **internal**: it can be moved or
split without a breaking change. The entry points in `pyproject.toml` (`irides-prism`, `irides.cli_plugins`,
`irides.plugins`) and the `# irides-prism: ignore-file` markers are the only other fixed points.

## Layout

```
irides_prism/
├── __init__.py          # public API only (re-exports)
├── models.py            # PrismOptions, ProjectTarget, PrismReport, ProjectPrismResult, FileWriteOutcome, ...
├── ai_settings.py       # AiSettings / AgentSettings + resolvers (CLI > PRISM_AI_*/PRISM_AGENT* > defaults)
├── security.py          # file exclusions, sensitive files, URI sanitizing, re-export of redact_secrets
├── safe_regex.py        # compat alias of irides_core.security.safe_regex
├── core_plugin.py       # irides.plugins implementation (get_plugin)
│
├── pipeline/            # how a run is orchestrated
│   ├── runner.py        # run_prism: settings, targets, per-project loop, PRs, report.ok
│   ├── llm_stages.py    # refiner then agent, inside the untrusted-.env window
│   ├── outputs.py       # render + write database.md/technology.md, export into the catalog
│   └── env_guard.py     # historical import path for irides_core.ai.env_guard
│
├── scan/                # what we read (no AI)
│   ├── layout.py        # ProjectLayoutResolver: auto | single | monorepo, .iridesignore, project markers
│   ├── context.py       # ScanContext: security-filtered, size-capped, symlink-safe, cached file access
│   └── detectors/
│       ├── database.py  # DatabaseDetector: 7-pass database/table detection + doubts
│       ├── technology.py# TechnologyDetector: rule-based, driven by catalog.yaml (composer.json + PHP `use`)
│       ├── sql.py       # SQL strings: placeholder masking, embedded SQL, tables, system catalogs, doc-example filter
│       ├── athena.py    # Athena workgroups/databases/regions/outputs
│       ├── infra.py     # irides.yaml, docker-compose, Terraform, URIs, .env templates, PHP/Doctrine DBAL config
│       ├── orm.py       # SQLAlchemy/Django/Alembic/DynamoDB/Mongo/TypeORM/JPA/Prisma/Doctrine (PHP)
│       ├── doubts.py    # doubts report builder
│       ├── buckets.py   # mutable instance/table accumulators (confidence, fixtures, dependency)
│       ├── paths.py     # path classification (fixtures, manifests) + line helpers
│       └── catalog.yaml # technology rules (line 1 carries the ignore-file marker)
│
├── llm/                 # everything that talks to the model
│   ├── refiner.py       # refine_with_ai(_detailed): single call or map-reduce
│   ├── apply.py         # apply_ai_result + verification/application helpers (shared with the agent)
│   ├── outcomes.py      # RefinementReport / AiOutcome result containers
│   ├── selection.py     # impact-based file selection, line-numbered redacted excerpts
│   ├── schema.py        # single source of truth for the AI result schema (prompt hints + agent JSON-schema)
│   ├── seed.py          # how the static documents are shown to the model (refiner bundle / agent seed)
│   ├── verification.py  # deterministic citation checks (path/line/quote/identifiers)
│   ├── agentic.py       # bounded read-only tool-calling agent on top of the doubts report
│   └── agent_tools.py   # list_files / read_file / grep, confined to ScanContext
│
├── override/            # curated user input, highest priority
│   ├── schema.py        # strict pydantic schema + limits (unknown keys are errors)
│   ├── loader.py        # safe YAML (plain data only), size cap, nesting cap, symlink refusal
│   └── apply.py         # deterministic application (remove -> set -> add), provenance "override"
│
├── render/              # deterministic output
│   ├── markdown.py      # database.md / technology.md with YAML frontmatter
│   └── writer.py        # write_managed_doc: atomic, ownership-aware (managed_by: irides)
│
├── vcs/                 # git workspaces and PR/MR providers
│   ├── git_workspace.py
│   └── pr_provider.py
│
└── cli/                 # entry points
    ├── plugin.py        # `irides prism` (irides.cli_plugins)
    └── standalone.py    # `irides-prism` binary + shared argparse builder
```

## A run, step by step

```
GitWorkspace(raw_target)                    # local dir, local git repo, or remote clone
  → ProjectLayoutResolver.resolve()         # -> list[ProjectTarget]
  → for each target:
      ScanContext(target.root_path)         # one walk: exclusions, sensitive files, symlinks, size cap
      TechnologyDetector.detect(ctx)        # -> TechnologyOverviewDoc
      DatabaseDetector.detect(ctx, tech)    # -> DatabaseOverviewDoc (+ doubts)
      run_llm_stages(...)                   # optional: refiner (--use-ai) then agent (--agentic)
      _apply_project_override(...)          # irides.prism.yaml / --override-file, applied last
      write_target_outputs(...)             # render + write, ownership-aware
      export_target_catalog(...)            # canonical JSON + Markdown/OKF
  → [--open-pr] commit, push, open/update PR
```

Invariants worth knowing:

- **Never fail because of an optional stage.** A failed AI/agent stage keeps the documents it received; an invalid
  override file keeps the generated documents and is reported in `override_applied` / `report.warnings`.
- **AI never deletes.** Removal suggestions become `ai_suggested_removal` doubts (or a confidence downgrade);
  additions without a verified citation are dropped (or kept as `ai-unverified` with `--ai-keep-unverified`).
- **The override wins over AI and the agent**, and override files are never detection evidence.
- **Output is deterministic**: without `--use-ai`/`--agentic`/override the rendered documents are byte-stable.
- **The model is untrusted**: excerpts are redacted and delimited, model regexes run only through `google-re2`
  (or plain substring), and tool output is truncated/redacted.

## Where to add things

| Task | Where |
|---|---|
| New database pattern (SQL/ORM/infra/Athena) | the matching module in `scan/detectors/` |
| New technology rule | `scan/detectors/catalog.yaml` |
| New document field | `irides_core.contracts.discovery_models` + `irides_core.contracts.exporting.prism` |
| New AI output field | `llm/schema.py` (prompt hints and agent JSON-schema are derived from it) |
| New agent tool | `llm/agent_tools.py` (`ToolSpec` + path validation) |
| New override section | `override/schema.py` + `override/apply.py` |
| New output format | `irides_core.contracts.exporting/` (+ `render/` for prism documents) |
| New CLI flag | `cli/standalone.py` (shared builder) and `ai_settings.py` if it is an AI/agent limit |

## Tests and self-scanning

- `tests/prism/` covers the detectors, the refiner/verification, the agent, the override and the CLI.
- Prism is scanned by its own detectors in the tests: rule sources and `scan/detectors/catalog.yaml` carry
  `# irides-prism: ignore-file` (first 2000 characters, as a line comment) so the self-scan reports nothing.
  Keep the marker when moving or adding rule files, and do not put it in `README.md`.
