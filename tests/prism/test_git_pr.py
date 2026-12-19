import subprocess
from unittest.mock import patch

import pytest

from irides_prism import PrismOptions, run_prism
from irides_prism.vcs import validate_pr_branch
from irides_prism.vcs.pr_provider import (
    GitHubPullRequestProvider,
    GitLabMergeRequestProvider,
    parse_remote_url,
)


def _git(cwd, *args):
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def test_parse_remote_url_github_and_gitlab():
    gh = parse_remote_url("git@github.com:acme/checkout.git")
    assert gh.provider == "github"
    assert gh.api_base == "https://api.github.com"
    assert gh.repo_path == "acme/checkout"

    gl = parse_remote_url("https://gitlab.example.com/group/sub/repo.git")
    assert gl.provider == "gitlab"
    assert gl.api_base == "https://gitlab.example.com/api/v4"
    assert gl.repo_path == "group/sub/repo"


def test_github_and_gitlab_pr_idempotent_create_and_update(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    monkeypatch.setenv("GITLAB_TOKEN", "glpat-test")

    gh_info = parse_remote_url("https://github.com/acme/service.git")
    gh = GitHubPullRequestProvider(gh_info)

    with patch(
        "irides_prism.vcs.pr_provider._http_json",
        side_effect=[[], {"html_url": "https://github.com/acme/service/pull/10"}],
    ):
        created = gh.open_or_update_pr(
            branch="irides/docs-update",
            base_branch="main",
            title="docs",
            body="body",
            commit_sha="abc",
        )
    assert created.status == "created"
    assert created.url == "https://github.com/acme/service/pull/10"

    with patch(
        "irides_prism.vcs.pr_provider._http_json",
        side_effect=[[{"number": 10, "html_url": "https://github.com/acme/service/pull/10"}], {"html_url": "https://github.com/acme/service/pull/10"}],
    ):
        updated = gh.open_or_update_pr(
            branch="irides/docs-update",
            base_branch="main",
            title="docs",
            body="body",
            commit_sha="def",
        )
    assert updated.status == "updated"

    gl_info = parse_remote_url("https://gitlab.com/acme/group/service.git")
    gl = GitLabMergeRequestProvider(gl_info)
    with patch(
        "irides_prism.vcs.pr_provider._http_json",
        side_effect=[[], {"web_url": "https://gitlab.com/acme/group/service/-/merge_requests/5"}],
    ):
        mr = gl.open_or_update_pr(
            branch="irides/docs-update",
            base_branch="main",
            title="docs",
            body="body",
            commit_sha="abc",
        )
    assert mr.status == "created"
    assert mr.provider == "gitlab"


def test_git_end_to_end_local_repo_commit_push_and_noop_second_run(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    repo = tmp_path / "work"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    _git(repo, "checkout", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "requirements.txt").write_text("boto3\nfastapi\n", encoding="utf-8")
    _git(repo, "add", "requirements.txt")
    _git(repo, "commit", "-m", "init")
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-u", "origin", "main")

    mock_provider = type(
        "MockProvider",
        (),
        {
            "open_or_update_pr": lambda self, **kw: type(
                "Obj",
                (),
                {},
            )()
        },
    )
    from irides_prism.models import PrOutcome

    fake_pr = PrOutcome(
        status="created",
        provider="github",
        branch="irides/docs-update",
        base_branch="main",
        url="https://github.com/acme/work/pull/1",
        commit_sha="sha1",
    )

    with patch("irides_prism.pipeline.runner.get_pr_provider") as mock_get_provider:
        mock_get_provider.return_value.open_or_update_pr.return_value = fake_pr
        report1 = run_prism(PrismOptions(paths=[str(repo)], open_pr=True, base_branch="main"))

    assert report1.ok is True
    assert report1.pull_requests[0].status == "created"
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "irides/docs-update"
    # Bare remote received the branch
    branches = _git(bare, "branch", "--list", "irides/docs-update")
    assert "irides/docs-update" in branches

    # Second run on unchanged repo skips commit & PR
    report2 = run_prism(PrismOptions(paths=[str(repo)], open_pr=True, base_branch="main"))
    assert report2.ok is True
    assert report2.pull_requests[0].status == "no_changes"

    # Updating an existing remote PR branch from a fresh shallow clone works via --force-with-lease
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", f"file://{bare}", str(shallow)],
        check=True,
        capture_output=True,
    )
    _git(shallow, "config", "user.name", "Test")
    _git(shallow, "config", "user.email", "test@example.com")
    (shallow / "requirements.txt").write_text("boto3\nfastapi\nredis\n", encoding="utf-8")
    _git(shallow, "add", "requirements.txt")
    _git(shallow, "commit", "-m", "add redis")

    with patch("irides_prism.pipeline.runner.get_pr_provider") as mock_get_provider:
        mock_get_provider.return_value.open_or_update_pr.return_value = fake_pr
        report3 = run_prism(PrismOptions(paths=[str(shallow)], open_pr=True, base_branch="main"))

    assert report3.ok is True
    assert report3.pull_requests[0].status == "created"


@pytest.mark.parametrize(
    "bad_branch",
    [
        "main",
        "MAIN",
        "master",
        "develop",
        "HEAD",
        "production",
        "prod",
        "trunk",
        "",
        " ",
        "-f",
        "--mirror",
        "irides/..bad",
        "irides/bad.lock",
        "irides/with space",
        "/leading",
        "trailing/",
    ],
)
def test_validate_pr_branch_rejects_protected_and_malformed(bad_branch):
    with pytest.raises(ValueError):
        validate_pr_branch(bad_branch)


def test_open_pr_refuses_protected_or_base_branch_without_pushing(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    repo = tmp_path / "work"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    _git(repo, "checkout", "-b", "release-2026")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "requirements.txt").write_text("psycopg2\n", encoding="utf-8")
    _git(repo, "add", "requirements.txt")
    _git(repo, "commit", "-m", "init")
    initial_sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-u", "origin", "release-2026")

    # Protected name ("main") refused
    rep_main = run_prism(PrismOptions(paths=[str(repo)], open_pr=True, branch="main"))
    assert rep_main.ok is False
    assert rep_main.pull_requests[0].status == "failed"
    assert "protected branch" in (rep_main.pull_requests[0].message or "").lower()

    # Custom base branch equal to target branch refused
    rep_same = run_prism(
        PrismOptions(paths=[str(repo)], open_pr=True, branch="release-2026", base_branch="release-2026")
    )
    assert rep_same.ok is False
    assert rep_same.pull_requests[0].status == "failed"

    # Remote was never touched
    assert _git(bare, "rev-parse", "refs/heads/release-2026") == initial_sha
    assert _git(bare, "branch", "--list", "main") == ""
