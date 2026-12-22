# Changelog

## 0.4.1 — 2026-12-22

Packages: `irides-prism` 0.4.1 (`irides-core`, `irides-cli`, and `irides-enrichment` remain at 0.4.0).

### Security (prism)

- Fixed: Prisma and JPA scanners were quadratic on hostile files (repeated `model a {` / `@Table(` without a closing token: 512KB took minutes). `model` blocks and `@Table(name=...)` are now matched with bounded regexes (model body max 20000 chars, `@Table` arguments max 500 chars; `datamodel`-like words no longer start a Prisma model, `catalogname=` no longer counts as `name=`).
- Fixed: JS/TS identifier regexes (Mongoose, Knex, Drizzle, Sequelize receivers) are left-anchored (`(?<![\w$])`), removing a slow path on dense identifier input.
- Fixed: JS/TS import detection in the technology scan captures at most 200 non-whitespace characters per specifier; evidence `symbol` of Python/JS/PHP imports is redacted and capped at 120 characters.

### prism: JS/TS detection (#44, in progress)

- Added: `.mjs`, `.cjs`, `.mts` and `.cts` files are scanned like `.js`/`.ts` (database detection, Athena, AI file selection).
- Added: TypeORM — `@Entity` with the `schema` option, table names derived from the class name (`UserProfile` →
  `user_profile`, only when the class directly follows the decorator) and `new EntitySchema({...})`. `@Entity(...)`
  arguments are read quote- and paren-aware (`@Entity({ comment: "a)b", name: "orders" })`).
- Added: Sequelize — `.define()`, `Model.init()` (table name from `tableName`, `modelName` or the class name; `underscored`
  and `freezeTableName` honoured; Sequelize-like pluralisation, e.g. `Address` → `Addresses`, `Person` → `People`,
  already-plural names unchanged), the `@Table` decorator (needs a sequelize / sequelize-typescript import) and
  `queryInterface.createTable|dropTable|renameTable` migrations.
- Added: Objection — `static tableName = "..."` and `static get tableName()`, only in files that import `objection` or
  whose class extends a `*Model`; names containing `-` are ignored.
- Added: Knex — `knex("t")` (also receivers assigned from `knex(` / `require("knex")(`), `.from|into|table|join|leftJoin|
  rightJoin|innerJoin|fullOuterJoin("t")` clauses, `.withSchema("s")` and `knex.schema.createTable|createTableIfNotExists|
  dropTable|dropTableIfExists|renameTable|alterTable|table` migrations; only in files that mention knex (`Array.join`,
  `Array.from`, `Buffer.from` and RxJS `.from()` are not tables).
- Added: Drizzle — `pgTable` / `mysqlTable` / `sqliteTable` (database type set accordingly) and `pgSchema("s")` /
  `mysqlSchema("s")` `.table("t")` with the schema name.
- Added: Mongoose — `model("Name", schema, "coll")`, `new Schema({...}, { collection })`, NestJS `@Schema({ collection })`
  (high, database type `mongodb`) and `model("Name", schema)` with Mongoose's default collection name (medium); only in
  files that mention mongoose.
- Fixed: Sequelize `@Table(...)` arguments are read quote- and paren-aware; Objection no longer treats a plain class after
  a `*Model` class as a model, and its `*Model` heuristic is skipped in Sequelize files; the TypeORM class-binding budget
  scales with file size (large generated entity files are bound completely); more irregular plurals (`datum`, `matrix`,
  `index`, `vertex`, `tomato`, `potato`, `hero`, `leaf`, `knife`, `life`, `wife`, `half`).
- Fixed: a table found with an explicit database type (Drizzle `pgTable`, Mongoose) and again without one (embedded SQL,
  Knex) is reported once after the default database type is inferred (evidence, usage and confidence are merged); two
  different explicit types (e.g. postgres and mysql) still give two rows.
- Fixed: commented-out ORM code (`// pgTable('x')`, `/* knex('x') */`, JSDoc examples) no longer yields phantom tables.
  JS/TS comments are masked (string-, template- and regex-aware, offsets and line numbers unchanged) for all ORM
  scanners; embedded SQL detection still reads the raw text.
- Changed: a commented-out TypeORM `@Entity(...)` no longer yields a table (behaviour change vs 0.4.0).
- Fixed: Mongoose `model("User", new Schema({...}, { collection: "custom_users" }))` reports only `custom_users`
  (no derived `users`); an inline schema without a `collection` option still uses the default name.
