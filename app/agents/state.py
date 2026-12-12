from typing import Literal, NotRequired, TypedDict

from app.schemas.triage import DuplicateIssue, TriageResult
from app.services.github_service import GitHubService


class WorkflowContext(TypedDict):
    github: GitHubService
    issue: NotRequired[dict | None]


class AgentState(TypedDict):
    owner: str
    repo: str
    issue_number: int
    title: NotRequired[str]
    body: NotRequired[str]
    triage_result: NotRequired[TriageResult]
    duplicates: NotRequired[list[DuplicateIssue]]
    duplicate_detection_status: NotRequired[Literal["available", "unavailable"]]
    prompt_injection_warning: NotRequired[bool]
    manual_review_required: NotRequired[bool]
    security_review_warning: NotRequired[bool]
    status: Literal["pending", "fetching", "analyzing", "completed", "needs_review", "failed"]
    error: NotRequired[str]
