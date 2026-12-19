"""CLI: describe --continue-on-error (flag, env var, service wiring, exit codes)."""

import json
import sqlite3

import pytest

from irides_cli.controllers.introspection_controller import IntrospectionController
from irides_cli.dto.requests import DescribeRequest
from irides_cli.dto.results import DescribeResult
from irides_cli.main import main as cli_main
from irides_cli.presentation.describe_report import format_describe_errors
from irides_cli.presentation.parser import build_parser
from irides_cli.services.introspection_service import IntrospectionService
from irides_core.db.catalog import DescribeOutcome


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("IRIDES_DESCRIBE_CONTINUE_ON_ERROR", raising=False)


def test_flag_parsed():
    p = build_parser()
    assert p.parse_args(["describe"]).continue_on_error is False
    assert p.parse_args(["describe", "--continue-on-error"]).continue_on_error is True


class _RecordingService:
    def __init__(self):
        self.request = None

    def describe(self, request):
        self.request = request
        return DescribeResult(tables=[])


def _controller_request(argv, monkeypatch=None):
    service = _RecordingService()
    IntrospectionController(service=service).execute(build_parser().parse_args(argv))
    return service.request


def test_controller_flag_and_default():
    assert _controller_request(["describe"]).continue_on_error is False
    assert _controller_request(["describe", "--continue-on-error"]).continue_on_error is True


@pytest.mark.parametrize("value", ["true", "1", "YES"])
def test_env_var_enables(monkeypatch, value):
    monkeypatch.setenv("IRIDES_DESCRIBE_CONTINUE_ON_ERROR", value)
    assert _controller_request(["describe"]).continue_on_error is True


def test_env_var_falsey(monkeypatch):
    monkeypatch.setenv("IRIDES_DESCRIBE_CONTINUE_ON_ERROR", "no")
    assert _controller_request(["describe"]).continue_on_error is False


def test_env_key_supported():
    from irides_core.config.configurations import SUPPORTED_ENV_KEYS

    assert "IRIDES_DESCRIBE_CONTINUE_ON_ERROR" in SUPPORTED_ENV_KEYS


class _FakeCatalog:
    def __init__(self):
        self.kwargs = None

    def describe(self, **kwargs):
        self.kwargs = kwargs
        return [DescribeOutcome("c", "i", "s", "", error="c/i: boom")]


@pytest.mark.parametrize("flag,expected", [(True, False), (False, True)])
def test_service_fail_fast(flag, expected):
    service = IntrospectionService.__new__(IntrospectionService)
    service.catalog = _FakeCatalog()
    result = service.describe(DescribeRequest(continue_on_error=flag))
    assert service.catalog.kwargs["fail_fast"] is expected
    assert result.errors == ["c/i: boom"]
    assert result.tables == []


def test_result_errors_default_backward_compatible():
    assert DescribeResult(tables=[]).errors == []


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = tmp_path / "d.sqlite"
    conn = sqlite3.connect(str(db))
    conn.executescript("CREATE TABLE good (id INTEGER);")
    conn.commit()
    conn.close()
    cfg = tmp_path / "irides.yaml"
    cfg.write_text(f"targets:\n  demo:\n    type: sqlite\n    database: {db}\n", encoding="utf-8")
    monkeypatch.setenv("STORAGE_METADATA_DIR", str(tmp_path / "meta"))
    monkeypatch.setenv("STORAGE_EXPORT_DIR", str(tmp_path / "exp"))
    monkeypatch.setenv("DB_TARGETS", "")
    return ["-c", str(cfg), "describe", "--target", "demo"]


def _patch_describe(monkeypatch, tables, errors):
    def fake(self, request):
        return DescribeResult(tables=tables, errors=errors)

    monkeypatch.setattr(IntrospectionService, "describe", fake)


def test_partial_errors_exit_zero_and_summary(env, monkeypatch, capsys):
    _patch_describe(monkeypatch, [{"table_name": "good"}], ["c/i: boom\nline2", "c/j: bad"])
    assert cli_main(env + ["--continue-on-error"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == [{"table_name": "good"}]
    assert "irides: describe errors: 2" in err
    assert "irides:   c/i: boom line2" in err


def test_zero_tables_with_errors_exit_one(env, monkeypatch, capsys):
    _patch_describe(monkeypatch, [], ["c/i: boom"])
    assert cli_main(env + ["--continue-on-error"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out) == []
    assert "describe errors: 1" in err


def test_without_errors_unchanged(env, capsys):
    assert cli_main(env + ["--continue-on-error"]) == 0
    out, err = capsys.readouterr()
    assert [d["table_name"] for d in json.loads(out)] == ["good"]
    assert "describe errors" not in err


def test_without_flag_error_still_fails(env, monkeypatch, capsys):
    def boom(self, **kw):
        raise RuntimeError("AccessDenied")

    monkeypatch.setattr("irides_core.db.catalog.Catalog.describe", boom)
    assert cli_main(env) == 1
    assert "AccessDenied" in capsys.readouterr().err


def test_formatter_truncates():
    lines = format_describe_errors([f"e{i}\n" + "x" * 500 for i in range(23)])
    assert lines[0] == "irides: describe errors: 23"
    assert len(lines) == 1 + 20 + 1
    assert lines[-1] == "irides:   ... and 3 more"
    assert all("\n" not in l and len(l) <= 320 for l in lines)
