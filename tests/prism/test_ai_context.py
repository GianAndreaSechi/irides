import argparse
import json

import pytest

from irides_core import DatabaseInstanceEntry, DatabaseOverviewDoc, DocEvidence, TechnologyOverviewDoc
from irides_prism import PrismOptions, run_prism
from irides_prism.llm.refiner import refine_with_ai, refine_with_ai_detailed
from irides_prism.llm.selection import build_excerpt, select_files
from irides_prism.ai_settings import AiSettings, resolve_ai_settings
from irides_prism.cli.standalone import build_standalone_parser, options_from_args
from irides_prism.scan.detectors import ScanContext


# ---- limits: CLI / env / defaults --------------------------------------------------------------------------
def test_defaults_match_previous_behaviour():
    s = resolve_ai_settings(PrismOptions(), env={})
    assert (s.max_chars, s.max_files, s.file_chars, s.strategy, s.max_calls) == (16000, 12, 2500, "single", 8)
    assert s.keep_unverified is False and s.temperature == 0.0


def test_env_fallback_and_option_precedence():
    env = {
        "PRISM_AI_MAX_CHARS": "5000",
        "PRISM_AI_MAX_FILES": "3",
        "PRISM_AI_FILE_CHARS": "700",
        "PRISM_AI_STRATEGY": "map-reduce",
        "PRISM_AI_MAX_CALLS": "2",
        "PRISM_AI_KEEP_UNVERIFIED": "true",
        "PRISM_AI_TEMPERATURE": "0.3",
    }
    s = resolve_ai_settings(PrismOptions(), env=env)
    assert (s.max_chars, s.max_files, s.file_chars, s.strategy, s.max_calls, s.keep_unverified, s.temperature) == (
        5000, 3, 700, "map-reduce", 2, True, 0.3,
    )
    s = resolve_ai_settings(PrismOptions(ai_max_chars=100, ai_strategy="single", ai_keep_unverified=False), env=env)
    assert (s.max_chars, s.strategy, s.keep_unverified) == (100, "single", False)


@pytest.mark.parametrize(
    "env,msg",
    [
        ({"PRISM_AI_MAX_CHARS": "abc"}, "PRISM_AI_MAX_CHARS must be a positive integer"),
        ({"PRISM_AI_MAX_FILES": "0"}, "PRISM_AI_MAX_FILES must be a positive integer"),
        ({"PRISM_AI_FILE_CHARS": "-5"}, "PRISM_AI_FILE_CHARS"),
        ({"PRISM_AI_MAX_CALLS": "1.5"}, "PRISM_AI_MAX_CALLS"),
        ({"PRISM_AI_STRATEGY": "swarm"}, "PRISM_AI_STRATEGY"),
        ({"PRISM_AI_KEEP_UNVERIFIED": "maybe"}, "PRISM_AI_KEEP_UNVERIFIED"),
        ({"PRISM_AI_TEMPERATURE": "9"}, "PRISM_AI_TEMPERATURE"),
    ],
)
def test_invalid_env_values_raise_clear_errors(env, msg):
    with pytest.raises(ValueError, match=msg):
        resolve_ai_settings(PrismOptions(), env=env)


def test_cli_flags_parse_and_validate(capsys):
    parser = build_standalone_parser()
    args = parser.parse_args(
        ["x", "--use-ai", "--ai-max-chars", "900", "--ai-max-files", "4", "--ai-file-chars", "300",
         "--ai-strategy", "map-reduce", "--ai-max-calls", "3", "--ai-keep-unverified"]
    )
    opts = options_from_args(args)
    assert (opts.ai_max_chars, opts.ai_max_files, opts.ai_file_chars, opts.ai_strategy, opts.ai_max_calls) == (
        900, 4, 300, "map-reduce", 3,
    )
    assert opts.ai_keep_unverified is True
    plain = options_from_args(parser.parse_args(["x"]))
    assert plain.ai_max_chars is None and plain.ai_keep_unverified is None
    with pytest.raises(SystemExit):
        parser.parse_args(["x", "--ai-max-chars", "0"])
    assert "positive integer" in capsys.readouterr().err


