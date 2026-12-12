"""Account-scoped workspace endpoints."""
from typing import Annotated

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.routes.auth import require_session
from app.services import supabase_auth
from app.services.github_service import GitHubService, github_retry_after, validate_repository
from app.workspace_store import WorkspaceStore, WorkspaceUnavailable, activity, github_token_cipher, tasks

router = APIRouter()
TASK_TIMEOUT = 45
Page = Annotated[int, Query(ge=1, le=1_000_000)]


def require_workspace_request(request: Request):
    # Cross-origin form posts cannot supply this header. The app has no CORS middleware.
    if request.headers.get("X-IssuePilot-Request") != "workspace":
        raise HTTPException(403, "Open the workspace to perform this action")


def get_store(subject: str = Depends(require_session)) -> WorkspaceStore:
    return WorkspaceStore(subject)


def github_for(connection: dict | None, *, required: bool = True) -> GitHubService:
    if connection is None:
        if required:
            raise HTTPException(409, "Connect GitHub to access your repositories")
        return GitHubService()
    cipher = github_token_cipher()
    if not cipher:
        raise WorkspaceUnavailable("GitHub token storage is not configured")
    try:
        token = cipher.decrypt(connection["token"].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError):
        raise HTTPException(409, "Reconnect GitHub to restore repository access") from None
    if not token:
        raise HTTPException(409, "Reconnect GitHub to restore repository access")
    return GitHubService(token=token)


def github_error(error: Exception) -> HTTPException:
    if isinstance(error, httpx.TimeoutException):
        return HTTPException(504, "GitHub took too long to respond. Try again.")
    if isinstance(error, httpx.HTTPStatusError):
        response = error.response
        if response.status_code == 401:
            return HTTPException(409, "GitHub authorization expired. Reconnect GitHub.")
        delay = github_retry_after(response)
        if delay is not None:
            minutes = (delay + 59) // 60
            wait = f"{delay} seconds" if delay < 60 else f"{minutes} minute{'s' if minutes != 1 else ''}"
            return HTTPException(429, f"GitHub rate limit reached. Try again in {wait}.",
                                 headers={"Retry-After": str(delay)})
        if response.headers.get("X-GitHub-SSO"):
            return HTTPException(403, "Authorize this app for your GitHub organization through SSO, then retry.")
        if response.status_code == 403:
            return HTTPException(403, "GitHub denied access. Check repository or organization permissions.")
        if response.status_code == 404:
            return HTTPException(404, "GitHub resource not found or your account does not have access")
    return HTTPException(502, "GitHub could not complete the request. Try again.")


def repository_summary(raw: dict) -> dict:
    owner = raw["owner"]["login"]
    name = raw["name"]
    validate_repository(owner, name)
    return {
        "id": raw["id"], "owner": owner, "repo": name, "full_name": f"{owner}/{name}",
        "description": raw.get("description"), "language": raw.get("language"),
        "visibility": raw.get("visibility") or ("private" if raw.get("private") else "public"),
        "default_branch": raw.get("default_branch"),
    }


def task_summary(task: dict) -> dict:
    return {key: value for key, value in task.items() if key not in {"subject", "github_id", "revision"}}


@router.get("/api/workspace")
def workspace_state(store: WorkspaceStore = Depends(get_store)):
    connection = store.connection()
    return {"github": {"login": connection["login"]} if connection else None,
            "github_configured": bool(supabase_auth.config() and github_token_cipher()),
            "repository": connection["repository"] if connection else None}


@router.delete("/api/workspace/github", dependencies=[Depends(require_workspace_request)])
def disconnect_github(store: WorkspaceStore = Depends(get_store)):
    store.disconnect()
    return {"disconnected": True}


@router.get("/api/repositories")
async def repositories(store: WorkspaceStore = Depends(get_store), page: Page = 1):
    connection = await run_in_threadpool(store.connection)
    client = github_for(connection)
    try:
        rows, more = await client.repositories(page)
        return {"items": [repository_summary(row) for row in rows], "has_more": more}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise github_error(exc) from None


class RepositorySelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: str = Field(min_length=1, max_length=39)
    repo: str = Field(min_length=1, max_length=100)


@router.put("/api/workspace/repository", dependencies=[Depends(require_workspace_request)])
async def select_repository(selection: RepositorySelection, store: WorkspaceStore = Depends(get_store)):
    connection = await run_in_threadpool(store.connection)
    client = github_for(connection)
    try:
        validate_repository(selection.owner, selection.repo)
    except ValueError:
        raise HTTPException(400, "Invalid GitHub repository") from None
    try:
        repository = repository_summary(await client.repository(selection.owner, selection.repo))
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise github_error(exc) from None
    if not await run_in_threadpool(store.select_repository, connection, repository):
        raise HTTPException(409, "Your GitHub connection changed. Reload and try again.")
    return repository


@router.get("/api/tasks")
def task_history(store: WorkspaceStore = Depends(get_store), page: Page = 1):
    store.fail_interrupted_tasks(TASK_TIMEOUT + 30)
    rows, more = store.history(tasks, page)
    return {"items": [task_summary(row) for row in rows], "has_more": more}


@router.get("/api/activity")
def activity_history(store: WorkspaceStore = Depends(get_store), page: Page = 1):
    store.fail_interrupted_tasks(TASK_TIMEOUT + 30)
    rows, more = store.history(activity, page)
    return {"items": [{key: value for key, value in row.items() if key != "subject"} for row in rows],
            "has_more": more}
