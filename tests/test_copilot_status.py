from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import app
from app.services import github_mcp_service


class FakeContext:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *args):
        return None


class FakeSession:
    def __init__(self, tools):
        self.tools = tools

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def initialize(self):
        pass

    async def list_tools(self):
        return SimpleNamespace(tools=self.tools)


def mock_mcp_session(monkeypatch, tools):
    session = FakeSession(tools)
    monkeypatch.setattr(
        github_mcp_service,
        "create_mcp_http_client",
        lambda **kwargs: FakeContext("http-client"),
    )
    monkeypatch.setattr(
        github_mcp_service,
        "streamable_http_client",
        lambda *args, **kwargs: FakeContext(("read", "write")),
    )
    monkeypatch.setattr(github_mcp_service, "ClientSession", lambda *args: session)
    monkeypatch.setattr(
        github_mcp_service.settings, "GITHUB_MCP_URL", SecretStr("https://mcp.example")
    )
    monkeypatch.setattr(github_mcp_service.settings, "GITHUB_TOKEN", None)


@pytest.mark.asyncio
async def test_check_copilot_detects_advertised_tool(monkeypatch):
    mock_mcp_session(
        monkeypatch, [SimpleNamespace(name="create_pull_request_with_copilot")]
    )

    assert await github_mcp_service.GitHubMCPService().check_copilot()


@pytest.mark.asyncio
async def test_check_copilot_returns_false_without_advertised_tool(monkeypatch):
    mock_mcp_session(monkeypatch, [SimpleNamespace(name="other_tool")])

    assert not await github_mcp_service.GitHubMCPService().check_copilot()


def test_copilot_status_reports_unconfigured_server(monkeypatch):
    monkeypatch.setattr(github_mcp_service.settings, "GITHUB_MCP_URL", None)

    response = TestClient(app).get("/copilot/status")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "message": "GitHub Copilot availability could not be verified. Check GitHub MCP configuration and connectivity.",
    }


def test_copilot_status_reports_advertised_tool(monkeypatch):
    async def check_copilot(self):
        return True

    monkeypatch.setattr(
        github_mcp_service.GitHubMCPService, "check_copilot", check_copilot
    )

    response = TestClient(app).get("/copilot/status")

    assert response.status_code == 200
    assert response.json() == {
        "available": True,
        "message": "The Copilot coding-agent tool is advertised by the configured MCP server; repository authorization was not checked.",
    }
