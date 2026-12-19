import json
from unittest.mock import patch

import yaml

from irides_core.config.storage import FileMetadataStore
from irides_enrichment import EnrichmentOptions, run_enrichment


def _seed_catalog_db(store: FileMetadataStore) -> None:
    # Instance A: pg_primary
    store.save_table_metadata(
        "cfg_a",
        "inst_a",
        "public",
        "customers",
        {
            "instance_name": "inst_a",
            "schema_name": "public",
            "table_name": "customers",
            "columns": [
                {"name": "id", "data_type": "bigint"},
                {"name": "email", "data_type": "text"},
            ],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )
    store.save_table_metadata(
        "cfg_a",
        "inst_a",
        "public",
        "orders",
        {
            "instance_name": "inst_a",
            "schema_name": "public",
            "table_name": "orders",
            "columns": [
                {"name": "id", "data_type": "bigint"},
                {"name": "customer_id", "data_type": "bigint"},
                {"name": "buyer_ref", "data_type": "bigint"},
            ],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )
    store.save_table_metadata(
        "cfg_a",
        "inst_a",
        "public",
        "invoices",
        {
            "instance_name": "inst_a",
            "schema_name": "public",
            "table_name": "invoices",
            "columns": [
                {"name": "id", "data_type": "bigint"},
                {"name": "order_id", "data_type": "bigint"},
            ],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [
                {
                    "column_name": "order_id",
                    "referenced_schema": "public",
                    "referenced_table": "orders",
                    "referenced_column": "id",
                }
            ],
        },
    )
    # Different instance B with same table name "customers" — must NOT be linked to inst_a
    store.save_table_metadata(
        "cfg_b",
        "inst_b",
        "public",
        "customers",
        {
            "instance_name": "inst_b",
            "schema_name": "public",
            "table_name": "customers",
            "columns": [{"name": "id", "data_type": "bigint"}],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )


def test_db_linker_explicit_heuristic_and_same_instance_isolation(tmp_path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    _seed_catalog_db(store)

    report = run_enrichment(
        EnrichmentOptions(
            metadata_dir=str(meta_dir),
            export_dir=str(export_dir),
            include_prism_docs=False,
        )
    )
    assert report.ok is True
    assert report.database_tables_processed == 4
    assert report.relationships_linked == 1  # invoices.order_id -> orders.id
    assert report.implicit_relationships_inferred == 1  # orders.customer_id -> customers.id

    invoices = store.get_table_metadata("cfg_a", "inst_a", "public", "invoices")
    orders = store.get_table_metadata("cfg_a", "inst_a", "public", "orders")
    customers_a = store.get_table_metadata("cfg_a", "inst_a", "public", "customers")
    customers_b = store.get_table_metadata("cfg_b", "inst_b", "public", "customers")

    assert invoices["enrichment"]["explicit_relationships"][0]["target_wikilink"] == (
        "[[database/cfg_a/inst_a/public/orders|public.orders]]"
    )
    assert orders["enrichment"]["implicit_relationships"][0]["target_wikilink"] == (
        "[[database/cfg_a/inst_a/public/customers|public.customers]]"
    )

    # Reverse pk_referenced_by only lands on inst_a.customers, NOT inst_b.customers
    a_targets = {wl["target"] for wl in customers_a["enrichment"]["wikilinks"]}
    assert "database/cfg_a/inst_a/public/orders" in a_targets

    b_relations = {wl["relation"] for wl in customers_b["enrichment"]["wikilinks"]}
    assert "pk_referenced_by" not in b_relations

    # Verify OKF file frontmatter and Markdown rendering
    okf_orders = (
        export_dir / "okf" / "catalog" / "database" / "cfg_a" / "inst_a" / "public" / "orders.md"
    ).read_text(encoding="utf-8")
    _, fm_raw, body = okf_orders.split("---", 2)
    fm = yaml.safe_load(fm_raw)
    assert "[[database/cfg_a/inst_a/public/customers|public.customers]]" in fm["wikilinks"]
    assert "Referenced by [[database/cfg_a/inst_a/public/invoices|public.invoices]]" in body


def test_db_linker_ai_implicit_fk_and_hallucination_guard(tmp_path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    _seed_catalog_db(store)

    ai_response = {
        "implicit_fks": [
            {
                "source_schema": "public",
                "source_table": "orders",
                "source_column": "buyer_ref",
                "target_schema": "public",
                "target_table": "customers",
                "target_column": "id",
                "confidence": "medium",
                "reason": "buyer_ref references customer surrogate id",
            },
            # Hallucinated non-existent table — must be discarded
            {
                "source_schema": "public",
                "source_table": "orders",
                "source_column": "buyer_ref",
                "target_schema": "public",
                "target_table": "ghost_table",
                "target_column": "id",
                "confidence": "high",
                "reason": "hallucinated",
            },
        ],
        "table_tldrs": {
            "public.orders": "Transactional orders placed by customers.",
        },
    }

    with (
        patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=True),
        patch("irides_enrichment.db_linker.LLMJsonClient.complete_json", return_value=ai_response),
    ):
        report = run_enrichment(
            EnrichmentOptions(
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                config_name="cfg_a",
                include_prism_docs=False,
                use_ai=True,
            )
        )

    assert report.ok is True
    orders = store.get_table_metadata("cfg_a", "inst_a", "public", "orders")
    implicit = orders["enrichment"]["implicit_relationships"]
    cols = {r["source_column"]: r for r in implicit}
    assert "customer_id" in cols
    assert "buyer_ref" in cols
    assert cols["buyer_ref"]["origin"] == "ai"
    assert all("ghost_table" not in r["target_table_key"] for r in implicit)
    assert orders["enrichment"]["tldr"] == "Transactional orders placed by customers."


def test_db_linker_ai_missing_key_graceful_warning(tmp_path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    _seed_catalog_db(store)

    with patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=False):
        report = run_enrichment(
            EnrichmentOptions(
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                include_prism_docs=False,
                use_ai=True,
            )
        )

    assert report.ok is True
    assert report.ai_warnings
    assert report.relationships_linked == 1


def test_db_linker_standalone_markdown_pk_fk_and_preformatter(tmp_path):
    docs_dir = tmp_path / "standalone_db"
    (docs_dir / "public").mkdir(parents=True)
    users_md = docs_dir / "public" / "users.md"
    users_md.write_text(
        "# public.users\n\n## Source\n\n- Configuration: `local_pg`\n- Instance: `db_main`\n"
        "- Schema: `public`\n- Table: `users`\n\n"
        "## Columns\n\n| Name | Type |\n| --- | --- |\n| `id` | `int` |\n\n"
        "## Keys and Relationships\n\n- Primary key: `id`\n",
        encoding="utf-8",
    )
    orders_md = docs_dir / "public" / "orders.md"
    orders_md.write_text(
        "---\nconfig: local_pg\ninstance: db_main\nschema: public\ntable: orders\n---\n\n"
        "# public.orders\n\n## Columns\n\n| Name | Type |\n| --- | --- |\n| `id` | `int` |\n| `user_id` | `int` |\n\n"
        "## Keys and Relationships\n\n- Primary key: `id`\n",
        encoding="utf-8",
    )

    meta_dir = tmp_path / "empty_meta"
    export_dir = tmp_path / "empty_exports"
    report = run_enrichment(
        EnrichmentOptions(
            paths=[str(docs_dir)],
            metadata_dir=str(meta_dir),
            export_dir=str(export_dir),
            include_prism_docs=False,
        )
    )
    assert report.ok is True
    assert report.database_tables_processed == 2
    assert report.implicit_relationships_inferred == 1

    orders_after = orders_md.read_text(encoding="utf-8")
    _, fm_raw, body = orders_after.split("---", 2)
    fm = yaml.safe_load(fm_raw)
    assert fm["type"] == "Database Table"
    assert "[[database/local_pg/db_main/public/users|public.users]]" in fm["wikilinks"]
    assert "<!-- irides:enrichment:start -->" in body


def _seed_many_tables(store: FileMetadataStore, n: int, schemas=("s1", "s2")) -> None:
    for i in range(n):
        schema = schemas[i % len(schemas)]
        table = f"tbl_{i:03d}"
        store.save_table_metadata(
            "cfg_many",
            "inst_many",
            schema,
            table,
            {
                "instance_name": "inst_many",
                "schema_name": schema,
                "table_name": table,
                "columns": [
                    {"name": "id", "data_type": "bigint"},
                    {"name": f"ref_{i:03d}_id", "data_type": "bigint"},
                ],
                "primary_key": {"column_names": ["id"]},
                "foreign_keys": [],
            },
        )


def _run_many_ai(monkeypatch, tmp_path, fake, env=None):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    _seed_many_tables(store, 60)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, str(v))
    with (
        patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=True),
        patch("irides_enrichment.db_linker.LLMJsonClient.complete_json", side_effect=fake),
    ):
        report = run_enrichment(
            EnrichmentOptions(
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                config_name="cfg_many",
                include_prism_docs=False,
                use_ai=True,
            )
        )
    return report, store


def test_db_linker_ai_batches_respect_budgets_and_merge(monkeypatch, tmp_path):
    payloads = []

    def fake(system_prompt, user_payload, context_label=None):
        data = json.loads(user_payload)
        payloads.append((data, context_label, len(user_payload)))
        first = data["tables"][0]
        return {
            "implicit_fks": [
                {
                    "source_schema": first["schema"],
                    "source_table": first["table"],
                    "source_column": "ref_000_id",
                    "target_schema": data["other_tables"][-1]["schema"] if data.get("other_tables") else first["schema"],
                    "target_table": data["other_tables"][-1]["table"] if data.get("other_tables") else first["table"],
                    "target_column": "id",
                    "confidence": "medium",
                    "reason": "test",
                }
            ],
            "table_tldrs": {f"{first['schema']}.{first['table']}": f"tldr {first['table']}"},
        }

    report, _ = _run_many_ai(
        monkeypatch,
        tmp_path,
        fake,
        env={"IRIDES_ENRICH_BATCH_CHARS": 8000, "IRIDES_ENRICH_BATCH_TABLES": 10},
    )
    assert report.ok is True
    assert len(payloads) > 1
    for data, label, length in payloads:
        assert len(data["tables"]) <= 10
        assert length <= 8000
        assert "[" in label and "/" in label
    # cross-batch edges (target taken from other_tables) were accepted
    assert report.ai_warnings == []
    # every batch returned one tldr; duplicates/conflicts deduped
    assert len({d["tables"][0]["table"] for d, _, _ in payloads}) == len(payloads)


def test_db_linker_ai_single_small_instance_no_other_tables(monkeypatch, tmp_path):
    calls = []

    def fake(system_prompt, user_payload, context_label=None):
        calls.append((json.loads(user_payload), context_label))
        return {"implicit_fks": [], "table_tldrs": {}}

    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    _seed_catalog_db(store)
    with (
        patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=True),
        patch("irides_enrichment.db_linker.LLMJsonClient.complete_json", side_effect=fake),
    ):
        run_enrichment(
            EnrichmentOptions(
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                config_name="cfg_a",
                include_prism_docs=False,
                use_ai=True,
            )
        )
    assert len(calls) == 1
    data, label = calls[0]
    assert "other_tables" not in data
    assert label == "db_linker:inst_a"


def test_db_linker_ai_batch_failure_isolated(monkeypatch, tmp_path):
    calls = {"n": 0}

    def fake(system_prompt, user_payload, context_label=None):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        data = json.loads(user_payload)
        first = data["tables"][0]
        return {
            "implicit_fks": [
                {
                    "source_schema": first["schema"],
                    "source_table": first["table"],
                    "source_column": "ref_000_id",
                    "target_schema": first["schema"],
                    "target_table": first["table"],
                    "target_column": "id",
                    "confidence": "medium",
                    "reason": "self",
                }
            ],
            "table_tldrs": {},
        }

    report, _ = _run_many_ai(
        monkeypatch,
        tmp_path,
        fake,
        env={"IRIDES_ENRICH_BATCH_CHARS": 8000, "IRIDES_ENRICH_BATCH_TABLES": 10},
    )
    assert report.ok is True
    assert any("batch 2/" in w and "boom" in w for w in report.ai_warnings)


def test_db_linker_ai_max_batches_skips_instance(monkeypatch, tmp_path):
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return {}

    report, _ = _run_many_ai(
        monkeypatch,
        tmp_path,
        fake,
        env={"IRIDES_ENRICH_BATCH_CHARS": 8000, "IRIDES_ENRICH_BATCH_TABLES": 10, "IRIDES_ENRICH_MAX_BATCHES": 1},
    )
    assert report.ok is True
    assert calls == []
    assert any("IRIDES_ENRICH_MAX_BATCHES=1" in w for w in report.ai_warnings)


def test_db_linker_ai_cross_instance_fk_validated(tmp_path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    for inst in ("mysql_main", "athena_main"):
        for tbl in ("customers", "orders"):
            store.save_table_metadata(
                "cfg_cross",
                inst,
                "public",
                tbl,
                {
                    "instance_name": inst,
                    "schema_name": "public",
                    "table_name": tbl,
                    "columns": [
                        {"name": "id", "data_type": "bigint"},
                        {"name": "buyer_ref", "data_type": "bigint"},
                    ],
                    "primary_key": {"column_names": ["id"]},
                    "foreign_keys": [],
                },
            )
    cross_response = {
        "cross_instance_fks": [
            {
                "source_instance": "mysql_main",
                "source_schema": "public",
                "source_table": "orders",
                "source_column": "buyer_ref",
                "target_instance": "athena_main",
                "target_schema": "public",
                "target_table": "customers",
                "target_column": "buyer_ref",
                "confidence": "medium",
                "reason": "same logical customers table",
            },
            # rejected: unknown table
            {
                "source_instance": "mysql_main",
                "source_schema": "public",
                "source_table": "orders",
                "source_column": "buyer_ref",
                "target_instance": "athena_main",
                "target_schema": "public",
                "target_table": "ghost",
                "target_column": "id",
                "confidence": "high",
                "reason": "hallucinated",
            },
        ]
    }

    def fake(system_prompt, user_payload, context_label=None):
        data = json.loads(user_payload)
        if "config" in data:
            return cross_response
        return {"implicit_fks": [], "table_tldrs": {}}

    with (
        patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=True),
        patch("irides_enrichment.db_linker.LLMJsonClient.complete_json", side_effect=fake),
    ):
        report = run_enrichment(
            EnrichmentOptions(
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                config_name="cfg_cross",
                include_prism_docs=False,
                use_ai=True,
            )
        )
    assert report.ok is True
    orders = store.get_table_metadata("cfg_cross", "mysql_main", "public", "orders")
    implicit = orders["enrichment"]["implicit_relationships"]
    cross = [r for r in implicit if r["source_column"] == "buyer_ref"]
    assert len(cross) == 1
    assert cross[0]["origin"] == "ai"
    assert cross[0]["provenance"] == "ai-unverified"
    assert "athena_main" in cross[0]["target_table_key"]
