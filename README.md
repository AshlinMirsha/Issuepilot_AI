# IssuePilot AI

FastAPI service for read-only GitHub issue triage using NVIDIA AI with optional Groq fallback.

## Run locally

Use Python 3.11 or newer, then install `requirements.txt`. Copy `.env.example` to `.env` and set provider API keys and models. `.env` is ignored by Git.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn app.main:app --reload
```

The API docs are available at `/docs` when `APP_ENV=development`.

## Triage request

```sh
curl -X POST http://localhost:8000/issues/OWNER/REPO/123/triage
```

The response contains classification, priority, summary, suggested labels, a draft maintainer response, potential duplicates, duplicate detection status, workflow status, a prompt injection warning, and whether manual review is required. Existing clients that consumed the previous bare `TriageResult` should read these fields from the expanded response object.

```json
{
  "classification": "bug",
  "priority": "medium",
  "summary": "The app crashes during startup.",
  "suggested_labels": ["bug"],
  "maintainer_response": "Thanks for reporting this. Could you share the startup logs?",
  "potential_duplicates": [
    {"number": 101, "title": "Crash on startup", "url": "https://github.com/OWNER/REPO/issues/101", "state": "open", "similarity": 0.72}
  ],
  "duplicate_detection_status": "available",
  "workflow_status": "needs_review",
  "prompt_injection_warning": false,
  "manual_review_required": true
}
```

Similarity is calculated with TF-IDF and cosine similarity. TF-IDF gives more weight to terms that are distinctive in a set of issue texts; cosine similarity compares the direction of the resulting text vectors, from 0 (little overlap) to 1 (very similar). It is a lexical similarity score, not a probability that two issues are duplicates.

Duplicate detection reads at most three pages of 100 issues and returns at most five ranked candidates. Detection failures are represented as `unavailable` so clients do not confuse an outage with an empty result. All GitHub operations in this workflow are read-only.

👩‍💻 Author

Ashlin Mirsha R K

B.Tech Computer Science and Engineering

Karunya Institute of Technology and Sciences

⭐ If you find this project interesting, consider giving it a star!