- Fixed: Knex clauses are not read on `path`, `posix`, `win32`, `url`, `_`, `lodash`, `Array`, `Buffer`, `Observable`,
  `Promise`, `Object` and `String` receivers (`path.join("users", "avatar")` is not a table).
- Fixed: Mongoose default collection names follow `mongoose-legacy-pluralize` (lower-cased name, exact-match uncountables,
  first matching rule): `Person` → `people`, `Human` → `humans`, `Status` → `status`, `UserInfo` → `userinfos`,
  `Datum` → `data`. Sequelize pluralisation is unchanged.
- Added: technology catalog entries `typeorm`, `sequelize`, `objection`, `knex`, `drizzle-orm`, `mongoose` and `nestjs`
  (framework entries, no database-type mapping; `mongoose` still maps to `mongodb` as before). New catalog key
  `js_imports` matches JS/TS imports only, so `require('pg')`, `mysql2`, `mongodb`, `ioredis`/`redis` and
  `better-sqlite3`/`sqlite3` are detected through imports without changing Python/PHP results (Python `import sqlite3`
  is stdlib and `import redis` is not a JS signal). Golden baseline change: the JS golden project now also lists the
  `mongoose` technology.
- Added: `orm_no_tables` doubt for JS/TS projects (package.json or JS/TS sources) with a detected TypeORM, Sequelize,
  Objection, Knex, Drizzle or Mongoose and no table found (not Prisma: `schema.prisma` always yields tables). Subject =
  sorted technology ids, up to 3 evidence items. A PHP + JS project gets one doubt per ecosystem; AI refinement prunes
  them as before (kind-based). No `js_no_connection` doubt. `objection` and `drizzle` were added to the AI file-selection
  library hints.
- Tests: acceptance test for the issue #44 synthetic project (11 tables with expected database type, schema and usage;
  `typeorm`, `sequelize`, `knex`, `drizzle-orm`, `prisma`, `postgresql`, `mongodb` technologies), `test_js_doubts.py`,
  and a check that copies under `tests/` / `examples/` stay low-confidence `from_fixtures` tables.
- Internal: `LineIndex` is built once per PHP file; the Java JPA scan is a scanner function like the other languages.
- Changed: `*.test.*` / `*.spec.*` JS/TS module files (`.mjs/.cjs/.mts/.cts` included) are treated as fixtures
  (lower confidence, `from_fixtures`).
- Changed: TypeORM evidence in `database.md` now includes the source line (`path:line (@Entity)`).
- Internal: `scan/detectors/orm.py` is split into the `scan/detectors/orm/` package (`python`, `js`, `php`, `java`,
  `prisma`); public imports (`irides_prism.scan.detectors.orm`) are unchanged. `LineIndex` (lazy line lookup) moved to
  `scan/detectors/paths.py`.

### prism: standalone binary

