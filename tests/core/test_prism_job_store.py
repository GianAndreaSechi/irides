from unittest.mock import patch

import pytest

pytest.importorskip("redis")

from irides_core.jobs.models.prism_job import PrismJobScope
from irides_core.jobs.models.scan_job import ScanStatus
from irides_core.jobs.prism_job_store import PRISM_CONSUMER_GROUP, PrismJobStore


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
        self._ops.append(("zremrangebyscore", (key, low, high)))
        return self

    def xadd(self, key, fields):
        self._ops.append(("xadd", (key, fields)))
        return self

    def rpush(self, key, *values):
        self._ops.append(("rpush", (key, *values)))
        return self

    def execute(self):
        out = []
        for op, args in self._ops:
            out.append(getattr(self._client, op)(*args))
        self._ops.clear()
        return out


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
        if mkstream and name not in self.streams:
            self.streams[name] = []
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

    def zremrangebyscore(self, name, low, high):
        return 0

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
                self.pending.setdefault((sname, groupname), {})[msg_id] = {
                    "message_id": msg_id,
                    "name": consumername,
                    "time_since_delivered": 0,
                    "times_delivered": 1,
                    "data": data,
                }
            out.append((sname, batch))
        return out

    def xpending_range(self, name, groupname, min="-", max="+", count=10):
        return [
            {k: v for k, v in info.items() if k != "data"}
            for info in self.pending.get((name, groupname), {}).values()
        ][:count]

    def xclaim(self, name, groupname, consumername, min_idle_time, message_ids, justid=False):
        claimed = []
        bucket = self.pending.get((name, groupname), {})
        for msg_id in message_ids:
            if msg_id in bucket:
                bucket[msg_id]["name"] = consumername
                bucket[msg_id]["time_since_delivered"] = 0
                claimed.append(msg_id if justid else (msg_id, bucket[msg_id]["data"]))
        return claimed

    def xack(self, name, groupname, message_id):
        self.pending.get((name, groupname), {}).pop(message_id, None)
        return 1

    def xdel(self, name, message_id):
        return 1


def _make_store():
    with patch("irides_core.jobs.prism_job_store.redis.Redis", _FakeRedis):
        return PrismJobStore(prefix="irides")


def test_prism_job_store_enqueue_lifecycle_and_results():
    store = _make_store()
    scope = PrismJobScope(
        paths=["https://github.com/org/repo-a.git"],
        mode="monorepo",
        output_dir="/tmp/irides/prism",
        use_ai=True,
        open_pr=True,
    )
    job = store.enqueue(scope)
    assert job.status == ScanStatus.PENDING
    assert job.scope.paths == ["https://github.com/org/repo-a.git"]

    loaded = store.get_job(job.job_id)
    assert loaded is not None
    assert loaded.scope.output_dir == "/tmp/irides/prism"
    assert loaded.scope.open_pr is True

    store.mark_running(job.job_id)
    assert store.get_job(job.job_id).status == ScanStatus.RUNNING

    store.append_result(job.job_id, {"project": "repo-a", "ok": True})
    assert store.get_results(job.job_id) == [{"project": "repo-a", "ok": True}]

    store.mark_completed(job.job_id, 1)
    done = store.get_job(job.job_id)
    assert done.status == ScanStatus.COMPLETED
    assert done.result_count == 1
    assert len(store.list_jobs()) == 1


def test_prism_job_store_reclaim_abandoned_and_poison():
    store = _make_store()
    j1 = store.enqueue(PrismJobScope(paths=["/tmp/r1"]))
    j2 = store.enqueue(PrismJobScope(paths=["/tmp/r2"]))

    stream = store._stream_key()
    # Deliver both to a dead consumer
    store.read_pending("dead-worker", count=2)
    pending = store.r.pending[(stream, PRISM_CONSUMER_GROUP)]
    ids = list(pending.keys())
    pending[ids[0]]["time_since_delivered"] = 999999
    pending[ids[0]]["times_delivered"] = 1
    pending[ids[1]]["time_since_delivered"] = 999999
    pending[ids[1]]["times_delivered"] = 5

    reclaimed = store.reclaim_abandoned("healthy-worker", min_idle_ms=1000, max_deliveries=3)
    assert len(reclaimed) == 1
    assert reclaimed[0][1]["job_id"] == j1.job_id
    # Poison job marked FAILED and acked
    assert store.get_job(j2.job_id).status == ScanStatus.FAILED
