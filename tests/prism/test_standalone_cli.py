import json

from irides_prism.cli_standalone import build_standalone_parser, main as prism_main


def test_standalone_cli_parser_has_no_irides_cli_dependency():
    parser = build_standalone_parser()
    args = parser.parse_args(["./my-repo", "--mode", "monorepo", "--dry-run"])
    assert args.paths == ["./my-repo"]
    assert args.mode == "monorepo"
    assert args.dry_run is True


def test_standalone_cli_main_runs_and_enforces_unmanaged_conflict(tmp_path, capsys):
    (tmp_path / "requirements.txt").write_text("boto3\npsycopg2-binary\n", encoding="utf-8")

    rc_ok = prism_main([str(tmp_path)])
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr()[0])
    assert out_ok["ok"] is True
    assert (tmp_path / "database.md").is_file()
    assert (tmp_path / "technology.md").is_file()

    (tmp_path / "database.md").write_text("# Unmanaged user notes\n", encoding="utf-8")
    rc_conflict = prism_main([str(tmp_path)])
    assert rc_conflict == 1
    out_conflict = json.loads(capsys.readouterr()[0])
    assert out_conflict["ok"] is False

    rc_forced = prism_main([str(tmp_path), "--force"])
    assert rc_forced == 0
    capsys.readouterr()
    assert "managed_by: irides" in (tmp_path / "database.md").read_text(encoding="utf-8")
