"""Git CLI wrapper supporting local non-Git dirs, local Git repos, and remote clones."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse


def is_git_url(target: str) -> bool:
    """Return True if target looks like a remote Git URL."""
    stripped = target.strip()
    return stripped.startswith(("https://", "http://", "ssh://", "git@"))


def _repo_dir_name_from_url(url: str) -> str:
    """Extract a safe directory name from a Git remote HTTPS/SSH URL."""
    cleaned = url.strip().rstrip("/")
    if ":" in cleaned and "://" not in cleaned:
        path_part = cleaned.split(":", 1)[1]
    else:
        path_part = urlparse(cleaned).path
    name = path_part.rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[:-4]
    sanitized = re.sub(r"[^A-Za-z0-9._\-]", "_", name).strip("._-")
    return sanitized or "repo"


def is_git_repo(path: Path) -> bool:
    """Return True if `path` resides inside a Git working tree."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "true"
    except OSError:
        return False


def _git_auth_header(remote_url: Optional[str]) -> Optional[str]:
    token = os.getenv("IRIDES_GIT_TOKEN")
    if not token and remote_url:
        lower = remote_url.lower()
        if "gitlab" in lower:
            token = os.getenv("GITLAB_TOKEN")
        elif "github" in lower:
            token = os.getenv("GITHUB_TOKEN")
    if not token:
        token = os.getenv("GITHUB_TOKEN") or os.getenv("GITLAB_TOKEN")
    if not token:
        return None
    user = "oauth2" if (remote_url and "gitlab" in remote_url.lower()) else "x-access-token"
    encoded = base64.b64encode(f"{user}:{token}".encode("utf-8")).decode("ascii")
    return f"AUTHORIZATION: basic {encoded}"


def _redact_auth(text: str) -> str:
    return re.sub(r"(?i)(AUTHORIZATION:\s*basic\s+)[A-Za-z0-9+/=]+", r"\1***", text)


def _run_git(
    args: List[str],
    *,
    cwd: Optional[Path] = None,
    auth_url: Optional[str] = None,
) -> str:
    cmd = ["git"]
    header = _git_auth_header(auth_url)
    if header and auth_url and auth_url.startswith(("http://", "https://")):
        parsed = urlparse(auth_url)
        scope = f"{parsed.scheme}://{parsed.netloc}/"
        cmd.extend(["-c", f"http.{scope}.extraheader={header}"])
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        err = _redact_auth((proc.stderr or proc.stdout or "git command failed").strip())
        raise RuntimeError(f"git {' '.join(args)} failed: {err}")
    return proc.stdout.strip()


PROTECTED_BRANCH_NAMES = frozenset(
    {"main", "master", "develop", "trunk", "production", "prod", "head"}
)

_INVALID_BRANCH_RE = re.compile(r"[\s\x00-\x1f\x7f~^:?*\[\\]")


def validate_pr_branch(branch: str, *, base_branch: Optional[str] = None) -> str:
    """Validate that `branch` is a safe, non-protected Git branch name for PR pushes."""
    if not isinstance(branch, str):
        raise ValueError("Invalid PR branch name: expected a string.")
    cleaned = branch.strip()
    if (
        not cleaned
        or cleaned != branch
        or cleaned.startswith(("-", "/"))
        or cleaned.endswith(("/", ".lock", "."))
        or ".." in cleaned
        or "@{" in cleaned
        or "//" in cleaned
        or _INVALID_BRANCH_RE.search(cleaned)
    ):
        raise ValueError(f"Invalid PR branch name: {branch!r}")
    if cleaned.lower() in PROTECTED_BRANCH_NAMES:
        raise ValueError(
            f"Refusing to use protected branch '{cleaned}' for automated PR commits/pushes. "
            "Specify a dedicated feature branch (e.g. 'irides/docs-update')."
        )
    if base_branch and cleaned.lower() == base_branch.strip().lower():
        raise ValueError(
            f"Refusing to use PR branch '{cleaned}' equal to base branch '{base_branch.strip()}'."
        )
    return cleaned


