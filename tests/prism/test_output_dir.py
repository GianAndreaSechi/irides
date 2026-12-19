import subprocess
from unittest.mock import patch

from irides_prism import PrismOptions, run_prism
from irides_prism.models import PrOutcome
from irides_prism.vcs.git_workspace import _repo_dir_name_from_url


def _git(cwd, *args):
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def test_repo_dir_name_from_url():
    assert _repo_dir_name_from_url("https://github.com/org/checkout-service.git") == "checkout-service"
    assert _repo_dir_name_from_url("git@gitlab.com:group/sub/billing-api.git") == "billing-api"
    assert _repo_dir_name_from_url("https://github.com/org/my-repo/") == "my-repo"


def test_output_dir_nests_single_and_monorepo_projects(tmp_path):
    vault = tmp_path / "irides" / "prism"

    single_repo = tmp_path / "checkout-service"
    single_repo.mkdir()
    (single_repo / "requirements.txt").write_text("boto3\npsycopg2-binary\n", encoding="utf-8")

    mono_repo = tmp_path / "data-platform"
    (mono_repo / "etl").mkdir(parents=True)
    (mono_repo / "etl" / "pyproject.toml").write_text("[project]\nname='etl'\ndependencies=['pyspark']\n", encoding="utf-8")
    (mono_repo / "api").mkdir(parents=True)
    (mono_repo / "api" / "pyproject.toml").write_text("[project]\nname='api'\ndependencies=['fastapi']\n", encoding="utf-8")

    r_single = run_prism(PrismOptions(paths=[str(single_repo)], output_dir=str(vault)))
    assert r_single.ok is True
    assert (vault / "checkout-service" / "database.md").is_file()
    assert (vault / "checkout-service" / "technology.md").is_file()
    # Original repo root untouched when --output-dir is used without --open-pr
    assert not (single_repo / "database.md").exists()

    r_mono = run_prism(PrismOptions(paths=[str(mono_repo)], mode="monorepo", output_dir=str(vault)))
    assert r_mono.ok is True
    assert (vault / "data-platform" / "etl" / "database.md").is_file()
    assert (vault / "data-platform" / "etl" / "technology.md").is_file()
    assert (vault / "data-platform" / "api" / "database.md").is_file()
    assert (vault / "data-platform" / "api" / "technology.md").is_file()


def test_open_pr_with_output_dir_updates_repo_and_mirrors_to_vault(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    repo = tmp_path / "orders-svc"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    _git(repo, "checkout", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "requirements.txt").write_text("boto3\n", encoding="utf-8")
    _git(repo, "add", "requirements.txt")
    _git(repo, "commit", "-m", "init")
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "push", "-u", "origin", "main")

    vault = tmp_path / "irides" / "prism"
    fake_pr = PrOutcome(
        status="created",
        provider="github",
        branch="irides/docs-update",
        base_branch="main",
        url="https://github.com/acme/orders-svc/pull/1",
        commit_sha="sha1",
    )

    with patch("irides_prism.pipeline.runner.get_pr_provider") as mock_provider:
        mock_provider.return_value.open_or_update_pr.return_value = fake_pr
        report = run_prism(
            PrismOptions(
                paths=[str(repo)],
                output_dir=str(vault),
                open_pr=True,
                base_branch="main",
            )
        )

    assert report.ok is True
    assert report.pull_requests[0].status == "created"
    assert (repo / "database.md").is_file()
    assert (repo / "technology.md").is_file()
    assert (vault / "orders-svc" / "database.md").is_file()
    assert (vault / "orders-svc" / "technology.md").is_file()
