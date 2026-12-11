from langgraph.graph import END, START, StateGraph

from app.agents.state import AgentState, WorkflowContext
from app.agents.tools import analyze_issue, fetch_issue, find_duplicates, security_review


def check_analysis(state: AgentState) -> str:
    return "review" if state.get("manual_review_required", True) else "complete"


def complete_analysis(state: AgentState) -> dict:
    return {"status": "completed", "manual_review_required": False}


def flag_for_review(state: AgentState) -> dict:
    return {"status": "needs_review", "manual_review_required": True}


def build_workflow():
    workflow = StateGraph(AgentState, context_schema=WorkflowContext)
    workflow.add_node("fetch_issue", fetch_issue)
    workflow.add_node("find_duplicates", find_duplicates)
    workflow.add_node("analyze_issue", analyze_issue)
    workflow.add_node("security_review", security_review)
    workflow.add_node("complete", complete_analysis)
    workflow.add_node("review", flag_for_review)
    workflow.add_edge(START, "fetch_issue")
    workflow.add_edge("fetch_issue", "find_duplicates")
    workflow.add_edge("find_duplicates", "analyze_issue")
    workflow.add_edge("analyze_issue", "security_review")
    workflow.add_conditional_edges("security_review", check_analysis, {"complete": "complete", "review": "review"})
    workflow.add_edge("complete", END)
    workflow.add_edge("review", END)
    return workflow.compile()


agent = build_workflow()
