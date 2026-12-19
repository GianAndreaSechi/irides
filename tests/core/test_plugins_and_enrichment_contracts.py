from types import SimpleNamespace
from unittest.mock import patch

import yaml

from irides_core.jobs.enrichment_job_store import EnrichmentJobStore
from irides_core.contracts.exporting import ExportOptions
from irides_core.jobs.models.enrichment_job import EnrichmentJobScope
from irides_core.jobs.models.scan_job import ScanStatus
from irides_core.contracts.plugins import (
    DiscoveryPlugin,
    EnrichmentPlugin,
    discover_plugins,
    list_plugin_names,
    load_plugin,
)
from irides_core.config.storage import FileMetadataStore
from irides_enrichment.plugin import get_plugin as get_enrichment_plugin
from irides_prism.core_plugin import get_plugin as get_prism_plugin


class _FakePipeline:
    def __init__(self, client):
        self._client = client
        self._ops = []

    def hset(self, name, key=None, value=None, mapping=None):
        self._ops.append(("hset", (name, key, value, mapping)))
        return self

    def expire(self, key, ttl):
        return self

    def zadd(self, key, mapping):
        self._ops.append(("zadd", (key, mapping)))
        return self

    def zremrangebyscore(self, key, low, high):
        return self

    def xadd(self, key, fields):
        self._ops.append(("xadd", (key, fields)))
        return self

    def rpush(self, key, *values):
        self._ops.append(("rpush", (key, *values)))
        return self

    def execute(self):
        return [getattr(self._client, op)(*args) for op, args in self._ops]


class _FakeRedis:
    def __init__(self, **_kwargs):
        self.hashes = {}
        self.lists = {}
        self.zsets = {}
        self.streams = {}
        self.pending = {}
        self._seq = 0

    def pipeline(self):
        return _FakePipeline(self)

    def xgroup_create(self, name, groupname, id="0", mkstream=False):
        self.streams.setdefault(name, [])
        self.pending.setdefault((name, groupname), {})

    def hset(self, name, key=None, value=None, mapping=None):
        bucket = self.hashes.setdefault(name, {})
        if key is not None:
            bucket[str(key)] = str(value)
        if mapping:
            for k, v in mapping.items():
                bucket[str(k)] = str(v)
        return len(bucket)

    def hgetall(self, name):
        return dict(self.hashes.get(name, {}))

    def expire(self, name, ttl):
        return True

    def zadd(self, name, mapping):
        zset = self.zsets.setdefault(name, {})
        for member, score in mapping.items():
            zset[str(member)] = float(score)
        return len(mapping)

    def zrevrange(self, name, start, end):
        zset = self.zsets.get(name, {})
        ordered = [m for m, _ in sorted(zset.items(), key=lambda kv: kv[1], reverse=True)]
        return ordered[start:] if end == -1 else ordered[start : end + 1]

    def xadd(self, name, fields):
        self._seq += 1
        msg_id = f"{self._seq}-0"
        self.streams.setdefault(name, []).append((msg_id, dict(fields)))
        return msg_id

    def rpush(self, name, *values):
        lst = self.lists.setdefault(name, [])
        lst.extend(values)
        return len(lst)

    def lrange(self, name, start, end):
        lst = self.lists.get(name, [])
        return lst[start:] if end == -1 else lst[start : end + 1]

    def xreadgroup(self, groupname, consumername, streams, count=1, block=5000):
        out = []
        for sname in streams:
            entries = self.streams.get(sname, [])
            if not entries:
                continue
            batch = entries[:count]
            self.streams[sname] = entries[count:]
            for msg_id, data in batch:
                self.pending.setdefault((sname, groupname), {})[msg_id] = data
            out.append((sname, batch))
        return out

    def xack(self, name, groupname, message_id):
        self.pending.get((name, groupname), {}).pop(message_id, None)
        return 1

    def xdel(self, name, message_id):
        return 1


def test_core_plugin_protocols_and_discovery():
    prism_plugin = get_prism_plugin()
    enrich_plugin = get_enrichment_plugin()

    assert isinstance(prism_plugin, DiscoveryPlugin)
    assert isinstance(enrich_plugin, EnrichmentPlugin)
    assert prism_plugin.capability == "discovery"
    assert enrich_plugin.capability == "enrichment"

    fake_eps = [
        SimpleNamespace(name="prism", load=lambda: get_prism_plugin),
        SimpleNamespace(name="enrichment", load=lambda: get_enrichment_plugin),
    ]
    with patch("irides_core.contracts.plugins.entry_points", return_value=fake_eps):
        all_plugins = discover_plugins()
        assert set(all_plugins.keys()) == {"prism", "enrichment"}
        assert list_plugin_names(capability="enrichment") == ["enrichment"]
        assert load_plugin("enrichment").name == "enrichment"


