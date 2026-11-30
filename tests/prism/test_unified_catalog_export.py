from irides_core import ExportOptions, FileMetadataStore
from irides_core.contracts.exporting.artifact_store import extract_frontmatter
from irides_prism import PrismOptions, run_prism


def test_unified_catalog_export_combines_describe_and_prism_in_okf_index(tmp_path):
    meta_dir = tmp_path / "storage" / "metadata"
    export_dir = tmp_path / "storage" / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))

    # 1. Save a DB table via standard metadata store (`irides describe` path)
    store.save_table_metadata(
        "demo_pg",
        "pg.internal",
        "public",
        "orders",
        {
            "instance_name": "pg.internal",
            "schema_name": "public",
            "table_name": "orders",
            "columns": [{"name": "id", "data_type": "integer", "is_nullable": False}],
        },
        export_options=ExportOptions(),
    )

    # 2. Save a DB target literally named "prism" and an instance named "irides" -> zero collision!
    store.save_table_metadata(
        "prism",
        "irides",
        "public",
        "audit_logs",
        {
            "instance_name": "irides",
            "schema_name": "public",
            "table_name": "audit_logs",
            "columns": [{"name": "id", "data_type": "integer", "is_nullable": False}],
        },
        export_options=ExportOptions(),
    )

    # 3. Run Prism against a repo named "irides" and a repo named "checkout-service"
    for repo_name in ("checkout-service", "irides"):
        repo = tmp_path / repo_name
        repo.mkdir()
        (repo / "requirements.txt").write_text("boto3\npsycopg2-binary\n", encoding="utf-8")
        (repo / "repo.py").write_text(
            'def get_orders(conn): return conn.execute("SELECT * FROM public.orders")\n',
            encoding="utf-8",
        )
        report = run_prism(
            PrismOptions(
                paths=[str(repo)],
                save_metadata=True,
                export_markdown=True,
                export_okf=True,
            ),
            metadata_store=store,
        )
        assert report.ok is True

    # Canonical JSON stored symmetrically under metadata/database/... and metadata/prism/...
    assert (meta_dir / "database" / "demo_pg" / "pg.internal" / "public" / "orders.json").is_file()
    assert (meta_dir / "database" / "prism" / "irides" / "public" / "audit_logs.json").is_file()
    db_json = meta_dir / "prism" / "checkout-service" / "database.json"
    tech_json = meta_dir / "prism" / "checkout-service" / "technology.json"
    assert db_json.is_file()
    assert tech_json.is_file()
    assert (meta_dir / "prism" / "irides" / "database.json").is_file()

    # DB listings cleanly include DB target named "prism" and instance "irides", without Prism docs leaking
    assert store.list_configs() == ["demo_pg", "prism"]
    assert store.list_instances()["items"] == ["irides", "pg.internal"]

    # Markdown exports under exports/markdown/database/... and exports/markdown/prism/...
    assert (export_dir / "markdown" / "database" / "demo_pg" / "pg.internal" / "public" / "orders.md").is_file()
    assert (export_dir / "markdown" / "database" / "prism" / "irides" / "public" / "audit_logs.md").is_file()
    assert (export_dir / "markdown" / "prism" / "checkout-service" / "database.md").is_file()
    assert (export_dir / "markdown" / "prism" / "checkout-service" / "technology.md").is_file()

    # OKF v0.2 exports under exports/okf/catalog/database/... and exports/okf/catalog/prism/...
    okf_db = export_dir / "okf" / "catalog" / "prism" / "checkout-service" / "database.md"
    okf_tech = export_dir / "okf" / "catalog" / "prism" / "checkout-service" / "technology.md"
    assert okf_db.is_file()
    assert okf_tech.is_file()
    assert (export_dir / "okf" / "catalog" / "database" / "prism" / "irides" / "public" / "audit_logs.md").is_file()

    fm_db = extract_frontmatter(okf_db.read_text(encoding="utf-8"))
    fm_tech = extract_frontmatter(okf_tech.read_text(encoding="utf-8"))
    assert fm_db["type"] == "Project Database Overview"
    assert fm_db["project"] == "checkout-service"
    assert fm_db["managed_by"] == "irides"
    assert fm_tech["type"] == "Project Technology Stack"

    # Single unified OKF catalog index references BOTH DB tables and Prism project docs
    index_text = (export_dir / "okf" / "catalog" / "index.md").read_text(encoding="utf-8")
    assert "# Irides Catalog" in index_text
    assert "database/demo_pg/pg.internal/public/orders.md" in index_text
    assert "database/prism/irides/public/audit_logs.md" in index_text
    assert "prism/checkout-service/database.md" in index_text
    assert "prism/checkout-service/technology.md" in index_text
    assert "prism/irides/database.md" in index_text

    # Human custom fields on Prism JSON metadata survive re-scans
    stored_db = store.get_prism_metadata("checkout-service", "database")
    stored_db["owner"] = "checkout-team"
    store._atomic_write_json(db_json, stored_db)

    run_prism(
        PrismOptions(
            paths=[str(tmp_path / "checkout-service")],
            save_metadata=True,
            export_markdown=True,
            export_okf=True,
        ),
        metadata_store=store,
    )
    reloaded = store.get_prism_metadata("checkout-service", "database")
    assert reloaded["owner"] == "checkout-team"
    assert "- Owner: `checkout-team`" in okf_db.read_text(encoding="utf-8")

    # Offline export_all regenerates both DB tables (2) and Prism docs (4)
    exported_count = store.export_all()
    assert exported_count == 6
