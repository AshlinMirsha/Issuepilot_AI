"""GitHub issue reads, persisted triage, and explicit Copilot fix requests."""
import asyncio
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from starlette.concurrency import run_in_threadpool

from app.agents.workflow import agent
from app.routes.workspace import (
    TASK_TIMEOUT, Page, get_store, github_error, github_for, require_workspace_request, task_summary,
)
from app.schemas.fixes import FixJobStatusResponse, FixRequest, FixResponse
from app.schemas.triage import IssueSelectionResponse, TriageResponse
from app.services.github_mcp_service import GitHubMCPError, GitHubMCPService
from app.services.github_service import validate_repository
from app.workspace_store import WorkspaceStore


router = APIRouter(tags=["Issues"])
Owner = Annotated[str, Path(pattern=r"^[A-Za-z0-9-]{1,39}$")]
Repository = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$")]
IssueNumber = Annotated[int, Path(gt=0, le=2_147_483_647)]
Store = Annotated[WorkspaceStore, Depends(get_store)]
Mutation = [Depends(require_workspace_request)]
ACTIVE = {"pending", "running"}


@router.get("/issues/{owner}/{repo}")
async def list_issues(owner: Owner, repo: Repository, store: Store, page: Page = 1,
                      state: Literal["all", "open", "closed"] = "all",
                      q: Annotated[str, Query(max_length=150)] = ""):
    client = github_for(await run_in_threadpool(store.connection))
    try:
        issues, more = await client.issue_page(owner, repo, page=page, state=state, query=q.strip())
        return {"items": [{
            "number": issue["number"], "title": issue["title"], "state": issue["state"],
            "labels": [label["name"] for label in issue.get("labels", [])],
            "author": (issue.get("user") or {}).get("login"), "created_at": issue["created_at"],
        } for issue in issues], "has_more": more}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise github_error(exc) from None


async def latest_issue(client, owner, repo):
    try:
        issues = await client.list_issues(owner, repo, state="open", first_only=True)
    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
        raise github_error(exc) from None
    if not issues:
        raise HTTPException(404, "No open issues found in this repository")
    return issues[0]


@router.get("/issues/{owner}/{repo}/latest-open", response_model=IssueSelectionResponse)
async def select_latest_open_issue(owner: Owner, repo: Repository, store: Store):
    issue = await latest_issue(github_for(await run_in_threadpool(store.connection), required=False), owner, repo)
    return IssueSelectionResponse(issue_number=issue["number"], title=issue["title"], url=issue["html_url"])


@router.get("/issues/{owner}/{repo}/{issue_number}")
async def get_issue(owner: Owner, repo: Repository, issue_number: IssueNumber, store: Store):
    client = github_for(await run_in_threadpool(store.connection), required=False)
    try:
        return await client.get_issue(owner, repo, issue_number)
    except ValueError:
        raise HTTPException(400, "Invalid issue details") from None
    except (httpx.HTTPError, RuntimeError) as exc:
        raise github_error(exc) from None


async def analyze(store, connection, client, owner, repo, issue_number, *, issue=None):
    try:
        validate_repository(owner, repo)
    except ValueError:
        raise HTTPException(400, "Invalid GitHub repository") from None
    task = await run_in_threadpool(store.create_task, f"{owner}/{repo}", issue_number, "triage",
                                   connection["github_id"] if connection else None)
    task = await run_in_threadpool(store.update_task, task, "running")
    try:
        state = await asyncio.wait_for(agent.ainvoke(
            {"owner": owner, "repo": repo, "issue_number": issue_number, "status": "pending"},
            context={"github": client, "issue": issue},
        ), timeout=TASK_TIMEOUT)
        result = state["triage_result"]
        output = TriageResponse(
            classification=result.classification, priority=result.priority, summary=result.summary,
            suggested_labels=result.suggested_labels, maintainer_response=result.maintainer_response,
            potential_duplicates=state.get("duplicates", []),
            duplicate_detection_status=state.get("duplicate_detection_status", "unavailable"),
            workflow_status=state["status"],
            prompt_injection_warning=state.get("prompt_injection_warning", result.prompt_injection_detected),
            manual_review_required=state.get("manual_review_required", True),
            issue_number=issue_number, issue_title=state.get("title"),
        )
    except Exception as exc:
        if isinstance(exc, httpx.HTTPError):
            problem = github_error(exc)
        elif isinstance(exc, TimeoutError):
            problem = HTTPException(504, "Issue triage timed out. Try again.")
        elif isinstance(exc, ValueError):
            problem = HTTPException(400, "Invalid issue data")
        else:
            problem = HTTPException(502, "AI analysis failed. Try again later.")
        await run_in_threadpool(store.update_task, task, "failed", message=problem.detail)
        raise problem from None
    await run_in_threadpool(store.update_task, task, "completed", result=output.model_dump(mode="json"))
    return output


@router.post("/issues/{owner}/{repo}/{issue_number}/triage", response_model=TriageResponse,
             dependencies=Mutation)
async def triage_issue(owner: Owner, repo: Repository, issue_number: IssueNumber, store: Store):
    connection = await run_in_threadpool(store.connection)
    return await analyze(store, connection, github_for(connection, required=False), owner, repo, issue_number)


@router.post("/issues/{owner}/{repo}/triage-latest", response_model=TriageResponse,
             dependencies=Mutation)
