"""Idempotent GitHub and GitLab Pull/Merge Request providers."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional

from ..models import PrOutcome


@dataclass(frozen=True)
class RemoteRepoInfo:
    provider: Literal["github", "gitlab"]
    host: str
    api_base: str
    repo_path: str
    owner: str
    name: str


def parse_remote_url(
    url: str,
    *,
    provider_override: Literal["auto", "github", "gitlab"] = "auto",
) -> RemoteRepoInfo:
    """Parse HTTPS or SSH Git remote URLs into GitHub/GitLab API metadata."""
    cleaned = url.strip()
    ssh_match = re.match(r"^git@([^:]+):(.+)$", cleaned)
    if ssh_match:
        host = ssh_match.group(1)
        path = ssh_match.group(2)
        scheme = "https"
    else:
        parsed = urllib.parse.urlparse(cleaned)
        if not parsed.netloc:
            raise ValueError(f"Unsupported Git remote URL: '{url}'")
        host = parsed.netloc.rsplit("@", 1)[-1]
        path = parsed.path.lstrip("/")
        scheme = parsed.scheme or "https"

    if path.endswith(".git"):
        path = path[:-4]
    path = path.strip("/")
    if "/" not in path:
        raise ValueError(f"Cannot extract owner/repository from remote URL: '{url}'")

    provider: Literal["github", "gitlab"]
    if provider_override in {"github", "gitlab"}:
        provider = provider_override  # type: ignore[assignment]
    elif "gitlab" in host.lower():
        provider = "gitlab"
    elif "github" in host.lower():
        provider = "github"
    else:
        raise ValueError(
            f"Cannot infer Git provider from host '{host}'. Pass --git-provider github|gitlab."
        )

    owner, name = path.rsplit("/", 1)
    if provider == "github":
        api_base = "https://api.github.com" if host.lower() == "github.com" else f"{scheme}://{host}/api/v3"
    else:
        api_base = f"{scheme}://{host}/api/v4"

    return RemoteRepoInfo(
        provider=provider,
        host=host,
        api_base=api_base,
        repo_path=path,
        owner=owner,
        name=name,
    )


def _http_json(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]] = None,
) -> Any:
    try:
        import httpx

        with httpx.Client(timeout=30.0) as client:
            resp = client.request(method, url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json() if resp.content else {}
    except ImportError:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        req_headers = {"Content-Type": "application/json", **headers}
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc


class PullRequestProvider(ABC):
    """Abstract interface for opening or updating a PR/MR idempotently."""

    @abstractmethod
    def open_or_update_pr(
        self,
        *,
        branch: str,
        base_branch: str,
        title: str,
        body: str,
        draft: bool = False,
        commit_sha: Optional[str] = None,
    ) -> PrOutcome:
        raise NotImplementedError


class GitHubPullRequestProvider(PullRequestProvider):
    def __init__(self, repo: RemoteRepoInfo, token: Optional[str] = None):
        self.repo = repo
        self.token = token or os.getenv("GITHUB_TOKEN") or os.getenv("IRIDES_GIT_TOKEN")
        if not self.token:
            raise ValueError("Missing GITHUB_TOKEN (or IRIDES_GIT_TOKEN) required to open a GitHub PR.")

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def open_or_update_pr(
        self,
        *,
        branch: str,
        base_branch: str,
        title: str,
        body: str,
        draft: bool = False,
        commit_sha: Optional[str] = None,
    ) -> PrOutcome:
        head_filter = urllib.parse.quote(f"{self.repo.owner}:{branch}", safe="")
        base_filter = urllib.parse.quote(base_branch, safe="")
        list_url = (
            f"{self.repo.api_base}/repos/{self.repo.repo_path}/pulls"
            f"?state=open&head={head_filter}&base={base_filter}"
        )
        existing = _http_json("GET", list_url, self._headers())
        if isinstance(existing, list) and existing:
            pr = existing[0]
            pr_number = pr["number"]
            patch_url = f"{self.repo.api_base}/repos/{self.repo.repo_path}/pulls/{pr_number}"
            updated = _http_json(
                "PATCH",
                patch_url,
                self._headers(),
                {"title": title, "body": body},
            )
            return PrOutcome(
                status="updated",
                provider="github",
                branch=branch,
                base_branch=base_branch,
                url=updated.get("html_url") or pr.get("html_url"),
                commit_sha=commit_sha,
            )

        create_url = f"{self.repo.api_base}/repos/{self.repo.repo_path}/pulls"
        created = _http_json(
            "POST",
            create_url,
            self._headers(),
            {
                "title": title,
                "head": branch,
                "base": base_branch,
                "body": body,
                "draft": draft,
            },
        )
        return PrOutcome(
            status="created",
            provider="github",
            branch=branch,
            base_branch=base_branch,
            url=created.get("html_url"),
            commit_sha=commit_sha,
        )


class GitLabMergeRequestProvider(PullRequestProvider):
    def __init__(self, repo: RemoteRepoInfo, token: Optional[str] = None):
        self.repo = repo
        self.token = token or os.getenv("GITLAB_TOKEN") or os.getenv("IRIDES_GIT_TOKEN")
        if not self.token:
            raise ValueError("Missing GITLAB_TOKEN (or IRIDES_GIT_TOKEN) required to open a GitLab MR.")

    def _headers(self) -> Dict[str, str]:
        return {"PRIVATE-TOKEN": self.token}  # type: ignore[dict-item]

    def open_or_update_pr(
        self,
        *,
        branch: str,
        base_branch: str,
        title: str,
        body: str,
        draft: bool = False,
        commit_sha: Optional[str] = None,
    ) -> PrOutcome:
        project_id = urllib.parse.quote(self.repo.repo_path, safe="")
        src = urllib.parse.quote(branch, safe="")
        tgt = urllib.parse.quote(base_branch, safe="")
        list_url = (
            f"{self.repo.api_base}/projects/{project_id}/merge_requests"
            f"?state=opened&source_branch={src}&target_branch={tgt}"
        )
        existing = _http_json("GET", list_url, self._headers())
        effective_title = f"Draft: {title}" if draft and not title.startswith("Draft:") else title

        if isinstance(existing, list) and existing:
            mr = existing[0]
            iid = mr["iid"]
            update_url = f"{self.repo.api_base}/projects/{project_id}/merge_requests/{iid}"
            updated = _http_json(
                "PUT",
                update_url,
                self._headers(),
                {"title": effective_title, "description": body},
            )
            return PrOutcome(
                status="updated",
                provider="gitlab",
                branch=branch,
                base_branch=base_branch,
                url=updated.get("web_url") or mr.get("web_url"),
                commit_sha=commit_sha,
            )

        create_url = f"{self.repo.api_base}/projects/{project_id}/merge_requests"
        created = _http_json(
            "POST",
            create_url,
            self._headers(),
            {
                "source_branch": branch,
                "target_branch": base_branch,
                "title": effective_title,
                "description": body,
            },
        )
        return PrOutcome(
            status="created",
            provider="gitlab",
            branch=branch,
            base_branch=base_branch,
            url=created.get("web_url"),
            commit_sha=commit_sha,
        )


def get_pr_provider(
    remote_url: str,
    *,
    provider_override: Literal["auto", "github", "gitlab"] = "auto",
) -> PullRequestProvider:
    info = parse_remote_url(remote_url, provider_override=provider_override)
    if info.provider == "github":
        return GitHubPullRequestProvider(info)
    return GitLabMergeRequestProvider(info)
