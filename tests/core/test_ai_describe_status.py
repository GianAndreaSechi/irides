"""Catalog.describe: AI status handling with --only-if-changed (no network)."""

import sqlite3

import pytest

from irides_core import Catalog
from irides_core.config.storage import FileMetadataStore
from irides_core.contracts.exporting import ExportOptions


class FakeAI:
    """Stand-in for AIDocumentationService; fails for tables listed in `failing`."""

    def __init__(self, failing=()):
        self.failing = set(failing)
        self.calls = []
        self.last_error = None

    def generate_table_documentation(self, schema_dict):
        name = schema_dict["table_name"]
        self.calls.append(name)
        if name in self.failing:
            self.last_error = f"LLM down for {name}"
            return None
        self.last_error = None
        return {"summary": f"doc for {name}"}


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "d.sqlite"
    conn = sqlite3.connect(str(db))
    conn.executescript("CREATE TABLE a (id INTEGER PRIMARY KEY); CREATE TABLE b (id INTEGER PRIMARY KEY);")
    conn.commit()
    conn.close()
    cfg = tmp_path / "irides.yaml"
    cfg.write_text(f"targets:\n  demo:\n    type: sqlite\n    database: {db}\n", encoding="utf-8")
    store = FileMetadataStore(base_dir=str(tmp_path / "meta"))
    return Catalog(config_file=str(cfg)), store


def _run(catalog, store, ai, **kw):
    outcomes = catalog.describe(
        config_name="demo",
        generate_ai_docs=True,
        save_metadata=True,
        export_options=ExportOptions(formats=[]),
        ai_service=ai,
        metadata_store=store,
        fail_fast=True,
        **kw,
    )
    return {o.table_name: o for o in outcomes}


def _stored(store, outcome):
    return store.get_table_metadata(
        outcome.config_name, outcome.instance_name, outcome.schema_name, outcome.table_name
    )


def test_failed_status_is_persisted(env):
    catalog, store = env
    res = _run(catalog, store, FakeAI(failing={"a"}))
    assert res["a"].description.ai_generation_status == "failed"
    assert res["b"].description.ai_generation_status == "generated"
    rec = _stored(store, res["a"])
    assert rec["ai_documentation"] is None
    assert rec["ai_generation_status"] == "failed"
    assert "LLM down for a" in rec["ai_generation_error"]
    assert _stored(store, res["b"])["ai_generation_status"] == "generated"


def test_only_if_changed_regenerates_failed_tables_and_persists_transition(env):
    catalog, store = env
    _run(catalog, store, FakeAI(failing={"a"}))

    ai = FakeAI()  # LLM recovered
    res = _run(catalog, store, ai, only_if_changed=True)
    # only the previously failed table is regenerated; the good one is reused
    assert ai.calls == ["a"]
    assert res["a"].description.ai_generation_status == "generated"
    assert res["b"].description.ai_generation_status == "reused"
    rec = _stored(store, res["a"])
    assert rec["ai_documentation"] == {"summary": "doc for a"}
    assert rec["ai_generation_status"] == "generated"
    assert rec["ai_generation_error"] is None
    assert not res["a"].document.get("_unchanged")
    # reused table keeps its persisted status
    assert _stored(store, res["b"])["ai_generation_status"] == "generated"


def test_still_failing_table_stays_failed_not_reused(env):
    catalog, store = env
    _run(catalog, store, FakeAI(failing={"a"}))
    ai = FakeAI(failing={"a"})
    res = _run(catalog, store, ai, only_if_changed=True)
    assert ai.calls == ["a"]
    assert res["a"].description.ai_generation_status == "failed"
    assert res["a"].description.ai_generation_error
    assert _stored(store, res["a"])["ai_generation_status"] == "failed"


def test_store_writes_when_only_status_changes(tmp_path):
    store = FileMetadataStore(base_dir=str(tmp_path))
    schema = {"instance_name": "h", "schema_name": "s", "table_name": "t", "columns": []}
    args = ("cfg", "h", "s", "t", schema)
    store.save_table_metadata(*args, ai_generation_status="failed", ai_generation_error="x")
    same = store.save_table_metadata(
        *args, only_if_changed=True, ai_generation_status="failed", ai_generation_error="x"
    )
    assert same.get("_unchanged") is True
    changed = store.save_table_metadata(
        *args, only_if_changed=True, ai_generation_status="generated", ai_generation_error=None
    )
    assert not changed.get("_unchanged")
    assert store.get_table_metadata("cfg", "h", "s", "t")["ai_generation_status"] == "generated"
    # no status passed -> stored status untouched
    store.save_table_metadata(*args, ai_documentation={"a": 1})
    assert store.get_table_metadata("cfg", "h", "s", "t")["ai_generation_status"] == "generated"


# ---------------------------------------------------------------- review follow-ups

from unittest.mock import MagicMock  # noqa: E402

