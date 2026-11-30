from irides_prism.layout import ProjectLayoutResolver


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
