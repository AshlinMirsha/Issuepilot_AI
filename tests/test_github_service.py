import httpx
import pytest

from app.services.github_service import GitHubService, github_retry_after, validate_repository


@pytest.mark.parametrize("owner,repo", [
    ("../etc", "repo"), ("owner", "../repo"), ("owner", "repo/name"),
    ("owner", ".."), ("https://evil.test", "repo"),
])
def test_rejects_invalid_repository_path_segments(owner, repo):
    with pytest.raises(ValueError):
        validate_repository(owner, repo)


def test_accepts_regular_repository():
    validate_repository("octo-org", "issue_pilot.ai")


@pytest.mark.asyncio
async def test_rate_limited_github_request_returns_without_retrying(monkeypatch):
    calls = []

    async def get(_client, url, **kwargs):
        calls.append(url)
        return httpx.Response(403, request=httpx.Request("GET", url), headers={"Retry-After": "12"})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    with pytest.raises(httpx.HTTPStatusError) as problem:
        await GitHubService().repository("octo-org", "issue_pilot.ai")
    assert len(calls) == 1
    assert github_retry_after(problem.value.response) == 12
    assert github_retry_after(httpx.Response(404, headers={"X-RateLimit-Remaining": "0"})) is None
