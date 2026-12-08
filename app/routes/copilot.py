from fastapi import APIRouter

from app.services.github_mcp_service import GitHubMCPError, GitHubMCPService


router = APIRouter(prefix="/copilot", tags=["Copilot"])


@router.get("/status")
async def copilot_status():
    try:
        available = await GitHubMCPService().check_copilot()
    except GitHubMCPError:
        return {
            "available": False,
            "message": "GitHub Copilot availability could not be verified. Check GitHub MCP configuration and connectivity.",
        }

    if available:
        return {
            "available": True,
            "message": "The Copilot coding-agent tool is advertised by the configured MCP server; repository authorization was not checked.",
        }
    return {
        "available": False,
        "message": "The Copilot coding-agent tool is not advertised by the configured MCP server.",
    }
