"""Catalog.iter_describe: per-instance / per-schema error isolation (no network)."""

from types import SimpleNamespace

import pytest

from irides_core import Catalog
from irides_core.db.models import Schema, Table, TableDescription


class FakeConnector:
    def __init__(self, bad_instances=(), bad_schemas=()):
        self.bad_instances = set(bad_instances)
        self.bad_schemas = set(bad_schemas)

    def list_schemas(self, instance_name, no_cache=False):
        if instance_name in self.bad_instances:
            raise RuntimeError(f"AccessDenied {instance_name}")
        return [Schema(name="s1"), Schema(name="s2")]

    def list_tables(self, instance_name, schema_name, no_cache=False):
        if (instance_name, schema_name) in self.bad_schemas:
            raise RuntimeError(f"boom {instance_name}.{schema_name}")
        return [Table(name="t", schema_name=schema_name)]

    def describe_table(self, instance_name, schema_name, table_name, no_cache=False):
        return TableDescription(
            instance_name=instance_name,
            schema_name=schema_name,
            table_name=table_name,
            columns=[],
        )


def _catalog(connector):
    catalog = Catalog.__new__(Catalog)
    catalog.metadata_store = None
    catalog.config_service = SimpleNamespace(
        resolve_instance_names=lambda cfg, inst, no_cache: ["A", "B"],
        _get_connector_for_host=lambda cfg, inst: connector,
    )
    return catalog


def _run(connector, **kw):
    return list(_catalog(connector).iter_describe(target="demo", **kw))


def test_list_schemas_failure_isolated_per_instance():
    outcomes = _run(FakeConnector(bad_instances={"A"}))
    errors = [o for o in outcomes if o.error]
    assert len(errors) == 1
    assert errors[0].instance_name == "A"
    assert errors[0].table_name == ""
    assert errors[0].error == "demo/A: AccessDenied A"
    ok = [(o.instance_name, o.schema_name, o.table_name) for o in outcomes if o.description]
    assert ok == [("B", "s1", "t"), ("B", "s2", "t")]


def test_list_tables_failure_isolated_per_schema():
    outcomes = _run(FakeConnector(bad_schemas={("A", "s1")}))
    errors = [o for o in outcomes if o.error]
    assert len(errors) == 1
    assert (errors[0].instance_name, errors[0].schema_name) == ("A", "s1")
    assert errors[0].error == "demo/A/s1: boom A.s1"
    ok = [(o.instance_name, o.schema_name) for o in outcomes if o.description]
    assert ok == [("A", "s2"), ("B", "s1"), ("B", "s2")]


def test_fail_fast_reraises_list_schemas():
    with pytest.raises(RuntimeError, match="AccessDenied A"):
        _run(FakeConnector(bad_instances={"A"}), fail_fast=True)


def test_fail_fast_reraises_list_tables():
    with pytest.raises(RuntimeError, match="boom A.s1"):
        _run(FakeConnector(bad_schemas={("A", "s1")}), fail_fast=True)


def _multi_catalog():
    connector = FakeConnector()

    def matches(cfg, inst, no_cache):
        if cfg == "A":
            raise RuntimeError("list_instances failed on A")
        return True

    catalog = Catalog.__new__(Catalog)
    catalog.metadata_store = None
    catalog.configurations = lambda: ["A", "B"]
    catalog.config_service = SimpleNamespace(
        configuration_matches_instance=matches,
        resolve_instance_names=lambda cfg, inst, no_cache: ["X"],
        _get_connector_for_host=lambda cfg, inst: connector,
    )
    return catalog


def test_instance_filter_unreachable_config_isolated():
    outcomes = list(_multi_catalog().iter_describe(instance="X"))
    errors = [o for o in outcomes if o.error]
    assert len(errors) == 1
    assert errors[0].config_name == "A"
    assert errors[0].instance_name == "X"
    assert "list_instances failed on A" in errors[0].error
    ok = [(o.config_name, o.schema_name) for o in outcomes if o.description]
    assert ok == [("B", "s1"), ("B", "s2")]


def test_instance_filter_unreachable_config_fail_fast_raises():
    with pytest.raises(RuntimeError, match="list_instances failed on A"):
        list(_multi_catalog().iter_describe(instance="X", fail_fast=True))


class _SecretConnector(FakeConnector):
    def list_schemas(self, instance_name, no_cache=False):
        raise RuntimeError("connect failed postgresql://user:s3cr3t@host/db password=s3cr3t")


def test_error_outcome_redacts_secrets():
    outcomes = _run(_SecretConnector())
    errors = [o for o in outcomes if o.error]
    assert errors
    assert all("s3cr3t" not in o.error for o in errors)
