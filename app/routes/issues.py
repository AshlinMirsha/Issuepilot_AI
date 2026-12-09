import httpx

from fastapi import APIRouter, Depends, HTTPException, Path
from app.agents.workflow import agent
from app.services.github_service import GitHubService
from app.schemas.triage import IssueSelectionResponse, TriageResponse
from app.schemas.fixes import FixJobStatusResponse, FixRequest, FixResponse
from app.services.github_mcp_service import GitHubMCPError, GitHubMCPService

router = APIRouter(
    prefix="/issues",
    tags=["Issues"]
)


def require_github_operator() -> None:
    # Without operator authentication, public callers cannot use the service token.
    raise HTTPException(status_code=403, detail="GitHub fix actions are disabled")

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
            issue_number=issue_number,
            issue_title=state.get("title"),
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


@router.post("/{owner}/{repo}/triage-latest", response_model=TriageResponse)
async def triage_latest_open_issue(
    owner: str = Path(pattern=r"^[A-Za-z0-9-]{1,39}$"),
    repo: str = Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$"),
):
    try:
        issues = await GitHubService().list_issues(owner, repo, state="open", max_pages=3, per_page=100)
        issue = next((item for item in issues if item.get("state") == "open"), None)
        if issue is None:
            raise HTTPException(status_code=404, detail="No open issues found in this repository")

        issue_number = issue.get("number")
        if not isinstance(issue_number, int) or isinstance(issue_number, bool) or issue_number < 1:
            raise RuntimeError("Invalid GitHub issue data")

        state = await agent.ainvoke({
            "owner": owner,
            "repo": repo,
            "issue_number": issue_number,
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
            issue_number=issue_number,
            issue_title=issue.get("title") if isinstance(issue.get("title"), str) else None,
        )
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid repository data") from None
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="GitHub request timed out") from None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="GitHub repository not found") from None
        raise HTTPException(status_code=502, detail="GitHub API request failed") from None
    except httpx.RequestError:
        raise HTTPException(status_code=503, detail="GitHub service unavailable") from None
    except RuntimeError:
        raise HTTPException(status_code=502, detail="Issue was found, but AI analysis failed") from None
    except Exception:
        raise HTTPException(status_code=502, detail="Triage workflow failed") from None


@router.get("/{owner}/{repo}/latest-open", response_model=IssueSelectionResponse)
async def select_latest_open_issue(
    owner: str = Path(pattern=r"^[A-Za-z0-9-]{1,39}$"),
    repo: str = Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$"),
):
    try:
        issues = await GitHubService().list_issues(owner, repo, state="open", max_pages=1, per_page=100)
        issue = next((item for item in issues if item.get("state") == "open"), None)
        if issue is None:
            raise HTTPException(status_code=404, detail="No open issues found in this repository")
        issue_number = issue.get("number")
        title = issue.get("title")
        url = issue.get("html_url")
        if not isinstance(issue_number, int) or not isinstance(title, str) or not isinstance(url, str):
            raise RuntimeError("Invalid GitHub issue data")
        return IssueSelectionResponse(issue_number=issue_number, title=title, url=url)
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid repository data") from None
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="GitHub request timed out") from None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="GitHub repository not found") from None
        raise HTTPException(status_code=502, detail="GitHub API request failed") from None
    except httpx.RequestError:
        raise HTTPException(status_code=503, detail="GitHub service unavailable") from None
    except RuntimeError:
        raise HTTPException(status_code=502, detail="Could not read the latest open issue") from None
    except Exception:
        raise HTTPException(status_code=502, detail="Could not read the latest open issue") from None


@router.post("/{owner}/{repo}/{issue_number}/fix", response_model=FixResponse,
             dependencies=[Depends(require_github_operator)])
async def request_issue_fix(
    request: FixRequest,
    owner: str = Path(pattern=r"^[A-Za-z0-9-]{1,39}$"),
    repo: str = Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$"),
    issue_number: int = Path(gt=0),
):
    try:
        issue = await GitHubService(use_service_token=True).get_issue(owner, repo, issue_number)
        if issue.get("state") != "open":
            raise HTTPException(status_code=409, detail="Only open issues can be sent for a fix")
        title = issue.get("title")
        body = issue.get("body") or ""
        if not isinstance(title, str) or not isinstance(body, str):
            raise HTTPException(status_code=502, detail="Invalid GitHub issue data")

        result = await GitHubMCPService().start_fix(
            owner=owner,
            repo=repo,
            issue_number=issue_number,
            issue_title=title,
            issue_body=body,
            user_prompt=request.prompt,
        )
        message = result["message"] or "GitHub Copilot accepted the fix request."
        if result["pull_request_url"]:
            message = f"Copilot created a pull request: {result['pull_request_url']}"
        elif result["job_id"]:
            message = f"GitHub Copilot is working on the fix. Job ID: {result['job_id']}"
        return FixResponse(
            message=message,
            job_id=result["job_id"],
            pull_request_url=result["pull_request_url"],
        )
    except HTTPException:
        raise
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="GitHub request timed out") from None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="GitHub issue not found") from None
        raise HTTPException(status_code=502, detail="GitHub API request failed") from None
    except httpx.RequestError:
        raise HTTPException(status_code=503, detail="GitHub service unavailable") from None
    except GitHubMCPError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid fix request") from None
    except Exception:
        raise HTTPException(status_code=502, detail="Unable to start the GitHub fix task") from None


@router.get("/{owner}/{repo}/fix-jobs/{job_id}", response_model=FixJobStatusResponse,
            dependencies=[Depends(require_github_operator)])
async def get_issue_fix_status(
    owner: str = Path(pattern=r"^[A-Za-z0-9-]{1,39}$"),
    repo: str = Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$"),
    job_id: str = Path(min_length=1, max_length=200),
):
    try:
        result = await GitHubMCPService().get_job_status(owner=owner, repo=repo, job_id=job_id)
        return FixJobStatusResponse(
            message=result["message"] or "GitHub Copilot is still working on the fix.",
            job_id=result["job_id"] or job_id,
            pull_request_url=result["pull_request_url"],
        )
    except GitHubMCPError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Copilot job id") from None
    except Exception:
        raise HTTPException(status_code=502, detail="Unable to check the fix task") from None
    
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