class GitWorkspace:
    """Context manager yielding a local repo directory for scanning and optional PR push."""

    def __init__(self, target: str):
        self.target = target
        self._temp_dir: Optional[tempfile.TemporaryDirectory[str]] = None
        self.repo_root: Path = Path(target)
        self.remote_url: Optional[str] = None
        self.is_remote = is_git_url(target)
        self.is_git = False

    def __enter__(self) -> "GitWorkspace":
        if self.is_remote:
            self._temp_dir = tempfile.TemporaryDirectory(prefix="irides_prism_")
            repo_name = _repo_dir_name_from_url(self.target)
            clone_dir = Path(self._temp_dir.name) / repo_name
            _run_git(["clone", "--depth", "1", self.target, str(clone_dir)], auth_url=self.target)
            self.repo_root = clone_dir.resolve()
            self.remote_url = self.target
            self.is_git = True
            return self

        local_path = Path(self.target).expanduser().resolve()
        if not local_path.is_dir():
            raise FileNotFoundError(f"Path not found: {self.target}")
        self.repo_root = local_path
        if is_git_repo(local_path):
            self.is_git = True
            top = _run_git(["rev-parse", "--show-toplevel"], cwd=local_path)
            self.repo_root = Path(top).resolve()
            try:
                self.remote_url = _run_git(["remote", "get-url", "origin"], cwd=self.repo_root)
            except RuntimeError:
                self.remote_url = None
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def ensure_clean(self) -> None:
        status = _run_git(["status", "--porcelain"], cwd=self.repo_root)
        if status:
            raise RuntimeError(
                f"Git working tree at '{self.repo_root}' has uncommitted changes. "
                "Commit or stash changes before running with --open-pr."
            )

    def detect_base_branch(self, explicit_base: Optional[str] = None) -> str:
        if explicit_base:
            return explicit_base
        try:
            sym = _run_git(["symbolic-ref", "refs/remotes/origin/HEAD"], cwd=self.repo_root)
            if "/" in sym:
                return sym.rsplit("/", 1)[-1]
        except RuntimeError:
            pass
        try:
            current = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo_root)
            if current and current != "HEAD":
                return current
        except RuntimeError:
            pass
        return "main"

    def prepare_branch(self, branch: str, base_branch: Optional[str] = None) -> str:
        if not self.is_git:
            raise RuntimeError(f"Directory '{self.repo_root}' is not a Git repository.")
        validate_pr_branch(branch, base_branch=base_branch)
        self.ensure_clean()
        resolved_base = self.detect_base_branch(base_branch)
        validate_pr_branch(branch, base_branch=resolved_base)
        _run_git(["check-ref-format", "--branch", branch], cwd=self.repo_root)
        # In shallow single-branch clones, populate the remote-tracking ref if the PR branch
        # already exists on origin so `--force-with-lease` can safely update existing PRs.
        if self.remote_url:
            try:
                _run_git(
                    [
                        "fetch",
                        "--depth",
                        "1",
                        "origin",
                        f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
                    ],
                    cwd=self.repo_root,
                    auth_url=self.remote_url,
                )
            except RuntimeError:
                pass
        current = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo_root)
        if current != branch:
            _run_git(["checkout", "-B", branch], cwd=self.repo_root)
        return resolved_base

    def commit_and_push(
        self,
        files: List[Path],
        branch: str,
        message: str,
        *,
        push: bool = True,
    ) -> Optional[str]:
        validate_pr_branch(branch)
        if not files:
            return None
        rel_files: List[str] = []
        for fpath in files:
            resolved = fpath.resolve()
            if resolved.is_relative_to(self.repo_root):
                rel_files.append(resolved.relative_to(self.repo_root).as_posix())
            else:
                rel_files.append(str(resolved))

        _run_git(["add", "--", *rel_files], cwd=self.repo_root)
        diff_proc = subprocess.run(
            ["git", "-C", str(self.repo_root), "diff", "--cached", "--quiet"],
            capture_output=True,
            check=False,
        )
        if diff_proc.returncode == 0:
            return None

        # Ensure git user identity is configured in isolated CI/temp environments
        for cfg_key, default_val in (("user.name", "irides-prism"), ("user.email", "irides-prism@users.noreply.github.com")):
            check = subprocess.run(
                ["git", "-C", str(self.repo_root), "config", "--get", cfg_key],
                capture_output=True,
                text=True,
                check=False,
            )
            if check.returncode != 0 or not check.stdout.strip():
                _run_git(["config", cfg_key, default_val], cwd=self.repo_root)

        _run_git(["commit", "-m", message], cwd=self.repo_root)
        sha = _run_git(["rev-parse", "HEAD"], cwd=self.repo_root)

        if push:
            if not self.remote_url:
                raise RuntimeError("Cannot push: repository has no 'origin' remote.")
            remote_ref_proc = subprocess.run(
                ["git", "-C", str(self.repo_root), "rev-parse", "--verify", f"refs/remotes/origin/{branch}"],
                capture_output=True,
                text=True,
                check=False,
            )
            expected_remote = remote_ref_proc.stdout.strip() if remote_ref_proc.returncode == 0 else ""
            lease = f"--force-with-lease=refs/heads/{branch}:{expected_remote}"
            _run_git(
                ["push", lease, "-u", "origin", branch],
                cwd=self.repo_root,
                auth_url=self.remote_url,
            )
        return sha
