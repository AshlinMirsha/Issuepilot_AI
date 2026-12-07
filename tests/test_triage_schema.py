import pytest
from pydantic import ValidationError

from app.schemas.triage import DuplicateIssue, TriageResponse


def duplicate(number=4):
    return {"number": number, "title": "Similar issue", "url": f"https://github.com/acme/app/issues/{number}",
            "state": "closed", "similarity": 0.8}


def response(**updates):
    fields = {
        "classification": "bug", "priority": "medium", "summary": "Crash report",
        "suggested_labels": ["bug"], "maintainer_response": "Thanks for reporting.",
        "potential_duplicates": [duplicate()], "duplicate_detection_status": "available",
        "workflow_status": "completed", "prompt_injection_warning": False,
        "manual_review_required": False,
    }
    fields.update(updates)
    return TriageResponse.model_validate(fields)


def test_validates_similarity_and_canonical_github_issue_url():
    assert response().potential_duplicates[0].similarity == 0.8
    with pytest.raises(ValidationError):
        DuplicateIssue.model_validate({**duplicate(), "similarity": 1.1})
    with pytest.raises(ValidationError):
        DuplicateIssue.model_validate({**duplicate(), "url": "https://example.com/4"})


def test_caps_number_of_duplicate_results_and_forbids_extra_fields():
    with pytest.raises(ValidationError):
        response(potential_duplicates=[duplicate(i) for i in range(1, 7)])
    with pytest.raises(ValidationError):
        response(extra_field="unexpected")
