import json
from unittest.mock import patch

from irides_cli.main import main as cli_main
from irides_cli.presentation.parser import build_parser
from irides_prism.cli_plugin import register_cli


def test_cli_builds_cleanly_without_plugins():
    parser = build_parser(plugin_registrars=[])
    args = parser.parse_args(["configurations"])
    assert args.command == "configurations"


def test_cli_prism_plugin_runs_and_enforces_unmanaged_conflict_exit_code(
    tmp_path, monkeypatch, capsys
):
    repo_dir = tmp_path / "demo_repo"
    repo_dir.mkdir()
    (repo_dir / "requirements.txt").write_text("boto3\npsycopg2-binary\n", encoding="utf-8")

    meta_dir = tmp_path / "storage" / "metadata"
    export_dir = tmp_path / "storage" / "exports"
    monkeypatch.setenv("STORAGE_METADATA_DIR", str(meta_dir))
    monkeypatch.setenv("STORAGE_EXPORT_DIR", str(export_dir))

    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_ok = cli_main(["prism", str(repo_dir)])
    assert rc_ok == 0
    payload = json.loads(capsys.readouterr()[0])
    assert payload["ok"] is True
    assert (repo_dir / "database.md").exists()
    assert (repo_dir / "technology.md").exists()
    assert (meta_dir / "prism" / "demo_repo" / "database.json").is_file()
    assert (export_dir / "markdown" / "prism" / "demo_repo" / "database.md").is_file()
    assert (export_dir / "okf" / "catalog" / "prism" / "demo_repo" / "database.md").is_file()
    assert (export_dir / "okf" / "catalog" / "index.md").is_file()

    # Replace database.md with an unmanaged hand-written file
    (repo_dir / "database.md").write_text("# Custom manual notes\n", encoding="utf-8")
    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_conflict = cli_main(["prism", str(repo_dir)])
    assert rc_conflict == 1
    conflict_payload = json.loads(capsys.readouterr()[0])
    assert conflict_payload["ok"] is False

    # Passing --force overwrites the unmanaged file
    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_forced = cli_main(["prism", str(repo_dir), "--force"])
    assert rc_forced == 0
    capsys.readouterr()
    assert "managed_by: irides" in (repo_dir / "database.md").read_text(encoding="utf-8")
