import pytest

from app.services.github_service import validate_repository


@pytest.mark.parametrize("owner,repo", [
    ("../etc", "repo"), ("owner", "../repo"), ("owner", "repo/name"),
    ("owner", ".."), ("https://evil.test", "repo"),
])
def test_rejects_invalid_repository_path_segments(owner, repo):
    with pytest.raises(ValueError):
        validate_repository(owner, repo)


def test_accepts_regular_repository():
    validate_repository("octo-org", "issue_pilot.ai")
