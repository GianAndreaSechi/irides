from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api.irides_api.routers.catalog_router import get_catalog_service
from api.irides_api.services.catalog_service import (
    CatalogExplorerService,
    db_doc_id,
    prism_doc_id,
)
from irides_core.config.storage import FileMetadataStore
from irides_core.contracts.exporting.models import ExportOptions


def _populate_sample_catalog(meta_dir: Path, export_dir: Path) -> FileMetadataStore:
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))

    customers_schema = {
        "instance_name": "./demo.sqlite",
        "schema_name": "main",
        "table_name": "customers",
        "columns": [
            {"name": "id", "data_type": "INTEGER", "is_nullable": False},
            {"name": "email", "data_type": "TEXT", "is_nullable": False},
        ],
        "primary_key": {"column_names": ["id"]},
        "foreign_keys": [],
        "indexes": [],
        "partitions": [],
    }
    orders_schema = {
        "instance_name": "./demo.sqlite",
        "schema_name": "main",
        "table_name": "orders",
        "columns": [
            {"name": "id", "data_type": "INTEGER", "is_nullable": False},
            {"name": "customer_id", "data_type": "INTEGER", "is_nullable": False},
            {"name": "total_cents", "data_type": "INTEGER", "is_nullable": False},
        ],
        "primary_key": {"column_names": ["id"]},
        "foreign_keys": [
            {
                "constrained_columns": ["customer_id"],
                "referred_schema": "main",
                "referred_table": "customers",
                "referred_columns": ["id"],
            }
        ],
        "indexes": [],
        "partitions": [],
    }
    orphan_schema = {
        "instance_name": "pg.internal",
        "schema_name": "public",
        "table_name": "audit_logs",
        "columns": [{"name": "event_id", "data_type": "TEXT", "is_nullable": False}],
        "primary_key": {"column_names": ["event_id"]},
        "foreign_keys": [],
        "indexes": [],
        "partitions": [],
    }

    store.save_table_metadata(
        "demo_sqlite", "./demo.sqlite", "main", "customers", customers_schema, export_options=ExportOptions()
    )
    store.save_table_metadata(
        "demo_sqlite", "./demo.sqlite", "main", "orders", orders_schema, export_options=ExportOptions()
    )
    store.save_table_metadata(
        "analytics_pg", "pg.internal", "public", "audit_logs", orphan_schema, export_options=ExportOptions()
    )

    store.update_table_metadata(
        "./demo.sqlite",
        "main",
        "orders",
        {"owner": "checkout-team", "tags": ["orders", "core"], "notes": "Primary order ledger."},
        config_name="demo_sqlite",
    )

    customers_id = db_doc_id("demo_sqlite", "./demo.sqlite", "main", "customers")
    orders_id = db_doc_id("demo_sqlite", "./demo.sqlite", "main", "orders")
    prism_db_id = prism_doc_id("sqlite_demo", "database")

    store.save_table_enrichment(
        "demo_sqlite",
        "./demo.sqlite",
        "main",
        "customers",
        {
            "enriched_at": "2026-12-01T10:00:00+00:00",
            "mode": "static",
            "tldr": "Customer directory referenced by orders.",
            "wikilinks": [
                {
                    "target": orders_id,
                    "alias": "main.orders",
                    "relation": "pk_referenced_by",
                    "source_column": "customer_id",
                    "target_column": "id",
                    "confidence": "high",
                    "origin": "explicit",
                },
                {
                    "target": prism_db_id,
                    "alias": "sqlite_demo",
                    "relation": "used_by_project",
                    "confidence": "high",
                    "origin": "explicit",
                },
            ],
        },
        export_options=ExportOptions(),
    )
    store.save_table_enrichment(
        "demo_sqlite",
        "./demo.sqlite",
        "main",
        "orders",
        {
            "enriched_at": "2026-12-01T10:00:00+00:00",
            "mode": "static",
            "tldr": "Orders table linking customers to checkout transactions.",
            "wikilinks": [
                {
                    "target": customers_id,
                    "alias": "main.customers",
                    "relation": "fk",
                    "source_column": "customer_id",
                    "target_column": "id",
                    "confidence": "high",
                    "origin": "explicit",
                },
                {
                    "target": prism_db_id,
                    "alias": "sqlite_demo",
                    "relation": "used_by_project",
                    "confidence": "high",
                    "origin": "explicit",
                },
            ],
        },
        export_options=ExportOptions(),
    )

    store.save_prism_metadata(
        "sqlite_demo",
        "database",
        {
            "managed_by": "irides",
            "generated_by": "irides-prism",
            "doc_type": "database",
            "schema_version": "1",
            "project": "sqlite_demo",
            "mode": "single",
            "summary": "Local SQLite checkout demo.",
            "instances": [{"engine": "sqlite", "name": "./demo.sqlite"}],
            "tables": [{"name": "customers", "schema_name": "main", "role": "read"}],
        },
        export_options=ExportOptions(),
    )
    store.save_prism_enrichment(
        "sqlite_demo",
        "database",
        {
            "enriched_at": "2026-12-01T10:00:00+00:00",
            "mode": "static",
            "tldr": "Checkout service reads customers and writes orders.",
            "wikilinks": [
                {
                    "target": customers_id,
                    "alias": "main.customers",
                    "relation": "uses_table",
                    "confidence": "high",
                    "origin": "explicit",
                },
                {
                    "target": orders_id,
                    "alias": "main.orders",
                    "relation": "uses_table",
                    "confidence": "high",
                    "origin": "explicit",
                },
            ],
        },
        export_options=ExportOptions(),
    )

    store.save_prism_metadata(
        "sqlite_demo",
        "technology",
        {
            "managed_by": "irides",
            "generated_by": "irides-prism",
            "doc_type": "technology",
            "schema_version": "1",
            "project": "sqlite_demo",
            "mode": "single",
            "summary": "Tech stack for SQLite demo.",
            "technologies": [{"name": "FastAPI", "category": "api", "role": "REST service"}],
        },
        export_options=ExportOptions(),
    )
    return store