def test_run_prism_fails_fast_on_invalid_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PRISM_AI_MAX_FILES", "zero")
    with pytest.raises(ValueError, match="PRISM_AI_MAX_FILES"):
        run_prism(PrismOptions(paths=[str(tmp_path)], use_ai=True))


# ---- selection ranking and excerpts ------------------------------------------------------------------------
def _mk(tmp_path, files):
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return ScanContext(tmp_path)


def _doc(**kw):
    return DatabaseOverviewDoc(project="p", **kw)


def test_src_ranks_over_tests_and_db_client_over_readmeish(tmp_path):
    sql = 'import psycopg2\ncur.execute("SELECT a FROM t1")\n'
    ctx = _mk(
        tmp_path,
        {
            "src/app/db.py": sql,
            "tests/test_db.py": sql,
            "docs/readme_example.py": sql,
            "src/app/util.py": "def f():\n    return 1\n",
            "lib/plain_config.py": 'host = "localhost"\n',
        },
    )
    files = select_files(ctx, _doc(), AiSettings())
    paths = [f.path for f in files]
    assert paths[0] == "src/app/db.py"
    assert paths.index("src/app/db.py") < paths.index("tests/test_db.py")
    assert paths.index("src/app/db.py") < paths.index("docs/readme_example.py")
    assert paths.index("lib/plain_config.py") < paths.index("tests/test_db.py") or "lib/plain_config.py" in paths
    assert "src/app/util.py" not in paths
    assert paths == [f.path for f in select_files(ctx, _doc(), AiSettings())]  # deterministic


def test_files_cited_by_static_evidence_get_boosted(tmp_path):
    plain = "x = 1\n" * 3
    ctx = _mk(tmp_path, {"svc/a_config.py": plain, "svc/b_config.py": plain})
    base = [f.path for f in select_files(ctx, _doc(), AiSettings())]
    assert base == ["svc/a_config.py", "svc/b_config.py"]
    doc = _doc(instances=[DatabaseInstanceEntry(db_type="redis", evidence=[DocEvidence(path="svc/b_config.py", line=2)])])
    assert [f.path for f in select_files(ctx, doc, AiSettings())][0] == "svc/b_config.py"


def test_limits_are_respected(tmp_path):
    body = "import psycopg2\n" + "\n".join(f"# filler line {i}" for i in range(400))
    ctx = _mk(tmp_path, {f"src/m{i}.py": body for i in range(6)})
    files = select_files(ctx, _doc(), AiSettings(max_files=3, file_chars=500, max_chars=1100))
    assert len(files) <= 3
    assert all(len(f.excerpt) <= 500 for f in files)
    assert sum(len(f.excerpt) for f in files) <= 1100


def test_excerpt_windows_have_line_numbers_gaps_and_redaction():
    lines = [f"x{i} = {i}" for i in range(1, 41)]
    lines[9] = 'cur.execute("SELECT a FROM orders")'
    lines[29] = 'password = "hunter2hunter2"'
    lines[34] = "import psycopg2"
    ex = build_excerpt("\n".join(lines), 2500)
    assert "10: cur.execute(\"SELECT a FROM orders\")" in ex
    assert "8: x8 = 8" in ex and "12: x12 = 12" in ex and "13: x13" not in ex
    assert "\n...\n" in ex
    assert "35: import psycopg2" in ex
    assert "hunter2" not in ex  # redacted (line 30 is inside the psycopg window? ensure never leaks)
    assert build_excerpt("a = 1\nb = 2\n", 100).startswith("1: a = 1")  # fallback: first lines


def test_excerpt_prioritises_cited_lines():
    text = "\n".join(f"line{i}" for i in range(1, 101))
    ex = build_excerpt(text, 80, {77})
    assert "77: line77" in ex


