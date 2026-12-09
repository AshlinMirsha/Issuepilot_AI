from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import app
from app.services import github_mcp_service


class FakeHttpClientContext:
    async def __aenter__(self):
        return "http-client"

    async def __aexit__(self, *args):
        return None


class FakeStreamContext:
    async def __aenter__(self):
        return "read", "write"

    async def __aexit__(self, *args):
        return None


class FakeSession:
    def __init__(self, read_stream, write_stream):
        self.tools = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def initialize(self):
        pass

    async def list_tools(self):
        return SimpleNamespace(tools=self.tools)


@pytest.mark.asyncio
async def test_check_copilot_detects_advertised_tool(monkeypatch):
    session = FakeSession(None, None)
    session.tools = [SimpleNamespace(name="create_pull_request_with_copilot")]
    monkeypatch.setattr(github_mcp_service, "create_mcp_http_client", lambda **kwargs: FakeHttpClientContext())
    monkeypatch.setattr(github_mcp_service, "streamable_http_client", lambda *args, **kwargs: FakeStreamContext())
    monkeypatch.setattr(github_mcp_service, "ClientSession", lambda *args: session)
    monkeypatch.setattr(github_mcp_service.settings, "GITHUB_MCP_URL", SecretStr("https://mcp.example"))

    assert await github_mcp_service.GitHubMCPService().check_copilot()


@pytest.mark.asyncio
async def test_check_copilot_returns_false_when_tool_is_not_advertised(monkeypatch):
    session = FakeSession(None, None)
    session.tools = [SimpleNamespace(name="other_tool")]
    monkeypatch.setattr(github_mcp_service, "create_mcp_http_client", lambda **kwargs: FakeHttpClientContext())
    monkeypatch.setattr(github_mcp_service, "streamable_http_client", lambda *args, **kwargs: FakeStreamContext())
    monkeypatch.setattr(github_mcp_service, "ClientSession", lambda *args: session)
    monkeypatch.setattr(github_mcp_service.settings, "GITHUB_MCP_URL", SecretStr("https://mcp.example"))

    assert not await github_mcp_service.GitHubMCPService().check_copilot()


def test_copilot_status_endpoint_reports_unconfigured_server(monkeypatch):
    monkeypatch.setattr(github_mcp_service.settings, "GITHUB_MCP_URL", None)

    response = TestClient(app).get("/copilot/status")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "message": "GitHub Copilot availability could not be verified. Check GitHub MCP configuration and connectivity.",
    }
