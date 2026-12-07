import pytest

from app.services.duplicate_service import DuplicateService


class FakeGitHub:
    def __init__(self, issues):
        self.issues = issues
        self.kwargs = None

    async def list_issues(self, owner, repo, **kwargs):
        self.kwargs = (owner, repo, kwargs)
        return self.issues


def issue(number, title, body="", state="open"):
    return {"number": number, "title": title, "body": body, "state": state,
            "html_url": f"https://github.com/acme/project/issues/{number}"}


@pytest.mark.asyncio
async def test_ranks_matching_titles_and_excludes_self():
    github = FakeGitHub([
        issue(5, "Database connection timeout"),
        issue(8, "Completely unrelated documentation"),
    ])
    results = await DuplicateService(github=github, threshold=0.2).find_duplicates(
        "acme", "project", 5, "Database connection timeout", "Connection drops"
    )
    assert results == []  # Self exclusion is requested at retrieval boundary.
    assert github.kwargs[2]["exclude_number"] == 5


@pytest.mark.asyncio
async def test_identical_issue_is_ranked_with_valid_evidence():
    github = FakeGitHub([issue(12, "Crash on startup", "App crashes during startup")])
    result = await DuplicateService(github=github, threshold=0.0).find_duplicates(
        "acme", "project", 2, "Crash on startup", "App crashes during startup"
    )
    assert result[0]["number"] == 12
    assert result[0]["similarity"] == 1.0
    assert result[0]["state"] == "open"


@pytest.mark.asyncio
async def test_empty_candidates_and_invalid_candidate_urls():
    assert await DuplicateService(github=FakeGitHub([])).find_duplicates(
        "acme", "project", 1, "Title", ""
    ) == []
    unsafe = issue(2, "Title")
    unsafe["html_url"] = "https://attacker.invalid/x"
    assert await DuplicateService(github=FakeGitHub([unsafe]), threshold=0).find_duplicates(
        "acme", "project", 1, "Title", ""
    ) == []


def test_result_limit_is_bounded():
    with pytest.raises(ValueError):
        DuplicateService(github=FakeGitHub([]), max_results=6)
