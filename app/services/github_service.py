"""Read-only GitHub API client with fixed endpoints and bounded pagination."""
import asyncio
import math
import re
import time

import httpx

from app.config import settings


OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
API_ROOT = "https://api.github.com"


def validate_repository(owner: str, repo: str) -> None:
    if not OWNER_RE.fullmatch(owner) or not REPO_RE.fullmatch(repo) or repo in {".", ".."}:
        raise ValueError("Invalid GitHub repository")


def github_retry_after(response: httpx.Response) -> int | None:
    if response.status_code not in {403, 429}:
        return None
    retry_after = response.headers.get("Retry-After", "")
    if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) <= 9:
        return max(1, int(retry_after))
    if response.headers.get("X-RateLimit-Remaining") == "0":
        reset = response.headers.get("X-RateLimit-Reset", "")
        if reset.isascii() and reset.isdecimal() and len(reset) <= 12:
            return max(1, math.ceil(int(reset) - time.time()))
        return 60
    if response.status_code == 429:
        return 60
    try:
        data = response.json()
    except ValueError:
        return None
    if isinstance(data, dict) and "rate limit" in str(data.get("message", "")).casefold():
        return 60
    return None


class GitHubService:
    def __init__(self, *, token: str | None = None) -> None:
        self.timeout = httpx.Timeout(settings.REQUEST_TIMEOUT)
        self.token = token

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        # Only URLs built from validated path segments under this fixed origin are passed here.
        for attempt in range(3):
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                response = await client.get(url, params=params, headers=self._headers())
            if response.status_code >= 500 and attempt < 2:
                await asyncio.sleep(0.25 * (attempt + 1))
                continue
            response.raise_for_status()
            return response
        raise RuntimeError("GitHub request failed")

    async def user(self) -> tuple[dict, set[str] | None]:
        response = await self._get(f"{API_ROOT}/user")
        scopes = response.headers.get("X-OAuth-Scopes")
        return response.json(), {scope.strip() for scope in scopes.split(",")} if scopes is not None else None

    async def repositories(self, page: int) -> tuple[list[dict], bool]:
        response = await self._get(f"{API_ROOT}/user/repos", {
            "page": page, "per_page": 100, "affiliation": "owner,collaborator,organization_member",
            "sort": "full_name", "direction": "asc",
        })
        return response.json(), "next" in response.links

    async def repository(self, owner: str, repo: str) -> dict:
        validate_repository(owner, repo)
        return (await self._get(f"{API_ROOT}/repos/{owner}/{repo}")).json()

    async def issue_page(self, owner: str, repo: str, *, page: int, state: str,
                         query: str = "") -> tuple[list[dict], bool]:
        validate_repository(owner, repo)
        params = {"page": page, "per_page": 50, "sort": "created", "direction": "desc"}
        repo_url = f"{API_ROOT}/repos/{owner}/{repo}"
        if re.fullmatch(r"#?[1-9][0-9]{0,9}", query):
            try:
                issue = await self.get_issue(owner, repo, int(query.lstrip("#")))
            except ValueError:  # GitHub uses the same resource path for pull requests.
                return [], False
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    return [], False
                raise
            return ([issue] if state in {"all", issue.get("state")} else []), False
        if query:
            words = query.replace('"', ' ').replace('\\', ' ').split()
            if not words:
                return [], False
            terms = f'repo:{owner}/{repo} is:issue "{" ".join(words)}" in:title,body'
            if state != "all":
                terms += f" is:{state}"
            response = await self._get(f"{API_ROOT}/search/issues", {**params, "q": terms})
            items = [item for item in response.json()["items"]
                     if item.get("repository_url", "").casefold() == repo_url.casefold()]
        else:
            response = await self._get(f"{repo_url}/issues", {**params, "state": state})
            items = response.json()
        return [item for item in items if "pull_request" not in item], "next" in response.links

    async def get_issue(self, owner: str, repo: str, issue_number: int) -> dict:
        validate_repository(owner, repo)
        if not isinstance(issue_number, int) or isinstance(issue_number, bool) or issue_number < 1:
            raise ValueError("Invalid issue number")
        response = await self._get(f"{API_ROOT}/repos/{owner}/{repo}/issues/{issue_number}")
        try:
            issue = response.json()
        except ValueError:
            raise RuntimeError("Invalid GitHub API response") from None
        if not isinstance(issue, dict) or "pull_request" in issue:
            raise ValueError("GitHub resource is not an issue")
        return issue

    async def list_issues(self, owner: str, repo: str, *, exclude_number: int | None = None,
                          state: str = "all", max_pages: int = 3, per_page: int = 100,
                          first_only: bool = False) -> list[dict]:
        validate_repository(owner, repo)
        if state not in {"all", "open", "closed"} or not 1 <= max_pages <= 5 or not 1 <= per_page <= 100:
            raise ValueError("Invalid pagination limits")
        found: list[dict] = []
        for page in range(1, max_pages + 1):
            response = await self._get(
                f"{API_ROOT}/repos/{owner}/{repo}/issues",
                {"state": state, "per_page": per_page, "page": page, "sort": "updated", "direction": "desc"},
            )
            try:
                items = response.json()
            except ValueError:
                raise RuntimeError("Invalid GitHub API response") from None
            if not isinstance(items, list):
                raise RuntimeError("Invalid GitHub API response")
            for item in items:
                if not isinstance(item, dict) or "pull_request" in item or item.get("number") == exclude_number:
                    continue
                if item.get("state") not in {"open", "closed"}:
                    continue
                found.append(item)
                if first_only:
                    return found
            if len(items) < per_page:
                break
        return found
