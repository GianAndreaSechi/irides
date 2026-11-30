from unittest.mock import patch

import yaml

from core.db_connector.storage import FileMetadataStore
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