@pytest.fixture()
def catalog_client(tmp_path: Path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = _populate_sample_catalog(meta_dir, export_dir)
    svc = CatalogExplorerService(store)

    with (
        patch("api.irides_api.main.CacheManager"),
        patch("api.irides_api.main.ConnectorManager"),
        patch("api.irides_api.main.ConfigService"),
        patch("api.irides_api.main.JobStore"),
    ):
        import api.irides_api.main as main_mod

        main_mod.app.dependency_overrides[get_catalog_service] = lambda: svc
        try:
            yield TestClient(main_mod.app), svc, export_dir
        finally:
            main_mod.app.dependency_overrides.clear()


class TestCatalogItemsEndpoint:
    def test_lists_all_database_and_prism_items(self, catalog_client):
        client, _, _ = catalog_client
        resp = client.get("/api/v1/catalog/items")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["counts"]["total"] == 5
        assert data["counts"]["database"] == 3
        assert data["counts"]["prism"] == 2
        assert data["has_okf_index"] is True
        assert set(data["configs"]) == {"analytics_pg", "demo_sqlite"}

    def test_filters_by_kind_and_config_name(self, catalog_client):
        client, _, _ = catalog_client
        prism_resp = client.get("/api/v1/catalog/items?kind=prism")
        assert prism_resp.status_code == 200
        assert prism_resp.json()["data"]["counts"]["total"] == 2

        db_resp = client.get("/api/v1/catalog/items?kind=database&config_name=demo_sqlite")
        assert db_resp.status_code == 200
        items = db_resp.json()["data"]["items"]
        assert [i["table_name"] for i in items] == ["customers", "orders"]

    def test_invalid_kind_returns_400(self, catalog_client):
        client, _, _ = catalog_client
        resp = client.get("/api/v1/catalog/items?kind=invalid")
        assert resp.status_code == 400


class TestCatalogDocumentEndpoint:
    def test_retrieves_db_doc_with_percent_encoded_instance_and_backlinks(self, catalog_client):
        client, _, _ = catalog_client
        orders_id = db_doc_id("demo_sqlite", "./demo.sqlite", "main", "orders")
        assert ".%2Fdemo.sqlite" in orders_id

        resp = client.get("/api/v1/catalog/doc", params={"id": orders_id})
        assert resp.status_code == 200
        doc = resp.json()["data"]
        assert doc["kind"] == "database"
        assert doc["markdown_source"] == "disk"
        assert doc["okf_source"] == "disk"
        assert doc["metadata"]["owner"] == "checkout-team"
        assert len(doc["wikilinks"]) >= 2
        assert any(bl["source"] == "prism/sqlite_demo/database" for bl in doc["backlinks"])

    def test_retrieves_prism_and_okf_index_docs(self, catalog_client):
        client, _, _ = catalog_client
        prism_resp = client.get("/api/v1/catalog/doc", params={"id": "prism/sqlite_demo/database"})
        assert prism_resp.status_code == 200
        assert prism_resp.json()["data"]["kind"] == "prism"
        assert "customers" in prism_resp.json()["data"]["markdown"]

        idx_resp = client.get("/api/v1/catalog/doc", params={"id": "index"})
        assert idx_resp.status_code == 200
        assert idx_resp.json()["data"]["kind"] == "index"
        assert "# Irides Catalog" in idx_resp.json()["data"]["okf"]

    def test_renders_markdown_and_okf_on_the_fly_if_disk_exports_missing(self, catalog_client):
        client, _, export_dir = catalog_client
        shutil.rmtree(export_dir)
        orders_id = db_doc_id("demo_sqlite", "./demo.sqlite", "main", "orders")
        resp = client.get("/api/v1/catalog/doc", params={"id": orders_id})
        assert resp.status_code == 200
        doc = resp.json()["data"]
        assert doc["markdown_source"] == "rendered"
        assert doc["okf_source"] == "rendered"
        assert "total_cents" in doc["markdown"]

    def test_rejects_traversal_and_returns_404_for_missing_doc(self, catalog_client):
        client, _, _ = catalog_client
        bad = client.get("/api/v1/catalog/doc", params={"id": "../etc/passwd"})
        assert bad.status_code == 400

        missing = client.get("/api/v1/catalog/doc", params={"id": "database/cfg/inst/sch/missing"})
        assert missing.status_code == 404


class TestCatalogSearchEndpoint:
    def test_searches_across_columns_technologies_tags_and_kind(self, catalog_client):
        client, _, _ = catalog_client

        col_resp = client.get("/api/v1/catalog/search", params={"q": "total_cents"})
        assert col_resp.status_code == 200
        assert col_resp.json()["data"]["results"][0]["table_name"] == "orders"

        tech_resp = client.get("/api/v1/catalog/search", params={"q": "FastAPI", "kind": "prism"})
        assert tech_resp.status_code == 200
        assert tech_resp.json()["data"]["results"][0]["doc_id"] == "prism/sqlite_demo/technology"

        tag_resp = client.get("/api/v1/catalog/search", params={"q": "", "tag": "core"})
        assert tag_resp.status_code == 200
        assert len(tag_resp.json()["data"]["results"]) == 1
        assert tag_resp.json()["data"]["results"][0]["table_name"] == "orders"


class TestCatalogGraphEndpoint:
    def test_builds_deduplicated_obsidian_graph_and_structure_hubs(self, catalog_client):
        client, _, _ = catalog_client
        resp = client.get("/api/v1/catalog/graph")
        assert resp.status_code == 200
        graph = resp.json()["data"]
        assert graph["stats"]["db_tables"] == 3
        assert graph["stats"]["prism_docs"] == 2
        assert graph["stats"]["orphan_count"] == 1  # audit_logs has no edges

        orders_id = db_doc_id("demo_sqlite", "./demo.sqlite", "main", "orders")
        customers_id = db_doc_id("demo_sqlite", "./demo.sqlite", "main", "customers")
        fk_edges = [
            e
            for e in graph["edges"]
            if e["source"] == orders_id and e["target"] == customers_id and e["relation"] == "fk"
        ]
        # pk_referenced_by + fk normalize to a single directed edge
        assert len(fk_edges) == 1

        struct_resp = client.get("/api/v1/catalog/graph?include_structure=true")
        assert struct_resp.status_code == 200
        kinds = {n["kind"] for n in struct_resp.json()["data"]["nodes"]}
        assert "instance" in kinds
        assert "schema" in kinds


class TestStaticUiAssets:
    def test_serves_ui_and_static_assets(self, catalog_client):
        client, _, _ = catalog_client
        for path in ("/ui", "/static/markdown.js", "/static/graph_engine.js", "/static/irides-basic.css"):
            resp = client.get(path)
            assert resp.status_code == 200, f"Failed serving {path}"


class TestPrismVaultFallback:
    def test_discovers_reads_searches_and_graphs_prism_vault_docs(self, tmp_path: Path, monkeypatch):
        monkeypatch.delenv("STORAGE_PRISM_DIR", raising=False)
        meta_dir = tmp_path / "metadata"
        export_dir = tmp_path / "exports"
        vault_file = tmp_path / "prism" / "my_service" / "database.md"
        vault_file.parent.mkdir(parents=True, exist_ok=True)
        vault_file.write_text(
            "---\n"
            "managed_by: irides\n"
            "project: my_service\n"
            "doc_type: database\n"
            "tags: [billing, vault]\n"
            "---\n\n"
            "# my_service — Database\n\n"
            "Uses [[prism/my_service/technology|tech]] and table `invoices`.\n",
            encoding="utf-8",
        )
        tech_file = tmp_path / "prism" / "my_service" / "technology.md"
        tech_file.write_text(
            "---\nmanaged_by: irides\nproject: my_service\ndoc_type: technology\n---\n\n# Tech\n\nPostgreSQL + Redis\n",
            encoding="utf-8",
        )

        store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
        svc = CatalogExplorerService(store)

        with (
            patch("api.irides_api.main.CacheManager"),
            patch("api.irides_api.main.ConnectorManager"),
            patch("api.irides_api.main.ConfigService"),
            patch("api.irides_api.main.JobStore"),
        ):
            import api.irides_api.main as main_mod

            main_mod.app.dependency_overrides[get_catalog_service] = lambda: svc
            try:
                client = TestClient(main_mod.app)

                items = client.get("/api/v1/catalog/items?kind=prism").json()["data"]["items"]
                assert {i["doc_id"] for i in items} == {
                    "prism/my_service/database",
                    "prism/my_service/technology",
                }

                doc = client.get(
                    "/api/v1/catalog/doc", params={"id": "prism/my_service/database"}
                ).json()["data"]
                assert doc["markdown_source"] == "disk"
                assert "invoices" in doc["markdown"]

                search_hits = client.get(
                    "/api/v1/catalog/search", params={"q": "invoices"}
                ).json()["data"]["results"]
                assert search_hits[0]["doc_id"] == "prism/my_service/database"

                graph = client.get("/api/v1/catalog/graph").json()["data"]
                assert any(
                    e["source"] == "prism/my_service/database"
                    and e["target"] == "prism/my_service/technology"
                    for e in graph["edges"]
                )
            finally:
                main_mod.app.dependency_overrides.clear()
