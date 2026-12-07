import httpx

from fastapi import APIRouter, HTTPException, Path
from app.agents.workflow import agent
from app.services.github_service import GitHubService
from app.schemas.triage import TriageResponse

router = APIRouter(
    prefix="/issues",
    tags=["Issues"]
)

@router.post(
    "/{owner}/{repo}/{issue_number}/triage",
    response_model=TriageResponse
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

    try:
        state = await agent.ainvoke({
            "owner": owner, "repo": repo, "issue_number": issue_number,
            "status": "pending",
        })
        result = state["triage_result"]
        return TriageResponse(
            classification=result.classification,
            priority=result.priority,
            summary=result.summary,
            suggested_labels=result.suggested_labels,
            maintainer_response=result.maintainer_response,
            potential_duplicates=state.get("duplicates", []),
            duplicate_detection_status=state.get("duplicate_detection_status", "unavailable"),
            workflow_status=state["status"],
            prompt_injection_warning=state.get("prompt_injection_warning", result.prompt_injection_detected),
            manual_review_required=state.get("manual_review_required", True),
        )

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
    except Exception:
        # Keep provider payloads, internal paths, and secrets out of HTTP responses.
        raise HTTPException(status_code=502, detail="Triage workflow failed") from None
    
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
