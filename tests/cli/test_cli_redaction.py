"""CLI: top-level error messages are redacted in fail-fast mode."""

import pytest

from irides_cli.main import main as cli_main
from irides_cli.services.introspection_service import IntrospectionService

DSN = "postgresql://u:pw123secret@h/db"


@pytest.mark.parametrize("exc", [ValueError, RuntimeError])
def test_top_level_error_is_redacted(monkeypatch, capsys, exc):
    def boom(self, request):
        raise exc(f"cannot connect to {DSN}")

    monkeypatch.setattr(IntrospectionService, "describe", boom)
    assert cli_main(["describe"]) == 1
    err = capsys.readouterr().err
    assert "irides:" in err
    assert "pw123secret" not in err