from irides_core.config.configurations import SUPPORTED_ENV_KEYS  # noqa: E402
from irides_core.config.storage import BaseMetadataStore  # noqa: E402
from irides_core.contracts.exporting import ExportFormat  # noqa: E402


def test_env_key_supported():
    assert "IRIDES_FAIL_ON_AI_ERROR" in SUPPORTED_ENV_KEYS


class StrictStore(FileMetadataStore):
    """0.2.0-style store: does not know ai_generation_* parameters."""

    def save_table_metadata(
        self,
        config_name,
        instance_name,
        schema_name,
        table_name,
        schema_description,
        ai_documentation=None,
        only_if_changed=False,
        export_options=None,
        save_metadata=True,
        save_markdown=None,
        rebuild_index=True,
    ):
        return super().save_table_metadata(
            config_name,
            instance_name,
            schema_name,
            table_name,
            schema_description,
            ai_documentation=ai_documentation,
            only_if_changed=only_if_changed,
            export_options=export_options,
            save_metadata=save_metadata,
            save_markdown=save_markdown,
            rebuild_index=rebuild_index,
        )


def test_strict_legacy_store_does_not_receive_new_kwargs(env, tmp_path):
    catalog, _ = env
    store = StrictStore(base_dir=str(tmp_path / "strict"))
    res = _run(catalog, store, FakeAI(failing={"a"}))  # would raise TypeError otherwise
    assert res["a"].description.ai_generation_status == "failed"
    assert "ai_generation_status" not in _stored(store, res["a"])
    assert _stored(store, res["b"])["ai_documentation"] == {"summary": "doc for b"}


def test_no_preformat_export_does_not_leak_ai_status(env, tmp_path):
    catalog, _ = env
    export_dir = tmp_path / "m2" / "exports"
    store = FileMetadataStore(base_dir=str(tmp_path / "m2"))
    catalog.describe(
        config_name="demo",
        generate_ai_docs=True,
        save_metadata=True,
        export_options=ExportOptions(
            formats=[ExportFormat.MARKDOWN, ExportFormat.OKF], preformat=False
        ),
        ai_service=FakeAI(failing={"a"}),
        metadata_store=store,
    )
    files = [p for p in export_dir.rglob("*") if p.is_file()]
    assert files
    for p in files:
        assert "ai_generation" not in p.read_text(encoding="utf-8"), p


def test_metadata_update_cannot_overwrite_ai_status(env):
    catalog, store = env
    res = _run(catalog, store, FakeAI(failing={"a"}))["a"]
    out = store.update_table_metadata(
        res.instance_name,
        res.schema_name,
        res.table_name,
        {"owner": "me", "ai_generation_status": "generated", "ai_generation_error": None},
        config_name=res.config_name,
    )
    assert out["owner"] == "me"
    assert out["ai_generation_status"] == "failed"
    assert out["ai_generation_error"]


def test_only_if_changed_compares_error_text(tmp_path):
    store = FileMetadataStore(base_dir=str(tmp_path))
    schema = {"instance_name": "h", "schema_name": "s", "table_name": "t", "columns": []}
    args = ("cfg", "h", "s", "t", schema)
    store.save_table_metadata(*args, ai_generation_status="failed", ai_generation_error="e1")
    r = store.save_table_metadata(
        *args, only_if_changed=True, ai_generation_status="failed", ai_generation_error="e2"
    )
    assert not r.get("_unchanged")
    assert store.get_table_metadata("cfg", "h", "s", "t")["ai_generation_error"] == "e2"


def test_schema_change_without_ai_marks_status_stale_and_catalog_regenerates(env):
    catalog, store = env
    first = _run(catalog, store, FakeAI())
    a = first["a"]
    rec = _stored(store, a)
    assert rec["ai_generation_status"] == "generated"
    # schema change saved without AI: doc carried forward, status becomes stale
    changed = dict(rec["schema_description"], columns=[])
    store.save_table_metadata(
        a.config_name, a.instance_name, a.schema_name, a.table_name, changed
    )
    rec = _stored(store, a)
    assert rec["ai_documentation"] == {"summary": "doc for a"}
    assert rec["ai_generation_status"] == "stale"
    # same schema again (no schema change) keeps "stale" instead of reverting
    store.save_table_metadata(
        a.config_name, a.instance_name, a.schema_name, a.table_name, changed
    )
    assert _stored(store, a)["ai_generation_status"] == "stale"
    # a later AI run must not "reuse" the stale doc
    ai = FakeAI()
    res = _run(catalog, store, ai, only_if_changed=True)
    assert "a" in ai.calls
    assert res["a"].description.ai_generation_status == "generated"
    assert _stored(store, res["a"])["ai_generation_status"] == "generated"


