import json
import os
import subprocess
import sys

from irides_prism.cli.standalone import build_standalone_parser, main as prism_main


def test_standalone_help_without_irides_cli(tmp_path):
    # Start fresh so imports cached by other tests cannot mask the dependency.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['irides_cli'] = None; "
            "from irides_prism.cli.standalone import main; main(['--help'])",
        ],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "--output-dir" in result.stdout


def test_standalone_scan_without_irides_cli(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "requirements.txt").write_text("psycopg2-binary\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['irides_cli'] = None; "
            "from irides_prism.cli.standalone import main; "
            f"raise SystemExit(main([{str(proj)!r}, '--output-dir', {str(out_dir)!r}]))",
        ],
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(sys.path),
            "STORAGE_METADATA_DIR": str(tmp_path / "storage" / "metadata"),
            "STORAGE_EXPORT_DIR": str(tmp_path / "storage" / "exports"),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert list(out_dir.rglob("database.md"))


def test_standalone_cli_parser_has_no_irides_cli_dependency():
    parser = build_standalone_parser()
    args = parser.parse_args(
        ["./my-repo", "--mode", "monorepo", "--dry-run", "--no-export-okf", "--no-save-metadata"]
    )
    assert args.paths == ["./my-repo"]
    assert args.mode == "monorepo"
    assert args.dry_run is True
    assert args.export_okf is False
    assert args.save_metadata is False
    assert args.export_markdown is True


def test_standalone_cli_main_runs_and_enforces_unmanaged_conflict(
    tmp_path, monkeypatch, capsys
):
    repo_dir = tmp_path / "svc_repo"
    repo_dir.mkdir()
    (repo_dir / "requirements.txt").write_text("boto3\npsycopg2-binary\n", encoding="utf-8")

    meta_dir = tmp_path / "storage" / "metadata"
    export_dir = tmp_path / "storage" / "exports"
    monkeypatch.setenv("STORAGE_METADATA_DIR", str(meta_dir))
    monkeypatch.setenv("STORAGE_EXPORT_DIR", str(export_dir))

    rc_ok = prism_main([str(repo_dir)])
    assert rc_ok == 0
    out_ok = json.loads(capsys.readouterr()[0])
    assert out_ok["ok"] is True
    assert (repo_dir / "database.md").is_file()
    assert (repo_dir / "technology.md").is_file()
    assert (meta_dir / "prism" / "svc_repo" / "database.json").is_file()
    assert (meta_dir / "prism" / "svc_repo" / "technology.json").is_file()
    assert (export_dir / "okf" / "catalog" / "prism" / "svc_repo" / "database.md").is_file()
    assert (export_dir / "okf" / "catalog" / "prism" / "svc_repo" / "technology.md").is_file()
    assert (export_dir / "okf" / "catalog" / "index.md").is_file()

    (repo_dir / "database.md").write_text("# Unmanaged user notes\n", encoding="utf-8")
    rc_conflict = prism_main([str(repo_dir)])
    assert rc_conflict == 1
    out_conflict = json.loads(capsys.readouterr()[0])
    assert out_conflict["ok"] is False

    rc_forced = prism_main([str(repo_dir), "--force"])
    assert rc_forced == 0
    capsys.readouterr()
    assert "managed_by: irides" in (repo_dir / "database.md").read_text(encoding="utf-8")


def test_max_depth_option_default_and_value():
    from irides_prism.cli.standalone import options_from_args

    parser = build_standalone_parser()
    assert options_from_args(parser.parse_args(["x"])).max_depth == 5
    assert options_from_args(parser.parse_args(["x", "--max-depth", "3"])).max_depth == 3


def test_max_depth_option_rejects_out_of_range():
    import pytest

    parser = build_standalone_parser()
    for bad in ("0", "9", "abc"):
        with pytest.raises(SystemExit):
            parser.parse_args(["x", "--max-depth", bad])


def test_prism_options_max_depth_validation():
    import pytest
    from irides_prism.models import PrismOptions
    from pydantic import ValidationError

    assert PrismOptions().max_depth == 5
    for bad in (0, 9):
        with pytest.raises(ValidationError):
            PrismOptions(max_depth=bad)
