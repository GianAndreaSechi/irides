# irides-prism: ignore-file
import time
from types import SimpleNamespace
from unittest.mock import patch

import litellm  # noqa: F401  (import cost must not count against the timing assertions)
import pytest

from irides_core.ai.agent import AgentBudget, ToolSpec, run_agent
from irides_prism import safe_regex
from irides_prism.llm.agent_tools import RepoTools, ToolError
from irides_prism.llm.agentic import validate_suggested_rules
from irides_prism.llm.outcomes import RefinementReport
from irides_prism.scan.detectors import ScanContext
from irides_prism.safe_regex import PatternError, compile_safe, regex_problem

SERAPH = [r"(?:a{1,50}){1,50}b", r"a{0,50}a{0,50}a{0,50}a{0,50}b", r"(?:x|a{1,50}){1,50}b", r"(?:a|a){1,50}b"]

needs_re2 = pytest.mark.skipif(not safe_regex.re2_available(), reason="google-re2 not installed")


@pytest.fixture
def big_repo(tmp_path):
    root = tmp_path / "big"
    root.mkdir()
    for i in range(300):
        (root / f"f{i}.txt").write_text(("a" * 299 + "!\n") * 40, encoding="utf-8")
    return root


@pytest.fixture(params=["re2", "substring"])
def engine(request, monkeypatch):
    if request.param == "re2":
        if not safe_regex.re2_available():
            pytest.skip("google-re2 not installed")
    else:
        monkeypatch.setattr(safe_regex, "re2", None)  # simulate a missing google-re2
    return request.param


@pytest.mark.parametrize("pattern", SERAPH)
def test_seraph_patterns_finish_fast_with_both_engines(big_repo, engine, pattern):
    tools = RepoTools(ScanContext(big_repo))
    t0 = time.monotonic()
    try:
        out = tools.grep({"pattern": pattern})
    except ToolError:
        out = "rejected"
    assert time.monotonic() - t0 < 2.0
    assert out == "rejected" or "(no matches)" in out or "a" in out
    if engine == "substring":  # never interpreted as a regex: no accidental match, hint for the model
        assert "plain text" in out and "no matches" in out


@needs_re2
def test_re2_runs_allowed_heavy_patterns_in_linear_time(big_repo):
    tools = RepoTools(ScanContext(big_repo), grep_time_budget=1.5)
    t0 = time.monotonic()
    out = tools.grep({"pattern": r"a{0,50}a{0,50}a{0,50}b"})
    assert time.monotonic() - t0 < 2.0 and "(no matches)" in out
    assert "f0.txt:1:" in tools.grep({"pattern": r"a+!$", "max_results": 1})


@needs_re2
def test_re2_semantics_and_engine():
    p = compile_safe(r"public\.\w+")
    assert p.engine == "re2" and p.search("x PUBLIC.Ledger y") and not p.search("nothing")
    assert compile_safe("plain text").engine == "substring" and compile_safe("plain text").literal


def test_substring_fallback_is_literal_and_never_uses_re(monkeypatch):
    monkeypatch.setattr(safe_regex, "re2", None)
    p = compile_safe(r"public\.\w+")
    assert p.engine == "substring" and p.degraded and not p.search("public.ledger")
    assert p.search(r"x PUBLIC\.\W+ y")  # literal, case-insensitive
    with patch("re.compile", side_effect=AssertionError("python re must not be used")), patch("re.search", side_effect=AssertionError):
        assert compile_safe("a(b").search("xA(Bx")


@pytest.mark.parametrize("pattern", ["", None, "x" * 201, "a\x00b"])
def test_compile_safe_rejects_invalid(pattern):
    with pytest.raises(PatternError):
        compile_safe(pattern)


@needs_re2
@pytest.mark.parametrize("pattern", [r"(a+)+$", r"(?:a|aa)+c", r"(a)\1", r"(?=a)b", "[", r"a*b*c*d*e", r"(?:ab{2,}){2,}"])
def test_regex_syntax_refused_with_re2(pattern):
    with pytest.raises(PatternError):
        compile_safe(pattern)


def test_static_validator_rules():
    assert regex_problem(r"(?:a{1,50}){1,50}b")
    assert regex_problem(r"(?:x|a{1,50}){1,50}b")
    assert regex_problem(r"(?:a|a){1,50}b") and "alternation" in regex_problem(r"(?:a|a){1,50}b")
    assert regex_problem(r"a{0,50}a{0,50}a{0,50}a{0,50}b")
    assert regex_problem(r"(a{2}){2}")  # repeat max>1 inside repeat max>1
    for ok in (r"\.execute\(", r"SELECT.*FROM\s\w", r"(foo|bar)_table", r"\w{1,100}", r"(?:ab)+", r"a?b?c?d?e?"):
        assert regex_problem(ok) is None, ok


