from irides_prism.scan.layout import ProjectLayoutResolver


def test_layout_single_mode(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    sub = tmp_path / "subpkg"
    sub.mkdir()
    (sub / "package.json").write_text('{"name":"sub"}', encoding="utf-8")

    targets = ProjectLayoutResolver().resolve(tmp_path, mode="single")
    assert len(targets) == 1
    assert targets[0].relative_path == "."
    assert targets[0].root_path == tmp_path.resolve()


def test_layout_auto_detects_monorepo_and_respects_iridesignore(tmp_path):
    for svc in ("api", "worker", "ignored-svc"):
        d = tmp_path / svc
        d.mkdir()
        (d / "pyproject.toml").write_text(f"[project]\nname='{svc}'\n", encoding="utf-8")
    (tmp_path / ".iridesignore").write_text("ignored-svc\n", encoding="utf-8")

    targets = ProjectLayoutResolver().resolve(tmp_path, mode="auto")
    rels = [t.relative_path for t in targets]
    assert rels == ["api", "worker"]


def test_layout_explicit_project_dirs(tmp_path):
    (tmp_path / "svc-a").mkdir()
    (tmp_path / "svc-b").mkdir()
    targets = ProjectLayoutResolver().resolve(tmp_path, project_dirs=["svc-b"])
    assert [t.project_id for t in targets] == ["svc-b"]
    assert [t.relative_path for t in targets] == ["svc-b"]


def _touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_discover_dockerfile_variant(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    _touch(tmp_path / "svc" / "Dockerfile.workflow-trigger")
    _touch(tmp_path / "other" / "api.Dockerfile")
    found, _ = _discover_subprojects(tmp_path, [], max_depth=3)
    assert found == sorted([tmp_path.resolve() / "svc", tmp_path.resolve() / "other"])


def test_discover_hoists_container_dirs(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    base = tmp_path / "reports" / "pipeline"
    for w in ("detail-worker", "enqueue-worker", "summary-worker"):
        _touch(base / w / "src" / "requirements.txt")
        _touch(base / w / "docker" / "Dockerfile")
        _touch(base / w / "ci" / "x.txt")
    _touch(base / "detail-worker" / "src" / "requirements-dev.txt")
    _touch(base / "workflow-trigger" / "Dockerfile.workflow-trigger")
    _touch(tmp_path / "reports" / "data-api" / "requirements.txt")

    root = tmp_path.resolve()
    found, _ = _discover_subprojects(tmp_path, [], max_depth=5)
    rel = [p.relative_to(root).as_posix() for p in found]
    b = "reports/pipeline/"
    assert rel == sorted(
        [
            b + "detail-worker",
            b + "enqueue-worker",
            b + "summary-worker",
            b + "workflow-trigger",
            "reports/data-api",
        ]
    )

    targets = ProjectLayoutResolver().resolve(tmp_path, mode="monorepo")
    assert sorted(t.relative_path for t in targets) == rel


def test_resolver_max_depth_limits_discovery(tmp_path):
    import pytest

    _touch(tmp_path / "a" / "pyproject.toml")
    _touch(tmp_path / "b" / "c" / "d" / "pyproject.toml")
    _touch(tmp_path / "e" / "f" / "g" / "h" / "pyproject.toml")
    resolver = ProjectLayoutResolver()

    shallow = resolver.resolve(tmp_path, mode="monorepo", max_depth=2)
    assert [t.relative_path for t in shallow] == ["a"]

    default = resolver.resolve(tmp_path, mode="monorepo")
    assert sorted(t.relative_path for t in default) == ["a", "b/c/d", "e/f/g/h"]

    with pytest.raises(ValueError):
        resolver.resolve(tmp_path, mode="monorepo", max_depth=9)


def test_top_level_app_not_hoisted_to_repo_root(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    _touch(tmp_path / "app" / "pyproject.toml")
    assert _discover_subprojects(tmp_path, [], max_depth=3)[0] == [tmp_path.resolve() / "app"]


def test_normal_package_unaffected(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    _touch(tmp_path / "packages" / "api" / "pyproject.toml")
    assert _discover_subprojects(tmp_path, [], max_depth=3)[0] == [
        tmp_path.resolve() / "packages" / "api"
    ]


# ------------------------------------------------------------------ skipped-directory diagnostics
def test_diagnostics_reports_code_dir_beyond_depth_limit(tmp_path):
    _touch(tmp_path / "a" / "pyproject.toml")
    _touch(tmp_path / "x" / "y" / "deep" / "main.py")
    targets, skipped = ProjectLayoutResolver().resolve_with_diagnostics(
        tmp_path, mode="monorepo", max_depth=2
    )
    assert [t.relative_path for t in targets] == ["a"]
    assert [(s.path.relative_to(tmp_path.resolve()).as_posix(), s.reason) for s in skipped] == [
        ("x/y/deep", "depth_limit")
    ]


def test_diagnostics_ignores_non_code_dirs(tmp_path):
    _touch(tmp_path / "a" / "pyproject.toml")
    _touch(tmp_path / "x" / "y" / "notes" / "readme.md")
    _, skipped = ProjectLayoutResolver().resolve_with_diagnostics(tmp_path, mode="monorepo", max_depth=2)
    assert skipped == []


def test_diagnostics_none_in_auto_mode_with_root_marker(tmp_path):
    _touch(tmp_path / "pyproject.toml")
    _touch(tmp_path / "x" / "y" / "deep" / "main.py")
    targets, skipped = ProjectLayoutResolver().resolve_with_diagnostics(tmp_path, mode="auto", max_depth=2)
    assert [t.relative_path for t in targets] == ["."]
    assert skipped == []


def test_diagnostics_skip_excluded_and_ignored_dirs(tmp_path):
    _touch(tmp_path / "a" / "pyproject.toml")
    _touch(tmp_path / "x" / "y" / "node_modules" / "main.js")
    _touch(tmp_path / "x" / "y" / "gen" / "main.py")
    _touch(tmp_path / ".iridesignore", "gen\n")
    _, skipped = ProjectLayoutResolver().resolve_with_diagnostics(tmp_path, mode="monorepo", max_depth=2)
    assert skipped == []


def test_looks_like_code_heuristics(tmp_path):
    from irides_prism.scan.layout import _looks_like_code

    _touch(tmp_path / "with_src" / "src" / "x.txt")
    _touch(tmp_path / "with_file" / "a.go")
    _touch(tmp_path / "child_req" / "sub" / "requirements-dev.txt")
    _touch(tmp_path / "docs_only" / "a.md")
    assert _looks_like_code(tmp_path / "with_src")
    assert _looks_like_code(tmp_path / "with_file")
    assert _looks_like_code(tmp_path / "child_req")
    assert not _looks_like_code(tmp_path / "docs_only")


def test_format_skipped_warnings_caps_output(tmp_path):
    from irides_prism.scan.layout import SkippedDirectory, format_skipped_warnings

    skipped = [SkippedDirectory(path=tmp_path / f"d{i}", reason="depth_limit") for i in range(25)]
    lines = format_skipped_warnings(skipped, tmp_path, 3)
    assert len(lines) == 21
    assert lines[0] == "Subproject discovery skipped 'd0': depth limit 3 reached (raise --max-depth or pass --project-dir)"
    assert lines[-1] == "... and 5 more directories skipped by the depth limit"
    assert len(format_skipped_warnings(skipped[:20], tmp_path, 3)) == 20


def test_run_prism_warns_about_depth_limited_dirs(tmp_path):
    from irides_prism import PrismOptions, run_prism

    repo = tmp_path / "repo"
    _touch(repo / "a" / "pyproject.toml", "[project]\nname='a'\n")
    _touch(repo / "b" / "pyproject.toml", "[project]\nname='b'\n")
    _touch(repo / "x" / "y" / "deep" / "main.py", "print(1)\n")
    report = run_prism(
        PrismOptions(
            paths=[str(repo)], mode="monorepo", max_depth=2, dry_run=True,
            output_dir=str(tmp_path / "out"), save_metadata=False, export_markdown=False, export_okf=False,
        )
    )
    assert any(
        "Subproject discovery skipped 'x/y/deep': depth limit 2 reached" in w for w in report.warnings
    )


# ------------------------------------------------------------------ max_depth boundary / container hoisting
def _rels(tmp_path, paths):
    root = tmp_path.resolve()
    return [p.relative_to(root).as_posix() for p in paths]


def test_boundary_worker_with_marker_in_src_is_discovered(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    _touch(tmp_path / "a" / "worker" / "src" / "requirements.txt")
    found, skipped = _discover_subprojects(tmp_path, [], max_depth=2, collect_skipped=True)
    assert _rels(tmp_path, found) == ["a/worker"]
    assert skipped == []


def test_boundary_worker_with_marker_in_docker_is_discovered(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    _touch(tmp_path / "a" / "worker" / "docker" / "Dockerfile")
    found, skipped = _discover_subprojects(tmp_path, [], max_depth=2, collect_skipped=True)
    assert _rels(tmp_path, found) == ["a/worker"]
    assert skipped == []


def test_skipped_reports_parent_not_container_child(tmp_path):
    _touch(tmp_path / "a" / "pyproject.toml")
    # worker at depth 3 > max_depth 2, code-looking, no marker anywhere
    _touch(tmp_path / "x" / "y" / "worker" / "src" / "main.py")
    _touch(tmp_path / "x" / "y" / "worker" / "docker" / "run.py")
    _, skipped = ProjectLayoutResolver().resolve_with_diagnostics(tmp_path, mode="monorepo", max_depth=2)
    assert _rels(tmp_path, [s.path for s in skipped]) == ["x/y/worker"]

    # worker exactly at the limit without marker: still the worker, never src/docker
    _touch(tmp_path / "p" / "w2" / "src" / "main.py")
    _touch(tmp_path / "p" / "w2" / "docker" / "run.py")
    _, skipped = ProjectLayoutResolver().resolve_with_diagnostics(tmp_path, mode="monorepo", max_depth=2)
    rels = _rels(tmp_path, [s.path for s in skipped])
    assert "p/w2" in rels
    assert not any(r.endswith(("/src", "/docker")) for r in rels)


def test_skipped_candidates_suppressed_after_later_sibling_hoists_parent(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    # ``ci`` sorts before ``src``: it is recorded as a candidate before ``src`` hoists the parent
    _touch(tmp_path / "a" / "worker" / "ci" / "pipeline.py")
    _touch(tmp_path / "a" / "worker" / "src" / "requirements.txt")
    found, skipped = _discover_subprojects(tmp_path, [], max_depth=2, collect_skipped=True)
    assert _rels(tmp_path, found) == ["a/worker"]
    assert skipped == []


def test_collect_skipped_false_returns_no_diagnostics(tmp_path):
    from irides_prism.scan.layout import _discover_subprojects

    _touch(tmp_path / "x" / "y" / "deep" / "main.py")
    assert _discover_subprojects(tmp_path, [], max_depth=2) == ([], [])


def test_resolve_with_diagnostics_rejects_max_depth_zero(tmp_path):
    import pytest

    with pytest.raises(ValueError):
        ProjectLayoutResolver().resolve_with_diagnostics(tmp_path, mode="monorepo", max_depth=0)


def test_subfolder_with_only_mjs_worker_is_not_a_subproject(tmp_path):
    """Preserved behaviour: layout.py ``CODE_FILE_EXTENSIONS`` is intentionally unchanged (by user decision),
    so a folder holding only ``worker.mjs`` (no manifest) is not discovered as a subproject, while sibling
    folders with a marker are. The ``.mjs/.cjs/.mts/.cts`` suffixes only matter for file scanning, not discovery."""
    from irides_prism.scan.layout import CODE_FILE_EXTENSIONS, _discover_subprojects, _looks_like_code

    _touch(tmp_path / "api" / "package.json", "{}")
    _touch(tmp_path / "jobs" / "worker.mjs", "export {};\n")

    assert not {".mjs", ".cjs", ".mts", ".cts"} & CODE_FILE_EXTENSIONS
    assert not _looks_like_code(tmp_path / "jobs")
    found, skipped = _discover_subprojects(tmp_path, [], max_depth=3)
    assert found == [tmp_path.resolve() / "api"]
    assert skipped == []
    targets = ProjectLayoutResolver().resolve(tmp_path, mode="monorepo")
    assert [t.relative_path for t in targets] == ["api"]
