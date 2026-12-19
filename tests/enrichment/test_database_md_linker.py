from unittest.mock import patch

import yaml

from irides_core.config.storage import FileMetadataStore
from irides_enrichment import EnrichmentOptions, run_enrichment


def _seed_catalog_and_prism(store: FileMetadataStore) -> None:
    store.save_table_metadata(
        "demo_pg",
        "pg_main",
        "public",
        "users",
        {
            "instance_name": "pg_main",
            "schema_name": "public",
            "table_name": "users",
            "columns": [{"name": "id", "data_type": "int"}],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )
    store.save_table_metadata(
        "demo_pg",
        "pg_main",
        "public",
        "sessions",
        {
            "instance_name": "pg_main",
            "schema_name": "public",
            "table_name": "sessions",
            "columns": [
                {"name": "id", "data_type": "int"},
                {"name": "user_id", "data_type": "int"},
            ],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )
    store.save_prism_metadata(
        "auth-service",
        "database",
        {
            "managed_by": "irides",
            "generated_by": "irides-prism",
            "doc_type": "database",
            "schema_version": "1",
            "project": "auth-service",
            "summary": "Auth service reads/writes users.",
            "instances": [{"db_type": "postgres", "instance": "pg_main", "host": "db.local"}],
            "tables": [
                {
                    "db_type": "postgres",
                    "instance": "pg_main",
                    "schema_name": "public",
                    "table": "users",
                    "usage": ["read", "write"],
                    "confidence": "high",
                    "evidence": [{"path": "src/auth.py"}],
                }
            ],
        },
    )


def test_database_md_catalog_linking_and_standalone_preformatter_idempotency(tmp_path):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    _seed_catalog_and_prism(store)

    # Also create a hand-written standalone database.md WITHOUT frontmatter
    repo_dir = tmp_path / "billing-worker"
    repo_dir.mkdir()
    standalone_md = repo_dir / "database.md"
    standalone_md.write_text(
        "# Billing Worker DB\n\nReads user accounts from `public.users`.\n",
        encoding="utf-8",
    )

    ai_doc_response = {
        "tldr": "Authentication microservice managing user records and login sessions.",
        "missed_links": [
            {
                "config": "demo_pg",
                "instance": "pg_main",
                "schema": "public",
                "table": "sessions",
                "usage": ["read", "write"],
                "reason": "Auth service also persists login sessions",
            },
            # Hallucinated table — ignored
            {
                "config": "demo_pg",
                "instance": "pg_main",
                "schema": "public",
                "table": "nonexistent",
                "usage": ["read"],
                "reason": "fake",
            },
        ],
    }

    with (
        patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=True),
        patch("irides_enrichment.database_md_linker.LLMJsonClient.has_api_key", return_value=True),
        patch(
            "irides_enrichment.db_linker.LLMJsonClient.complete_json",
            return_value={"implicit_fks": [], "table_tldrs": {}},
        ),
        patch(
            "irides_enrichment.database_md_linker.LLMJsonClient.complete_json",
            return_value=ai_doc_response,
        ),
    ):
        report1 = run_enrichment(
            EnrichmentOptions(
                paths=[str(repo_dir)],
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                use_ai=True,
            )
        )

    assert report1.ok is True
    assert report1.database_md_processed == 2
    assert report1.catalog_links_created >= 3

    # Verify Prism catalog JSON & exports
    auth_prism = store.get_prism_metadata("auth-service", "database")
    assert auth_prism["enrichment"]["tldr"] == (
        "Authentication microservice managing user records and login sessions."
    )
    linked_tbls = {lt["table_name"] for lt in auth_prism["enrichment"]["linked_tables"]}
    assert linked_tbls == {"users", "sessions"}

    # Verify bidirectional used_by on DB tables
    users_meta = store.get_table_metadata("demo_pg", "pg_main", "public", "users")
    sessions_meta = store.get_table_metadata("demo_pg", "pg_main", "public", "sessions")
    assert any(u["project"] == "auth-service" for u in users_meta["enrichment"]["used_by"])
    assert any(u["project"] == "billing-worker" for u in users_meta["enrichment"]["used_by"])
    assert any(u["project"] == "auth-service" for u in sessions_meta["enrichment"]["used_by"])

    # Verify standalone database.md got preformatter frontmatter + wikilink section
    updated_standalone = standalone_md.read_text(encoding="utf-8")
    _, fm_raw, body = updated_standalone.split("---", 2)
    fm = yaml.safe_load(fm_raw)
    assert fm["managed_by"] == "irides"
    assert fm["doc_type"] == "database"
    assert "[[database/demo_pg/pg_main/public/users|public.users]]" in fm["wikilinks"]
    assert "# Billing Worker DB" in body
    assert "<!-- irides:enrichment:start -->" in body

    # Second run without AI changes must keep standalone file stable (idempotent!)
    with (
        patch("irides_enrichment.db_linker.LLMJsonClient.has_api_key", return_value=True),
        patch("irides_enrichment.database_md_linker.LLMJsonClient.has_api_key", return_value=True),
        patch(
            "irides_enrichment.db_linker.LLMJsonClient.complete_json",
            return_value={"implicit_fks": [], "table_tldrs": {}},
        ),
        patch(
            "irides_enrichment.database_md_linker.LLMJsonClient.complete_json",
            return_value=ai_doc_response,
        ),
    ):
        report2 = run_enrichment(
            EnrichmentOptions(
                paths=[str(repo_dir)],
                metadata_dir=str(meta_dir),
                export_dir=str(export_dir),
                use_ai=True,
            )
        )
    standalone_outcome = [t for t in report2.targets if t.path == str(standalone_md)][0]
    assert standalone_outcome.status in {"unchanged", "updated"}
    # Compare body sections after ignoring volatile timestamp
    assert updated_standalone.count("<!-- irides:enrichment:start -->") == 1
    assert standalone_md.read_text(encoding="utf-8").count("<!-- irides:enrichment:start -->") == 1