async def triage_latest_open_issue(owner: Owner, repo: Repository, store: Store):
    connection = await run_in_threadpool(store.connection)
    client = github_for(connection, required=False)
    issue = await latest_issue(client, owner, repo)
    return await analyze(store, connection, client, owner, repo, issue["number"], issue=issue)


def require_write_access(repository):
    permissions = repository.get("permissions") or {}
    if not any(permissions.get(role) is True for role in ("push", "maintain", "admin")):
        raise HTTPException(403, "Copilot fix requests require write access to this repository")


def copilot_result(owner, repo, result):
    url = result.get("pull_request_url")
    if url and not url.casefold().startswith(f"https://github.com/{owner}/{repo}/pull/".casefold()):
        url = None
    reference = result.get("job_id") or (f"pr:{url.rsplit('/', 1)[1]}" if url else None)
    return reference, {"pull_request_url": url} if url else None


def fix_message(status):
    return {"pending": "GitHub Copilot accepted the request.",
            "running": "GitHub reports that Copilot is working on the fix.",
            "completed": "GitHub reports that Copilot finished the fix.",
            "failed": "GitHub reports that the Copilot task failed."}[status]


@router.post("/issues/{owner}/{repo}/{issue_number}/fix", response_model=FixResponse,
             dependencies=Mutation)
async def request_issue_fix(request: FixRequest, owner: Owner, repo: Repository,
                            issue_number: IssueNumber, store: Store):
    connection = await run_in_threadpool(store.connection)
    client = github_for(connection)
    try:
        require_write_access(await client.repository(owner, repo))
        issue = await client.get_issue(owner, repo, issue_number)
        if issue["state"] != "open":
            raise HTTPException(409, "Only open issues can be sent to Copilot")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise github_error(exc) from None

    task = await run_in_threadpool(store.create_task, f"{owner}/{repo}", issue_number, "fix", connection["github_id"])
    task = await run_in_threadpool(store.update_task, task, "running")
    try:
        result = await asyncio.wait_for(GitHubMCPService(token=client.token).start_fix(
            owner=owner, repo=repo, issue_number=issue_number, issue_title=issue["title"],
            issue_body=issue.get("body") or "", user_prompt=request.prompt,
        ), timeout=TASK_TIMEOUT)
        reference, output = copilot_result(owner, repo, result)
        status = result.get("status")
        if not reference and status not in {"completed", "failed"}:
            raise GitHubMCPError("GitHub Copilot returned no trackable job. Check GitHub before submitting again.")
        status = status or "pending"
    except (GitHubMCPError, TimeoutError) as exc:
        message = (str(exc) if str(exc).startswith(("GitHub MCP is not configured", "GitHub Copilot returned no"))
                   else "Copilot submission could not be confirmed. Check GitHub before submitting again.")
        await run_in_threadpool(store.update_task, task, "failed", message=message)
        raise HTTPException(504 if isinstance(exc, TimeoutError) else 502, message) from None
    summary = await run_in_threadpool(store.update_task, task, status, provider_job=reference,
                                      result=output, message=fix_message(status))
    return FixResponse(message=summary["message"], job_id=summary["provider_job"],
                       pull_request_url=(summary["result"] or {}).get("pull_request_url"),
                       task_id=summary["id"], status=summary["status"])


async def refresh_fix(store, task):
    if task is None:
        raise HTTPException(404, "Task not found")
    if task["kind"] != "fix" or task["status"] not in ACTIVE or not task["provider_job"]:
        return task
    connection = await run_in_threadpool(store.connection)
    if not connection or connection["github_id"] != task["github_id"]:
        raise HTTPException(409, "Reconnect the GitHub account that submitted this task")
    client = github_for(connection)
    owner, repo = task["repository"].split("/", 1)
    try:
        await client.repository(owner, repo)
    except (httpx.HTTPError, ValueError) as exc:
        raise github_error(exc) from None
    try:
        result = await asyncio.wait_for(GitHubMCPService(token=client.token).get_job_status(
            owner=owner, repo=repo, job_id=task["provider_job"],
        ), timeout=20)
    except (GitHubMCPError, TimeoutError, ValueError):
        raise HTTPException(502, "Could not check Copilot status. The last confirmed status is saved.") from None
    status = result.get("status")
    if status not in {"pending", "running", "completed", "failed"}:
        raise HTTPException(502, "GitHub did not return a recognized Copilot status. Try again later.")
    _, output = copilot_result(owner, repo, result)
    if task["status"] == "running" and status == "pending":
        status = "running"
    if status == task["status"] and not (output and output != task["result"]):
        return task
    return await run_in_threadpool(store.update_task, task, status, result=output, message=fix_message(status))


@router.post("/api/tasks/{task_id}/refresh", dependencies=Mutation)
async def refresh_task(task_id: Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")], store: Store):
    task = await run_in_threadpool(store.task, task_id)
    return task_summary(await refresh_fix(store, task))


@router.get("/issues/{owner}/{repo}/fix-jobs/{job_id}", response_model=FixJobStatusResponse)
async def get_issue_fix_status(owner: Owner, repo: Repository,
                               job_id: Annotated[str, Path(min_length=1, max_length=200)], store: Store):
    task = await run_in_threadpool(store.provider_task, f"{owner}/{repo}", job_id)
    task = await refresh_fix(store, task)
    return FixJobStatusResponse(message=task["message"] or fix_message(task["status"]),
                                job_id=task["provider_job"], status=task["status"],
                                pull_request_url=(task["result"] or {}).get("pull_request_url"))
