from typing import TypedDict, Literal, NotRequired

from app.schemas.triage import TriageResult


class DuplicateIssue(TypedDict):

    number: int
    title: str
    url: str
    similarity: float


class AgentState(TypedDict):

    # Repository information
    owner: str
    repo: str
    issue_number: int

    # GitHub issue information
    title: NotRequired[str]
    body: NotRequired[str]

    # AI analysis
    triage_result: NotRequired[TriageResult]

    # Duplicate detection
    duplicates: NotRequired[list[DuplicateIssue]]

    # Repository analysis
    relevant_files: NotRequired[list[str]]

    # Workflow status
    status: Literal[
        "pending",
        "fetching",
        "analyzing",
        "completed",
        "failed"
    ]

    # Error handling
    error: NotRequired[str]