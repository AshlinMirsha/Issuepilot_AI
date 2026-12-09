"""Read-only GitHub API client with fixed endpoints and bounded pagination."""
import asyncio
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


class GitHubService:
    def __init__(self, *, use_service_token: bool = False) -> None:
        self.timeout = httpx.Timeout(settings.REQUEST_TIMEOUT)
        self.use_service_token = use_service_token

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.use_service_token and settings.GITHUB_TOKEN:
            headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN.get_secret_value()}"
        return headers

    async def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        # Only URLs built from validated path segments under this fixed origin are passed here.
        for attempt in range(3):
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                response = await client.get(url, params=params, headers=self._headers())
            if response.status_code == 429 or (response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0"):
                if attempt == 2:
                    response.raise_for_status()
                try:
                    delay = max(0.0, float(response.headers.get("Retry-After", "1")))
                except ValueError:
                    try:
                        reset_at = float(response.headers.get("X-RateLimit-Reset", "0"))
                        delay = max(0.0, reset_at - time.time()) or 1.0
                    except ValueError:
                        delay = 1.0
                # Never hammer a rate limited endpoint; long reset windows fail fast.
                if delay > 30:
                    response.raise_for_status()
                delay = min(30.0, delay)
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 500 and attempt < 2:
                await asyncio.sleep(0.25 * (attempt + 1))
                continue
            response.raise_for_status()
            return response
        raise RuntimeError("GitHub request failed")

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

    async def list_issues(self, owner: str, repo: str, *, exclude_number: int | None = None, state: str = "all", max_pages: int = 3, per_page: int = 100) -> list[dict]:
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
            if len(items) < per_page:
                break
        return found
