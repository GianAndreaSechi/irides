import json
from unittest.mock import patch

from irides_core.config.storage import FileMetadataStore
from irides_cli.main import main as cli_main
from irides_cli.presentation.parser import build_parser
from irides_enrichment.cli_plugin import register_cli
from irides_enrichment.cli_standalone import main as enrichment_main


def test_standalone_and_cli_plugin_enrich(tmp_path, monkeypatch, capsys):
    meta_dir = tmp_path / "metadata"
    export_dir = tmp_path / "exports"
    store = FileMetadataStore(base_dir=str(meta_dir), export_dir=str(export_dir))
    store.save_table_metadata(
        "cfg",
        "inst",
        "public",
        "accounts",
        {
            "instance_name": "inst",
            "schema_name": "public",
            "table_name": "accounts",
            "columns": [{"name": "id", "data_type": "int"}],
            "primary_key": {"column_names": ["id"]},
            "foreign_keys": [],
        },
    )

    monkeypatch.setenv("STORAGE_METADATA_DIR", str(meta_dir))
    monkeypatch.setenv("STORAGE_EXPORT_DIR", str(export_dir))

    # Standalone binary dry-run
    rc = enrichment_main(["--dry-run"])
    assert rc == 0
    payload = json.loads(capsys.readouterr()[0])
    assert payload["ok"] is True
    assert payload["database_tables_processed"] == 1
    assert payload["targets"][0]["status"] == "dry_run"

    # CLI plugin registration
    parser = build_parser(plugin_registrars=[register_cli])
    args = parser.parse_args(["enrich"])
    assert args.command == "enrich"

    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_cli = cli_main(["enrich"])
    assert rc_cli == 0
    cli_payload = json.loads(capsys.readouterr()[0])
    assert cli_payload["ok"] is True
    assert cli_payload["targets"][0]["status"] == "updated"
