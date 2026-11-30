import json
from unittest.mock import patch

from irides_cli.main import main as cli_main
from irides_cli.presentation.parser import build_parser
from irides_prism.cli_plugin import register_cli


def test_cli_builds_cleanly_without_plugins():
    parser = build_parser(plugin_registrars=[])
    args = parser.parse_args(["configurations"])
    assert args.command == "configurations"


def test_cli_prism_plugin_runs_and_enforces_unmanaged_conflict_exit_code(tmp_path, capsys):
    (tmp_path / "requirements.txt").write_text("boto3\npsycopg2-binary\n", encoding="utf-8")

    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_ok = cli_main(["prism", str(tmp_path)])
    assert rc_ok == 0
    payload = json.loads(capsys.readouterr()[0])
    assert payload["ok"] is True
    assert (tmp_path / "database.md").exists()
    assert (tmp_path / "technology.md").exists()

    # Replace database.md with an unmanaged hand-written file
    (tmp_path / "database.md").write_text("# Custom manual notes\n", encoding="utf-8")
    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_conflict = cli_main(["prism", str(tmp_path)])
    assert rc_conflict == 1
    conflict_payload = json.loads(capsys.readouterr()[0])
    assert conflict_payload["ok"] is False

    # Passing --force overwrites the unmanaged file
    with patch("irides_cli.plugins.discover_cli_plugins", return_value=[register_cli]):
        rc_forced = cli_main(["prism", str(tmp_path), "--force"])
    assert rc_forced == 0
    capsys.readouterr()
    assert "managed_by: irides" in (tmp_path / "database.md").read_text(encoding="utf-8")