def test_suggested_rules_catastrophic_do_not_hang(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("x = 1  # public.ledger_entries\n", encoding="utf-8")
    ctx = ScanContext(root)
    base = {"db_type": "athena", "path": "a.py", "line": 1, "quote": "public.ledger_entries"}
    report = RefinementReport()
    t0 = time.monotonic()
    rules = validate_suggested_rules(ctx, [{**base, "pattern": p} for p in SERAPH + [r"(a+)+$"]], report)
    assert time.monotonic() - t0 < 1.0 and rules == []


def test_suggested_rules_record_engine(tmp_path, monkeypatch):
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("x = 1  # public.ledger_entries\n", encoding="utf-8")
    ctx = ScanContext(root)
    item = {"db_type": "athena", "path": "a.py", "line": 1, "quote": "public.ledger_entries"}
    if safe_regex.re2_available():
        rules = validate_suggested_rules(ctx, [{**item, "pattern": r"public\.\w+"}], RefinementReport())
        assert rules[0]["engine"] == "re2"
    monkeypatch.setattr(safe_regex, "re2", None)
    report = RefinementReport()
    assert validate_suggested_rules(ctx, [{**item, "pattern": r"public\.\w+"}], report) == []  # cannot be validated without re2
    assert any("re2" in n for n in report.notes)
    rules = validate_suggested_rules(ctx, [{**item, "pattern": "public.ledger_entries"}], RefinementReport())
    assert rules[0]["engine"] == "substring"


def test_agent_wall_clock_honoured_by_slow_handler(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test-not-real")
    seen = {}

    def slow(args, deadline=None):
        seen["deadline"] = deadline
        while time.monotonic() < deadline + 5:  # would run long past the budget if it ignored the deadline
            time.sleep(0.01)
            if time.monotonic() > deadline:
                return "late"

    def stuck(args):  # does not even look at the deadline: abandoned by the hard cap
        time.sleep(3)

    call = SimpleNamespace(id="c", type="function", function=SimpleNamespace(name="slow", arguments="{}"))
    resp = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))], usage=None)
    for name, handler in (("slow", slow), ("stuck", stuck)):
        call.function.name = name
        tool = ToolSpec(name, "d", {"type": "object"}, handler)
        t0 = time.monotonic()
        with patch("litellm.completion", return_value=resp):
            res = run_agent("s", "u", [tool], budget=AgentBudget(timeout_seconds=0.5, max_steps=5))
        assert time.monotonic() - t0 < 1.5, name
        assert res.status == "timeout", (name, res.status)
    assert isinstance(seen["deadline"], float)


def test_grep_stops_at_agent_deadline(big_repo):
    tools = RepoTools(ScanContext(big_repo), grep_time_budget=60)
    t0 = time.monotonic()
    out = tools.grep({"pattern": "zzz-not-there"}, deadline=time.monotonic() - 1)
    assert time.monotonic() - t0 < 0.5 and "time budget" in out


def test_validator_fails_closed_without_sre_modules(monkeypatch):
    monkeypatch.setattr(safe_regex, "_sre_parse", None)
    monkeypatch.setattr(safe_regex, "_sre_constants", None)
    assert "only plain text" in regex_problem(r"a+b")
    assert "only plain text" in regex_problem("(abc)")
    if safe_regex.re2_available():
        with pytest.raises(PatternError):
            compile_safe(r"public\.\w+")  # regex syntax refused instead of run unvalidated
    assert compile_safe("plain text").search("some PLAIN TEXT here")  # literals still work


def test_load_sre_prefers_re_internals_and_falls_back(monkeypatch):
    parse, consts = safe_regex._load_sre()
    assert parse is not None and hasattr(consts, "MAX_REPEAT")
    import builtins

    real_import = builtins.__import__

    def no_re_internals(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "re" and fromlist and ("_parser" in fromlist or "_constants" in fromlist) and (globals or {}).get("__name__") == safe_regex.__name__:
            raise ImportError("simulated")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", no_re_internals)
    parse2, consts2 = safe_regex._load_sre()  # falls back to sre_parse / sre_constants
    assert parse2 is not None and hasattr(consts2, "MAX_REPEAT")

    def nothing(name, globals=None, locals=None, fromlist=(), level=0):
        if name in {"sre_parse", "sre_constants"} or (name == "re" and fromlist and ("_parser" in fromlist or "_constants" in fromlist) and (globals or {}).get("__name__") == safe_regex.__name__):
            raise ImportError("simulated")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", nothing)
    assert safe_regex._load_sre() == (None, None)
