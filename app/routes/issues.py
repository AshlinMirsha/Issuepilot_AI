import httpx

from fastapi import APIRouter, HTTPException, Path

from app.services.github_service import GitHubService
from app.services.triage_service import TriageService
from app.schemas.triage import TriageResult

router = APIRouter(
    prefix="/issues",
    tags=["Issues"]
)

@router.post(
    "/{owner}/{repo}/{issue_number}/triage",
    response_model=TriageResult
)
async def triage_issue(
    owner: str = Path(
        pattern=r"^[A-Za-z0-9-]{1,39}$"
    ),
    repo: str = Path(
        pattern=r"^[A-Za-z0-9_.-]{1,100}$"
    ),
    issue_number: int = Path(gt=0)
):

    github = GitHubService()
    triage = TriageService()

    try:

        issue = await github.get_issue(
            owner,
            repo,
            issue_number
        )

        result = await triage.analyze(
            title=issue["title"],
            body=issue.get("body") or ""
        )

        return result

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid issue data"
        ) from None

    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="GitHub request timed out"
        ) from None

    except httpx.HTTPStatusError as exc:

        if exc.response.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="GitHub issue not found"
            ) from None

        raise HTTPException(
            status_code=502,
            detail="GitHub API request failed"
        ) from None

    except httpx.RequestError:
        raise HTTPException(
            status_code=503,
            detail="GitHub service unavailable"
        ) from None

    except RuntimeError:
        raise HTTPException(
            status_code=502,
            detail="AI analysis failed"
        ) from None
    
@router.get("/{owner}/{repo}/{issue_number}")
async def get_issue(
    owner: str = Path(
        pattern=r"^[A-Za-z0-9-]{1,39}$"
    ),
    repo: str = Path(
        pattern=r"^[A-Za-z0-9_.-]{1,100}$"
    ),
    issue_number: int = Path(gt=0)
):

    github = GitHubService()

    try:
        return await github.get_issue(
            owner,
            repo,
            issue_number
        )

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid issue details"
        )

    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="GitHub request timed out"
        )

    except httpx.HTTPStatusError as exc:

        if exc.response.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="Issue not found"
            )

        raise HTTPException(
            status_code=502,
            detail="GitHub API request failed"
        )

    except httpx.RequestError:
        raise HTTPException(
            status_code=503,
            detail="GitHub service unavailable"
        )