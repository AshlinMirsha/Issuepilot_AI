from typing import Literal

from pydantic import BaseModel, Field, ConfigDict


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