def test_enrichment_job_store_lifecycle():
    import pytest

    pytest.importorskip("redis")
    fake_redis = _FakeRedis()
    with patch(
        "irides_core.jobs.enrichment_job_store.redis.Redis",
        return_value=fake_redis,
    ):
        store = EnrichmentJobStore()

    scope = EnrichmentJobScope(paths=["./docs"], use_ai=True, dry_run=True)
    job = store.enqueue(scope)
    assert job.status == ScanStatus.PENDING

    fetched = store.get_job(job.job_id)
    assert fetched is not None
    assert fetched.scope.use_ai is True

    store.mark_running(job.job_id)
    assert store.get_job(job.job_id).status == ScanStatus.RUNNING

    messages = store.read_pending("worker-1", count=1, block_ms=10)
    assert len(messages) == 1
    msg_id = messages[0][1][0][0]

    store.append_result(job.job_id, {"ok": True, "database_tables_processed": 2})
    store.mark_completed(job.job_id, 2)
    store.ack(msg_id)

    completed = store.get_job(job.job_id)
    assert completed.status == ScanStatus.COMPLETED
    assert completed.result_count == 2
    assert store.get_results(job.job_id) == [{"ok": True, "database_tables_processed": 2}]
    assert [j.job_id for j in store.list_jobs()] == [job.job_id]


def test_storage_save_enrichment_renders_markdown_and_okf(tmp_path):
    store = FileMetadataStore(base_dir=str(tmp_path))
    schema = {
        "instance_name": "pg-prod",
        "schema_name": "public",
        "table_name": "orders",
        "columns": [{"name": "id", "data_type": "int"}],
        "foreign_keys": [
            {
                "column_name": "customer_id",
                "referenced_schema": "public",
                "referenced_table": "customers",
                "referenced_column": "id",
            }
        ],
    }
    store.save_table_metadata("prod_pg", "pg-prod", "public", "orders", schema)

    enrichment = {
        "enriched_at": "2026-11-30T22:00:00+00:00",
        "mode": "static",
        "tldr": "Customer purchase orders.",
        "wikilinks": [
            {
                "target": "database/prod_pg/pg-prod/public/customers",
                "alias": "public.customers",
                "relation": "fk",
                "source_column": "customer_id",
                "target_column": "id",
                "confidence": "high",
                "origin": "explicit",
            }
        ],
        "explicit_relationships": [
            {
                "source_table_key": "prod_pg::pg-prod::public::orders",
                "source_column": "customer_id",
                "target_table_key": "prod_pg::pg-prod::public::customers",
                "target_column": "id",
                "target_wikilink": "[[database/prod_pg/pg-prod/public/customers|public.customers]]",
                "confidence": "high",
                "origin": "explicit",
            }
        ],
        "implicit_relationships": [],
        "used_by": [
            {
                "project": "checkout",
                "project_key": "checkout",
                "wikilink": "[[prism/checkout/database|checkout]]",
                "usage": ["read", "write"],
            }
        ],
    }

    updated = store.save_table_enrichment(
        "prod_pg",
        "pg-prod",
        "public",
        "orders",
        enrichment,
        export_options=ExportOptions(),
    )
    assert updated is not None
    assert updated["enrichment"]["tldr"] == "Customer purchase orders."

    md_path = tmp_path / "exports" / "markdown" / "database" / "prod_pg" / "pg-prod" / "public" / "orders.md"
    okf_path = tmp_path / "exports" / "okf" / "catalog" / "database" / "prod_pg" / "pg-prod" / "public" / "orders.md"
    md_text = md_path.read_text(encoding="utf-8")
    okf_text = okf_path.read_text(encoding="utf-8")

    assert "## TL;DR" in md_text
    assert "[[database/prod_pg/pg-prod/public/customers|public.customers]]" in md_text
    assert "[[prism/checkout/database|checkout]]" in md_text

    _, fm_text, _ = okf_text.split("---", 2)
    fm = yaml.safe_load(fm_text)
    assert fm["tldr"] == "Customer purchase orders."
    assert "[[database/prod_pg/pg-prod/public/customers|public.customers]]" in fm["wikilinks"]

    # Subsequent describe/metadata refresh must preserve enrichment
    store.save_table_metadata("prod_pg", "pg-prod", "public", "orders", schema)
    reloaded = store.get_table_metadata("prod_pg", "pg-prod", "public", "orders")
    assert reloaded["enrichment"]["tldr"] == "Customer purchase orders."
