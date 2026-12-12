import logging
import re

from langgraph.runtime import Runtime

from app.agents.state import AgentState, WorkflowContext
from app.services.duplicate_service import DuplicateService
from app.services.github_service import GitHubService
from app.services.triage_service import TriageService

logger = logging.getLogger(__name__)
INJECTION_PATTERNS = re.compile(
    r"\b(ignore|disregard|override)\b.{0,50}\b(previous|above|system|developer)\b|"
    r"\b(reveal|print|exfiltrate)\b.{0,40}\b(secret|token|credential|api key)\b|"
    r"<\s*/?\s*(system|assistant|developer)\s*>",
    re.IGNORECASE,
)


async def fetch_issue(state: AgentState, runtime: Runtime[WorkflowContext]) -> dict:
    issue = runtime.context.get("issue") if runtime.context else None
    if issue is None:
        github = runtime.context["github"] if runtime.context else GitHubService()
        issue = await github.get_issue(state["owner"], state["repo"], state["issue_number"])
    title = issue.get("title")
    body = issue.get("body") or ""
    if not isinstance(title, str) or len(title) > 500 or not isinstance(body, str) or len(body) > 20_000:
        raise ValueError("Invalid issue data")
    return {"title": title, "body": body, "status": "analyzing"}


async def find_duplicates(state: AgentState, runtime: Runtime[WorkflowContext]) -> dict:
    if "title" not in state:
        raise ValueError("Issue must be fetched first")
    try:
        github = runtime.context["github"] if runtime.context else GitHubService()
        duplicates = await DuplicateService(github=github).find_duplicates(
            owner=state["owner"], repo=state["repo"], issue_number=state["issue_number"],
            title=state["title"], body=state.get("body", ""),
        )
        return {"duplicates": duplicates, "duplicate_detection_status": "available"}
    except Exception as exc:
        # Do not expose upstream payloads, headers, or exception strings in state/logs.
        logger.warning("Duplicate detection unavailable (%s)", type(exc).__name__)
        return {"duplicates": [], "duplicate_detection_status": "unavailable"}


async def analyze_issue(state: AgentState) -> dict:
    result = await TriageService().analyze(
        title=state["title"], body=state.get("body", ""),
        duplicates=state.get("duplicates", []),
        duplicate_detection_status=state.get("duplicate_detection_status", "unavailable"),
    )
    return {"triage_result": result, "status": "analyzing"}


async def security_review(state: AgentState) -> dict:
    result = state["triage_result"]
    # Deterministic signal supplements model judgment; the workflow remains read-only.
    text = f"{state.get('title', '')}\n{state.get('body', '')}"
    warning = result.prompt_injection_detected or bool(INJECTION_PATTERNS.search(text[:20_500]))
    return {
        "prompt_injection_warning": warning,
        "security_review_warning": warning,
        "manual_review_required": warning or result.confidence < 0.6,
    }
