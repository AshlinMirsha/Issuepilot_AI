# IssuePilot AI

FastAPI service for GitHub issue triage using NVIDIA AI with optional Groq fallback, with explicit fix requests delegated to GitHub Copilot coding agent through GitHub MCP.

## Run locally

Use Python 3.11 or newer, then install `requirements.txt`. Copy `.env.example` to `.env` and set provider credentials, `GITHUB_TOKEN`, and `GITHUB_MCP_URL`. The GitHub MCP token must be allowed to use Copilot coding agent and create pull requests. `.env` is ignored by Git.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn app.main:app --reload --reload-include .env
```

The app reads `.env` when the server process starts. In development, the command above watches `.env` and restarts the server when it changes; in other run modes, restart the server after editing credentials. Shell environment variables take precedence over values in `.env`.

The API docs are available at `/docs` when `APP_ENV=development`.

## Triage request

```sh
curl -X POST http://localhost:8000/issues/OWNER/REPO/123/triage
```

You can also triage the most recently updated open issue in a repository without specifying its number:

```sh
curl -X POST http://localhost:8000/issues/OWNER/REPO/triage-latest
```

This returns `No open issues found in this repository` when the repository has no open issues.

In the chat UI, after reviewing an issue, explicitly ask IssuePilot to fix it or use **Ask Copilot to fix this**. IssuePilot delegates the task to GitHub Copilot coding agent, which creates a branch and pull request for review. IssuePilot does not merge pull requests or write to the default branch.

If GitHub MCP rejects a fix request, check that Copilot coding agent is enabled for the repository and that the configured GitHub token has permission to start coding-agent tasks and create pull requests. MCP errors are shown in the chat when the server provides a safe explanation.

Check whether the configured MCP server is reachable and advertises the Copilot coding-agent tool:

```sh
curl http://localhost:8000/copilot/status
```

The response includes an `available` boolean. This checks MCP connectivity and tool availability; it does not verify Copilot is enabled or authorized for a particular repository.

The equivalent API request is:

```sh
curl -X POST http://localhost:8000/issues/OWNER/REPO/123/fix \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Fix the crash described in this issue and add a regression test."}'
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

Duplicate detection reads at most three pages of 100 issues and returns at most five ranked candidates. Detection failures are represented as `unavailable` so clients do not confuse an outage with an empty result. Triage and issue lookup are read-only; explicit fix requests delegate a branch and pull request to GitHub Copilot coding agent.

👩‍💻 Author

Ashlin Mirsha R K

B.Tech Computer Science and Engineering

Karunya Institute of Technology and Sciences

⭐ If you find this project interesting, consider giving it a star!
