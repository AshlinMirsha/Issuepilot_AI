from app.agents.state import AgentState
from app.services.github_service import GitHubService
from app.services.triage_service import TriageService


async def fetch_issue(state: AgentState) -> dict:

    github = GitHubService()

    issue = await github.get_issue(
        owner=state["owner"],
        repo=state["repo"],
        issue_number=state["issue_number"]
    )

    return {
        "title": issue["title"],
        "body": issue.get("body") or "",
        "status": "analyzing"
    }


async def analyze_issue(state: AgentState) -> dict:

    if "title" not in state:
        raise ValueError("Issue must be fetched first")

    triage = TriageService()

    result = await triage.analyze(
        title=state["title"],
        body=state.get("body", "")
    )

    return {
        "triage_result": result,
        "status": "analyzing"
    }