def test_fail_fast_false_mixes_errors_and_ai_failures(env):
    catalog, store = env
    real = catalog.config_service._get_connector_for_host

    def wrapped(cfg, inst):
        conn = real(cfg, inst)
        orig = conn.describe_table

        def describe_table(**kw):
            if kw["table_name"] == "b":
                raise RuntimeError("cannot describe b")
            return orig(**kw)

        proxy = MagicMock(wraps=conn)
        proxy.describe_table = describe_table
        return proxy

    catalog.config_service._get_connector_for_host = wrapped
    outcomes = catalog.describe(
        config_name="demo",
        generate_ai_docs=True,
        save_metadata=True,
        export_options=ExportOptions(formats=[]),
        ai_service=FakeAI(failing={"a"}),
        metadata_store=store,
        fail_fast=False,
    )
    by = {o.table_name: o for o in outcomes}
    assert by["b"].description is None and "cannot describe b" in by["b"].error
    assert by["a"].description.ai_generation_status == "failed"


def test_abc_keeps_forward_contract():
    import inspect

    params = inspect.signature(BaseMetadataStore.save_table_metadata).parameters
    assert "ai_generation_status" in params and "ai_generation_error" in params


# ---------------------------------------------------------------- re-review follow-ups

from irides_core.ai.ai_service import AIDocumentationService  # noqa: E402


def test_spec_mock_ai_service_uses_generate_table_documentation(env):
    catalog, store = env
    ai = MagicMock(spec=AIDocumentationService)
    ai.generate_table_documentation.side_effect = lambda d: (
        None if d["table_name"] == "a" else {"summary": d["table_name"]}
    )
    ai.last_error = "mock failure"
    res = _run(catalog, store, ai)
    ai.generate_with_outcome.assert_not_called()
    assert res["a"].description.ai_generation_status == "failed"
    assert res["a"].description.ai_generation_error == "mock failure"
    assert res["b"].description.ai_generation_status == "generated"


def test_spec_mock_store_receives_status_kwargs(env):
    catalog, _ = env
    store = MagicMock(spec=BaseMetadataStore)
    store.get_table_metadata.return_value = None
    store.save_table_metadata.return_value = {}
    _run(catalog, store, FakeAI(failing={"a"}))
    calls = {c.kwargs["table_name"]: c.kwargs for c in store.save_table_metadata.call_args_list}
    assert calls["a"]["ai_generation_status"] == "failed"
    assert calls["b"]["ai_generation_status"] == "generated"


def test_save_params_not_cached_for_mocks():
    from irides_core.db import catalog as catalog_mod

    strict = MagicMock()
    strict.save_table_metadata = lambda config_name: None  # instance-level override
    assert catalog_mod._store_accepts(strict, "ai_generation_status") is False
    permissive = MagicMock()
    assert catalog_mod._store_accepts(permissive, "ai_generation_status") is True
    assert MagicMock not in catalog_mod._SAVE_PARAMS_CACHE


@pytest.mark.parametrize("previous", [None, "reused", "generated", "failed"])
def test_carried_forward_doc_becomes_stale_for_any_previous_status(tmp_path, previous):
    import json

    store = FileMetadataStore(base_dir=str(tmp_path))
    schema = {"instance_name": "h", "schema_name": "s", "table_name": "t", "columns": []}
    args = ("cfg", "h", "s", "t")
    store.save_table_metadata(*args, schema, ai_documentation={"summary": "x"})
    path = store._get_file_path(*args)
    rec = json.loads(path.read_text())
    rec.pop("ai_generation_status", None)
    if previous:  # simulate legacy (None) / reused / generated / failed records
        rec["ai_generation_status"] = previous
        rec["ai_generation_error"] = "old" if previous == "failed" else None
    path.write_text(json.dumps(rec))

    # unchanged schema: status untouched
    store.save_table_metadata(*args, schema)
    assert store.get_table_metadata(*args).get("ai_generation_status") == previous

    store.save_table_metadata(*args, dict(schema, columns=[{"name": "id"}]))
    rec = store.get_table_metadata(*args)
    assert rec["ai_documentation"] == {"summary": "x"}
    assert rec["ai_generation_status"] == "stale"
    assert rec["ai_generation_error"] is None


def test_no_stale_when_no_ai_doc_exists(tmp_path):
    store = FileMetadataStore(base_dir=str(tmp_path))
    schema = {"instance_name": "h", "schema_name": "s", "table_name": "t", "columns": []}
    store.save_table_metadata("cfg", "h", "s", "t", schema)
    store.save_table_metadata("cfg", "h", "s", "t", dict(schema, columns=[{"name": "id"}]))
    assert "ai_generation_status" not in store.get_table_metadata("cfg", "h", "s", "t")


def test_catalog_refuses_to_reuse_stale_legacy_doc(env):
    import json

    catalog, store = env
    a = _run(catalog, store, FakeAI())["a"]
    path = store._get_file_path(a.config_name, a.instance_name, a.schema_name, a.table_name)
    rec = json.loads(path.read_text())
    rec["ai_generation_status"] = "stale"
    path.write_text(json.dumps(rec))
    ai = FakeAI()
    res = _run(catalog, store, ai, only_if_changed=True)
    assert "a" in ai.calls and "b" not in ai.calls
    assert res["a"].description.ai_generation_status == "generated"