- Fixed: the `irides-prism` standalone binary no longer requires `irides-cli`. The `irides_cli` import in
  `irides_prism.cli.plugin` is deferred to `register_cli`, so `irides-prism --help` and scans work with only
  `irides-core` + `irides-prism` installed (fixes #45, PR #46).
- CI: new step installs only the built core + prism wheels in a separate virtualenv, asserts `irides_cli` is not
  importable, and runs `irides-prism --help` and a fixture scan. Tests cover `--help` and a scan with `irides_cli` blocked.

## 0.4.0 — 2026-12-19

Packages: `irides-core` 0.4.0, `irides-cli` 0.4.0, `irides-prism` 0.4.0, `irides-enrichment` 0.4.0 (inter-package pins are `>=0.4.0`).

### prism/core: PR branch safety, env keys & 0.4.0 packaging

- `irides-prism --open-pr`: `validate_pr_branch` now rejects protected branch names (`main`, `master`, `develop`,
  `trunk`, `production`, `prod`, `HEAD`), branches equal to the resolved base branch, and malformed/flag-like ref
  names (also validated via `git check-ref-format --branch` and during `--dry-run`). Pushes now use explicit
  `--force-with-lease=refs/heads/<branch>:<expected_remote>` (after fetching the remote PR ref in shallow clones)
  instead of unconditional `git push -f`.
- Registered `IRIDES_ENRICH_BATCH_CHARS`, `IRIDES_ENRICH_BATCH_TABLES`, and `IRIDES_ENRICH_MAX_BATCHES` in
  `irides_core.config.SUPPORTED_ENV_KEYS`.
- Bumped `irides-core`, `irides-cli`, `irides-prism`, and `irides-enrichment` to `0.4.0` with inter-package pins
  tightened to `>=0.4.0`.
- Tests requiring optional extras (`google-re2`, `redis`) now skip cleanly when those extras are not installed.

### core/enrichment/services: internal modularization & canonical imports

- Extracted AI linker batching and cross-instance FK inference from `irides_enrichment.db_linker` into
  `irides_enrichment.db_linker_ai` (public imports unchanged).
- Extracted target configuration persistence, `.env` mutation, and secret masking from
  `irides_core.config.configurations` into `irides_core.config.target_writer` (public imports unchanged).
- Deduplicated `JobStore`, `PrismJobStore`, and `EnrichmentJobStore` onto a shared generic
  `irides_core.jobs.base_stream_store.BaseStreamJobStore`.
- Made `services/api/irides_api/main.py` singletons (`CacheManager`, `JobStore`, services) lazily initialized on first
  request instead of connecting to Redis at module import time, and switched worker `@dataclass` settings to
  `default_factory` so env vars are read at instantiation time.
- Migrated all internal monorepo imports across `services/*`, `packages/*`, and `tests/*` from the legacy
  `core.db_connector.*` namespace to canonical `irides_core.*` modules while keeping the `core.db_connector`
  backward-compatibility shim intact for external callers.
- Pruned `php_no_connection` / `orm_no_tables` doubts in `irides_prism.llm.apply` once AI refinement adds an instance
  or table; renamed `services/mcp/irides_mcp/tools/healthz_tools.py`; updated all 4 `pyproject.toml` files to SPDX
  `license = "Apache-2.0"` (`setuptools>=77.0`), eliminating all build deprecation warnings.

### enrichment: batched db_linker AI pass and cross-instance FK hypotheses

- `irides enrich --use-ai` DB linker pass now splits each instance's tables into token-bounded batches instead of
  sending the whole instance in one prompt (which failed for large catalogs such as `AwsDataCatalog` with
  `the prompt is N tokens; the context window is M`). New env knobs: `IRIDES_ENRICH_BATCH_CHARS` (default 160000),
  `IRIDES_ENRICH_BATCH_TABLES` (default 120), `IRIDES_ENRICH_MAX_BATCHES` (default 40; instances needing more
  batches are skipped with a warning). Each batch also receives a compact index (`other_tables`: schema, table,
  primary key) of the remaining tables of the instance so cross-schema/cross-batch FKs can still be proposed and
  validated; per-batch failures are isolated and merged results are deduplicated.
- New opt-in AI cross-instance FK pass within the same configuration: proposes implicit relationships between
  different instances, validated on existing tables/columns, compatible type family and a naming relation; recorded
  with `provenance: ai-unverified`. Batches and errors are reported as warnings.
- Tests: `tests/enrichment/test_db_linker.py` covers batching budgets, cross-batch targets, isolated batch
  failures, `IRIDES_ENRICH_MAX_BATCHES` skip, single-batch behaviour and the cross-instance pass.

### cli/core: describe --continue-on-error

- New `irides describe --continue-on-error` flag (env `IRIDES_DESCRIBE_CONTINUE_ON_ERROR=true|1|yes`, registered in
  `SUPPORTED_ENV_KEYS`): errors no longer abort the run. `Catalog.iter_describe(fail_fast=False)` isolates errors
  per config, instance (catalog), schema and table, so a failing catalog does not skip the other catalogs of the same target.
- The CLI prints `irides: describe errors: N` plus up to 20 errors to stderr (one line each, truncated to 300 chars, then `... and K more`). Exit code: `1` if no table was described
  and there were errors, otherwise `0`, or `3` with `--fail-on-ai-error` when AI generation failed (takes precedence).
  Without the flag nothing changes (abort on first error, exit `1`).
- Error strings in the describe summary/outcomes and the CLI's top-level error message are passed through `redact_secrets`;
  driver/connector log lines (loguru) may still contain raw connection details.
- Fix: with `--instance` and no `--target`, an unreachable target is reported as an error instead of crashing.
- Worker (`services/worker`, already `fail_fast=False`): `list_schemas`/`list_tables` failures are now isolated per
  instance/schema; error strings are scoped `cfg/inst[/schema[/table]]: ...` and redacted.

### core: Athena describe_table honours the data catalog

- `describe_table` now uses Athena `GetTableMetadata` with `CatalogName=<instance>`, fixing
  `EntityNotFoundException` for tables in non-default/federated catalogs (e.g. `MyFederatedCatalog`).
- Required IAM permission is now `athena:GetTableMetadata` (`glue:GetTable` is still needed by Athena
  itself for `AwsDataCatalog`). The Glue client is no longer created.

### prism: package layout reorganized (internal paths changed)

- The modules are now grouped by purpose instead of being flat. **The public API is unchanged**
  (`irides_prism/__init__.py`, `models.py`, `ai_settings.py`), but internal import paths moved:
  - `detectors/*` → `scan/detectors/*` (renamed: `database_detector`→`database`, `technology_detector`→`technology`,
    `sql_extractor`→`sql`, `athena_detector`→`athena`, `infra_scanners`→`infra`, `orm_scanners`→`orm`);
    `detectors/base.py` → `scan/context.py`; `layout.py` → `scan/layout.py`.
  - `ai_refiner.py` → `llm/refiner.py` + `llm/apply.py` + `llm/outcomes.py`; `ai_selection.py` → `llm/selection.py`;
    `ai_schema.py` → `llm/schema.py`; `ai_seed.py` → `llm/seed.py`; `verification.py` → `llm/verification.py`;
    `agentic.py` → `llm/agentic.py`; `agent_tools.py` → `llm/agent_tools.py`.
  - `override.py` → `override/{schema,loader,apply}.py` (same public names re-exported by `irides_prism.override`).
  - `renderer.py` → `render/markdown.py`; `writer.py` → `render/writer.py`.
  - `runner.py` → `pipeline/runner.py`; `_llm_stages.py` → `pipeline/llm_stages.py`; `_outputs.py` →
    `pipeline/outputs.py`; `_env_guard.py` → `pipeline/env_guard.py`.
  - `plugin.py` → `core_plugin.py`; `cli_plugin.py` → `cli/plugin.py`; `cli_standalone.py` → `cli/standalone.py`.
- Entry points updated accordingly (`irides-prism`, `irides.cli_plugins`, `irides.plugins`): **reinstall the package**
  (entry points are frozen at install time). `pyproject.toml` package-data now points to `scan/detectors/*.yaml`.
- `packages/prism/ARCHITECTURE.md` documents the new layout and the pipeline for newcomers.

### prism: PHP support (Doctrine, Athena, DBAL config)

- New `scan/detectors/orm.py::scan_php_code`: Doctrine entities with an explicit table name, both attribute
  (`#[ORM\Table(name: "...")]`) and annotation (`@ORM\Table(name="...")`) syntax, reported as `read`/`write`
  with `provenance: rule`; SQL strings embedded in `.php` code go through the same extraction as py/js/java.
- `.php` is now scanned for Athena (`ATHENA_SUFFIXES`, `new AthenaClient`, `startQueryExecution`, `use Aws\Athena\`)
  and PHP config arrays (`=>`) are accepted by the workgroup/database/region/output regexes.
- New `scan/detectors/infra.py::scan_php_config`: Doctrine DBAL / PHP config arrays (`driver`, `dbname`, `host`,
  `port`) produce an instance (`pdo_mysql` → mysql, `pdo_pgsql` → postgres, ...). Only configuration paths are read
  (`config/`, `*config*`, `*doctrine*`, `*database*`, ...): application PHP code is not used for config.
- `composer.json` manifests are parsed (`require` / `require-dev`) and PHP `use` imports are matched against the
  technology catalog; new catalog entries `doctrine` and `aws-sdk-php`.
- `.php` is included in the AI file selection (`llm/selection.py`), so `--use-ai`/`--agentic` can read PHP code;
  `doctrine`/`pdo_*`/`mysqli` and Doctrine annotations are recognised as DB signals.
- SQL-looking strings inside documentation examples (`example: '...'`, Swagger/OpenAPI arrays, `description:`,
  "e.g.") are no longer reported as tables (a common source of phantom tables in PHP/OpenAPI code).

### prism: subproject discovery (Dockerfile markers, container hoisting, configurable depth)

- `Dockerfile.*` and `*.Dockerfile` (e.g. `api.Dockerfile`) now count as project markers, like a plain `Dockerfile`.
- Container hoisting: a marker found inside a container folder (`src`, `app`, `docker`, `deploy`, `deployment`) makes its
  parent the project root, also across the depth boundary; `src/` and `docker/` of the same project collapse into one target.
- New `--max-depth` (CLI), `PrismOptions.max_depth` and a `max_depth` field in the API/MCP prism scan requests and the
  prism job scope. Range 1-8. **Behavioural change: the default goes from 3 to 5.**
- Code-looking folders skipped by the depth limit are reported as run warnings
  (`Subproject discovery skipped '<dir>': depth limit N reached (raise --max-depth or pass --project-dir)`); the list is
  capped and ends with a summary line.
- In `auto` mode a repository root that has a marker is still a single project (no discovery, no warnings): use
  `--mode monorepo` to discover subprojects.

### prism: PHP static detection extended (connections, SQL literals, Laravel)

- Instances: the Laravel driver names (`mysql`, `mariadb`, `sqlite`, `pgsql`/`postgres`) are mapped; every `driver`
  block of a config file is read (not only the first); `dbname` or `database` is accepted; values can be literals,
  `getenv('X')` (keeps the variable name), `env('X', 'default')` (uses the default) or bare
  `database_path()`/`storage_path()`; capped at 200 matches per file, with incremental line numbers. Laravel `.env`
  templates (`DB_CONNECTION`, `DB_HOST`, `DB_PORT`, `DB_DATABASE`) are read from `.env.example`/`.sample`/`.template`/`.dist`
  (`.env` itself stays excluded as sensitive).
- New `scan_php_connections`: PDO DSNs (`mysql`, `pgsql`, `sqlite`, `sqlsrv`, `dblib`, `oci`) and
  `mysqli_connect(...)` / `new mysqli(...)`, run on every `.php` file; credentials are never captured. Every `.php`
  file now also goes through the connection-URI and Athena env scanners; DBAL config arrays are still read only from
  configuration paths.
- SQL: new `php_normalize_sql_literals` (PHP only, linear, line numbers preserved) handles multi-line string literals,
  heredoc/nowdoc and `.` concatenation (also across lines); `$var` / `{$obj->prop}` interpolation becomes a placeholder,
  so these queries are reported as dynamic tables instead of being dropped. Doctrine DQL namespaced targets
  (`FROM App\Entity\X`) no longer produce a phantom table. The documentation-example filter also applies to normalized
  PHP literals.
- Laravel / Eloquent / Doctrine tables: `DB::table('x')`, `DB::connection(...)->table('x')`,
  `Schema::create|table|drop|dropIfExists|rename('x')` (usage `ddl`), Eloquent `protected $table = 'x'` (high confidence
  in model classes), query-builder `->from/->join/->leftJoin/->table('x')` only when the file has a query-builder
  signal, and `#[Table(name: ...)]` without the `ORM\` prefix.
- Technology catalog: composer platform packages (`ext-pdo_mysql`, `ext-mysqli`, `ext-mysqlnd`, `ext-pdo_pgsql`,
  `ext-pgsql`, `ext-pdo_sqlite`, `ext-sqlite3`, `ext-redis`, `ext-mongodb`) and `predis/predis`, `mongodb/mongodb`,
  `doctrine/mongodb-odm` are mapped to the existing DB technologies (so they give a fallback "inferred from technology
  stack" instance); new framework entries `laravel` and `symfony`.
- New doubts: `php_no_connection` (a PHP project with no instance) and `orm_no_tables` (Doctrine/Laravel detected but
  no table).
- Known limitations: `$sql .= ...` across statements and Doctrine XML/YAML mappings are not parsed.
- Tests: new `tests/prism/test_php_instances.py`, `test_php_sql.py`, `test_php_doubts.py`; `test_layout.py` extended.

### core: new `DoubtKind` values (release together with prism)

- `DoubtKind` gains `php_no_connection` and `orm_no_tables`. **Breaking for mixed versions**: older `irides-core`
  versions reject these kinds in validation. Release `irides-core` and `irides-prism` together and raise the
  `irides-core` pin of `irides-prism` at release time (raised to `>=0.4.0` in 0.4.0).

### prism: override file hardening

- An override file that is nested too deeply is now refused with an `OverrideError`
  (`MAX_NESTING_DEPTH = 20`) instead of raising `RecursionError` from the YAML loader or the schema validation.
  An invalid file keeps failing soft: the generated documents are kept and the error is reported in
  `override_applied` / the run warnings.
- `MAX_NESTING_DEPTH` is exported from `irides_prism.override`.

## 0.3.0 — 2026-12-15

Packages: `irides-core` 0.3.0, `irides-cli` 0.3.0, `irides-prism` 0.3.0, `irides-enrichment` 0.3.0 (inter-package pins are `>=0.3.0`).

### Breaking / behavioural changes (read first)

- `irides describe --generate-ai-docs` exits with code **3** on AI failures **only** with `--fail-on-ai-error` (or `IRIDES_FAIL_ON_AI_ERROR`); default exit code is unchanged (0). The failure summary goes to **stderr**; **stdout stays clean JSON** (LiteLLM banners/debug output are suppressed or redirected to stderr).
- `ai_generation_status` may now be `stale`; tables stored as `failed`/`stale` are regenerated by `--generate-ai-docs --only-if-changed`. The AI status fields are system-managed (not shown under `## Governance`, cannot be changed by `metadata update`). Note: the in-memory result printed on stdout uses `reused` for tables whose stored AI documentation was carried forward; the persisted record keeps its previous status (`generated`/`failed`/`stale`).
- prism `database.md`/`technology.md` JSON gains optional fields (`doubts`, `dependency_only`, `from_fixtures`, `dynamic`, `provenance`, ...); `DoubtEntry` has new kinds (`ai_unverified`, `ai_suggested_removal`, ...). Static output of repositories without the new patterns is unchanged; False/unset flags are omitted.
- A DB type found only in a dependency manifest is no longer propagated to untyped tables; system catalogs (`information_schema`, `pg_catalog`, `sys`, ...) are filtered from tables; evidence under tests/fixtures is capped at `low` confidence.
- AI additions without a valid citation (`path`, `line`, `quote`) are no longer accepted; technology additions need both `canonical_id` and `name` in the cited window. AI removals **never delete**: they become `ai_suggested_removal` doubts (or a confidence downgrade).
- LLM settings (`LITELLM_*`, `*_API_BASE`, `*_API_KEY`, `*_TOKEN`, provider/cloud variables, proxies, CA bundles, ...) coming only from a `.env` **inside the scanned tree** are ignored during the AI/agent call (warning lists names; step `skipped_untrusted_config` when nothing trusted remains). Use the process environment or `-e/--env-file`.
- Source files whose name contains `credentials` (and other sensitive files, see Security) are no longer scanned.
- A blocked `LITELLM_API_BASE` (allowlist) now yields agent status `skipped_untrusted_config` instead of `failed`.
- `--agentic` without `IRIDES_LLM_API_BASE_ALLOWLIST` adds a warning. Remote callers (API/MCP/jobs) have capped agent/AI options; remote model overrides are ignored unless allowlisted.
- Custom `BaseMetadataStore` subclasses with the 0.2.0 `save_table_metadata` signature keep working (they just don't persist the AI status).
- `irides-cli[all]` now pulls `irides-prism[all]`; `irides_prism.safe_regex` is an alias of `irides_core.security.safe_regex`; private detector aliases (`DatabaseDetector._scan_*`, `_build_doubts`) were removed.

### describe: AI generation failures are no longer silent

- Final stderr summary (`AI generated: G, reused: R, failed: F / M tables`, up to 10 failed `config/instance/schema.table: error` lines).
- `--fail-on-ai-error` / `IRIDES_FAIL_ON_AI_ERROR=true|1|yes`: everything is still saved/exported/printed, then exit code 3 if any table failed.
- `FileMetadataStore.save_table_metadata` persists optional `ai_generation_status` (`generated` | `failed` | `stale`) and `ai_generation_error`. Saving a table without AI after a schema change keeps the previous `ai_documentation` but flips `generated` to `stale`. Existing files without these keys keep working.
- System metadata keys are centralised in `irides_core/contracts/metadata_keys.py`; `IRIDES_FAIL_ON_AI_ERROR` is a supported key for `irides config set-env` / `list-env`.

### prism: deterministic detection and doubts report

- **Athena**: `boto3.client("athena")`, `awswrangler`, `start_query_execution`, `WorkGroup=`, `QueryExecutionContext`, `OutputLocation` (reduced to `s3://bucket/`), `ATHENA_*` and Terraform `aws_athena_*` produce an `athena` instance (workgroup, region, databases in evidence); `technology.md` detects `aws-athena` (new optional `code_patterns` in `catalog.yaml`, plus `awswrangler`).
- **Fixtures**: evidence under `tests/`, `fixtures/`, `examples/`, `testdata/`, `test_*.py`, `conftest.py`, ... is `low` confidence; new `DatabaseTableEntry.from_fixtures`.
- **Dependency-only** instances (manifests / technology stack only) are flagged `dependency_only` (low confidence).
- **Dynamic tables** (`{x}`, `${x}`, `%s`, `{{ x }}`, concatenations) are kept literally with `dynamic: true`; embedded SQL detection handles triple-quoted strings, requires a plausible statement shape and is linear-time.
- **System catalogs** are filtered; **doubts report**: `DatabaseOverviewDoc.doubts` (`DoubtEntry{kind, subject, reason, evidence, resolved?, resolution?}`) and a `Doubts / to verify` section in `database.md` (omitted when empty).
- Detectors module cleanup (no behaviour change): `detectors/buckets.py`, public shared helpers, callback Protocols in `detectors/base.py`.

### prism: AI context controls, verification and provenance

- `--use-ai` context controls: `--ai-max-chars` / `--ai-max-files` / `--ai-file-chars` / `--ai-max-tokens` / `--ai-temperature` (env `PRISM_AI_*`, `LITELLM_MAX_TOKENS`); files chosen by impact and sent as line-numbered, redacted windows. `--ai-strategy map-reduce` (`--ai-max-calls`) with per-module extraction + merge; failures are recorded in `ai_notes` and the static document is kept.
- **Verification** (`irides_prism/verification.py`): every AI addition must cite `path`, `line`, `quote`; path confinement, quote within ±2 lines and every claimed identifier (word boundaries) in that window are checked deterministically. Unverified additions are dropped, or kept with `--ai-keep-unverified` as `ai-unverified` (low confidence + `ai_unverified` doubt; unsafe for untrusted repositories).
- **Provenance**: optional `provenance` (`rule` | `ai-verified` | `ai-unverified` | `override`) on instances, tables and technologies (omitted when `rule`); `ProjectPrismResult` gains `ai_verified`, `ai_unverified`, `ai_dropped`, `ai_removed`, `ai_notes`. Markdown marks AI entries; summaries are `(AI)`-prefixed, redacted and capped.
- Prompt-injection hardening (unique excerpt delimiters), response size cap (256 KB), list/string caps; all Markdown cells are escaped.

### prism and enrichment: opt-in agentic mode (`--agentic`)

- New `irides_core.ai.agent` (`run_agent`, `ToolSpec`, `AgentBudget`, `AgentResult`): a LiteLLM tool-calling loop with budgets (steps, tokens, wall clock, per-call timeout, tool output size) that **never raises** (statuses `completed`, `budget_exhausted`, `timeout`, `failed`, `skipped_no_api_key`, `skipped_untrusted_config`). Default **off**, independent from `--use-ai`. Model: `--agent-model` > `LITELLM_AGENT_MODEL` > `LITELLM_MODEL`.
- `irides prism --agentic` (`PRISM_AGENTIC`; `--max-steps` 15, `--agent-timeout` 300 s, `--agent-max-tokens` 200000): read-only `list_files`, `read_file`, `grep`, `submit_result`, confined to the scanner's file list; seeded with the doubts report; output goes through the same citation verification; resolved doubts are marked `resolved`; `suggested_rules` are validated and reported only.
- `irides enrich --agentic` (`ENRICH_AGENTIC`, `ENRICH_AGENT_*`, `--ai-keep-unverified`): read-only `list_tables`, `get_table`, `search_columns`, `read_database_md` over already loaded inputs; proposed implicit FKs and `database.md` -> catalog links are verified deterministically; `provenance` (`ai-verified` / `ai-unverified`) on links/FKs.
- Any agent failure keeps the deterministic result, adds a warning and **never changes the exit code**. Reports gain `agent_status`, `agent_steps`, `agent_tokens`, `agent_tool_calls`, `agent_error` (+ `agent_verified/unverified/dropped/notes`, `suggested_rules`), omitted when the agent is off; output is byte-identical without `--agentic`.
- Shared in `irides_core`: `PrismAiOptionsMixin`, `EnrichmentAgentOptionsMixin`, `ai.env_guard`, `ai.agent_settings`; `run_agent` / `run_agentic_refinement` / `run_enrichment` accept an injectable `completion_fn`.
- Use models with solid tool calling (e.g. haiku/sonnet); not suitable for small local models.

### prism: override file (`irides.prism.yaml`)

- Curated overrides with the highest priority: `irides.prism.yaml|.yml` at each project root or `--override-file PATH` (CLI only, never via job scope/API/MCP). Applied after static scan, AI and agent. Sections `database.instances|tables.{add,remove,set}` (globs for `remove`/`set`), `database.doubts.resolve`, `database.summary`, `technology.{summary,add,remove}`.
- Strict pydantic schema (unknown keys are errors), 256 KB cap, plain-data YAML loader, symlinks refused, errors never echo content. Entries get `provenance: override`, high confidence; the report gains `override_applied`. An invalid file never fails the run. Override files are never detection evidence. Without an override file output is byte-identical.

### Security hardening

- **Redaction** (`irides_core.security.redaction.redact_secrets`, re-exported by `irides_prism.security`): prefixed/suffixed/JSON-quoted keys, JWTs, PEM blocks, AWS/Slack/Google/Stripe/GitHub/HF/npm tokens, Azure keys/SAS, `Authorization` headers, URI credentials (also empty user / `@` in password), CLI flags (`--password x`, `mysql -p..`), XML elements, string literals in code defaults, annotation defaults, multi-word unquoted values. **ReDoS-safe**: bounded patterns, line-by-line, 4 KB line cap; 512 KB adversarial input in well under a second.
- **Sensitive files** are never read: `.env*` (except `.example/.sample/.template/.dist`, still redacted), `.envrc`, `.npmrc`, `.pypirc`, `.pgpass`, `.netrc`, `.git-credentials`, `*.tfvars`, `*.tfstate*`, kubeconfig, `*credentials*`, `*secret*.json|yaml|yml`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `.htpasswd`, `*.ovpn`, `*.kdbx`, `.docker/config.json`, `.aws/*`, `.ssh/config`.
- **Symlinks** are never followed and every file must resolve inside the project root (`ScanContext.has_file()`).
- **Untrusted `.env`**: a working-directory `.env` never overrides the process environment; when it lies inside the scanned tree, LLM routing/credential variables from it are hidden during the AI/agent window (the guard is lock-protected; one prism run per process at a time). `IRIDES_LLM_API_BASE_ALLOWLIST` makes `LLMJsonClient` fail closed on unlisted or missing `LITELLM_API_BASE`.
- **Agent safety**: model-provided regexes never run through Python `re`: **google-re2** (linear time, memory cap; patterns it cannot compile are refused) or plain substring matching, plus strict static validation; the wall-clock deadline is enforced on tools (hard cap); tool output is redacted and truncated. `irides_core.security.safe_regex` fails closed when the `re` internals are unavailable.
- **Remote caps**: job scopes, API and MCP models cap `agent_max_steps` <= 50, `agent_timeout` <= 900 s, `agent_max_tokens` <= 1,000,000, `ai_max_chars` <= 200,000, `ai_max_files` <= 100, `ai_file_chars` <= 20,000, `ai_max_calls` <= 32, `ai_max_tokens` <= 32,000. Prism/enrichment workers clamp to `IRIDES_AGENT_{MAX_STEPS,TIMEOUT,MAX_TOKENS}_CEILING` and honour remote `agent_model` / `ai_model` only if listed in `IRIDES_AGENT_MODEL_ALLOWLIST`; clamps are reported as `job_warnings`.
- Enrichment output (TL;DR, wikilinks, governance fields, notes) is escaped/sanitised like other cells.

### Packaging

- New extras: `irides-core[agent]` (litellm + google-re2; included in core `all`), `irides-prism[agent]`, `irides-enrichment[agent]`, `irides-cli[agent]`; `irides-prism[all]` includes `agent`, `irides-cli[all]` includes `irides-core[redis]`, `irides-prism[all]` and `[agent]` of prism and enrichment.
- `irides_core` now ships `security/` (`redaction`, `safe_regex`), `ai/agent.py`, `ai/env_guard.py`, `ai/agent_settings.py` so enrichment does not depend on prism.
- Internal: `run_prism` is a short orchestrator (`_env_guard.py`, `_llm_stages.py`, `_outputs.py`); public `FileMetadataStore.prism_metadata_path()` / `prism_export_paths()` / `ArtifactStore.prism_export_path()`; result schema and prompt hints come from `ai_schema.py` / `ai_seed.py`.