# ---- map-reduce with a mocked client -----------------------------------------------------------------------
class FakeClient:
    def __init__(self, fail_modules=(), fail_merge=False, fail_all=False):
        self.calls = []
        self.last_error = None
        self.fail_modules, self.fail_merge, self.fail_all = set(fail_modules), fail_merge, fail_all

    @staticmethod
    def has_api_key():
        return True

    def complete_json(self, system_prompt, user_prompt, *, context_label="request", temperature=None, max_tokens=None):
        self.calls.append((context_label, temperature, user_prompt))
        self.max_tokens = max_tokens
        self.last_error = None
        if self.fail_all or (context_label.endswith("merge") and self.fail_merge) or any(
            context_label.endswith(f"module '{m}'") for m in self.fail_modules
        ):
            self.last_error = "boom"
            return None
        if context_label.endswith("merge"):
            return {
                "database_summary": "Merged.",
                "additional_tables": [
                    {"table": "orders", "path": "api/db.py", "line": 2, "quote": "SELECT a FROM orders"}
                ],
            }
        if "module 'worker'" in context_label:
            return {"tables": [{"table": "jobs", "path": "worker/q.py", "line": 2, "quote": "FROM jobs"}]}
        return {"tables": [{"table": "orders", "path": "api/db.py", "line": 2, "quote": "SELECT a FROM orders"}]}


def _project(tmp_path):
    return _mk(
        tmp_path,
        {
            "api/db.py": 'import psycopg2\ncur.execute("SELECT a FROM orders")\n',
            "worker/q.py": 'import psycopg2\ncur.execute("SELECT b FROM jobs")\n',
            "web/c.py": 'import redis\nr = redis.Redis(host="cache")\n',
        },
    )


def _refine(ctx, client, **cfg):
    return refine_with_ai_detailed(
        ctx, _doc(), TechnologyOverviewDoc(project="p"), client=client, settings=AiSettings(strategy="map-reduce", **cfg)
    )


def test_map_reduce_makes_n_map_calls_plus_one_merge(tmp_path):
    client = FakeClient()
    out = _refine(_project(tmp_path), client)
    labels = [c[0] for c in client.calls]
    assert len(labels) == 4 and labels[-1].endswith("merge")
    assert {l.split("module ")[1] for l in labels[:-1]} == {"'api'", "'web'", "'worker'"}
    assert all(c[1] == 0.0 for c in client.calls)  # temperature 0 on every call
    assert out.status == "applied" and out.db_doc.summary == "Merged."
    assert [t.table for t in out.db_doc.tables] == ["orders"] and out.report.verified == 1
    merge_prompt = client.calls[-1][2]
    assert "module_facts" in merge_prompt and "jobs" in merge_prompt


def test_map_reduce_partial_failure_continues_and_records(tmp_path):
    client = FakeClient(fail_modules=["worker"])
    out = _refine(_project(tmp_path), client)
    assert out.status == "applied"
    assert len(client.calls) == 4
    assert any("module 'worker' failed" in n for n in out.report.notes)
    assert "jobs" not in client.calls[-1][2].split("module_facts")[1]


def test_map_reduce_all_map_calls_fail_keeps_static(tmp_path):
    client = FakeClient(fail_all=True)
    ctx = _project(tmp_path)
    out = _refine(ctx, client)
    assert out.status == "failed" and "all 3 map calls failed" in out.error
    assert len(client.calls) == 3  # no merge call
    assert out.db_doc.tables == [] and out.db_doc.mode == "static"


def test_map_reduce_respects_max_calls(tmp_path):
    client = FakeClient()
    out = _refine(_project(tmp_path), client, max_calls=2)
    assert len(client.calls) == 3  # 2 map + merge
    assert any("skipped" in n for n in out.report.notes)


def test_map_reduce_merge_failure_falls_back_to_raw_facts(tmp_path):
    client = FakeClient(fail_merge=True)
    out = _refine(_project(tmp_path), client)
    assert out.status == "applied"
    assert {t.table for t in out.db_doc.tables} == {"orders", "jobs"}
    assert any("merge call failed" in n for n in out.report.notes)


def test_single_strategy_one_call_and_wrapper_tuple(tmp_path):
    client = FakeClient()
    ctx = _project(tmp_path)
    db, tech, status, err = refine_with_ai(ctx, _doc(), TechnologyOverviewDoc(project="p"), client=client, settings=AiSettings())
    assert status == "applied" and err is None and len(client.calls) == 1
    assert client.calls[0][1] == 0.0
    prompt = client.calls[0][2]
    assert "<<<EXCERPT id=1 path=" in prompt and "<<<END EXCERPT id=1>>>" in prompt
    assert "\n1: import" in prompt  # line-numbered excerpt
    assert prompt.rstrip().endswith("and nothing else.")  # final instruction last
    assert client.max_tokens == 4096
