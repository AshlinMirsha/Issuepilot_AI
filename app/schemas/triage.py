import re
from typing import Literal

from pydantic import BaseModel, Field, ConfigDict, field_validator


class DuplicateIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    number: int = Field(gt=0, le=2_147_483_647)
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(min_length=1, max_length=2048)
    state: Literal["open", "closed"]
    similarity: float = Field(ge=0.0, le=1.0)

    @field_validator("url")
    @classmethod
    def github_issue_url(cls, value: str) -> str:
        if not re.fullmatch(r"https://github\.com/[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}/issues/[1-9][0-9]*", value):
            raise ValueError("Expected a canonical GitHub issue URL")
        return value


class TriageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    classification: Literal["bug", "feature", "documentation", "security", "performance", "question", "unknown"]
    priority: Literal["critical", "high", "medium", "low"]
    summary: str = Field(min_length=1, max_length=2000)
    suggested_labels: list[Literal["bug", "enhancement", "documentation", "security", "performance", "question", "needs-triage"]] = Field(max_length=7)
    maintainer_response: str = Field(min_length=1, max_length=3000)
    potential_duplicates: list[DuplicateIssue] = Field(max_length=5)
    duplicate_detection_status: Literal["available", "unavailable"]
    workflow_status: Literal["completed", "needs_review"]
    prompt_injection_warning: bool
    manual_review_required: bool
    issue_number: int | None = Field(default=None, gt=0)
    issue_title: str | None = Field(default=None, max_length=500)


class IssueSelectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    issue_number: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(min_length=1, max_length=2048)


class TriageResult(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        strict=True
    )

    classification: Literal[
        "bug",
        "feature",
        "documentation",
        "security",
        "performance",
        "question",
        "unknown"
    ]

    priority: Literal[
        "critical",
        "high",
        "medium",
        "low"
    ]

    summary: str = Field(
        min_length=1,
        max_length=2000
    )

    suggested_labels: list[
        Literal[
            "bug",
            "enhancement",
            "documentation",
            "security",
            "performance",
            "question",
            "needs-triage"
        ]
    ] = Field(max_length=7)

    maintainer_response: str = Field(
        min_length=1,
        max_length=3000
    )

    prompt_injection_detected: bool

    confidence: float = Field(
        ge=0.0,
        le=1.0
    )
