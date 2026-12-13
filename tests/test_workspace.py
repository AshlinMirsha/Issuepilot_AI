import re
from collections import OrderedDict
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings, settings
from app.main import app
from app.routes import auth
from app.routes.auth import FLOW_COOKIE, FORM_COOKIE, SESSION_COOKIE, account_namespace, encode_cookie
from app.schemas.triage import TriageResult
from app.services import supabase_auth
from app.services.github_mcp_service import GitHubMCPService
from app.services.github_service import GitHubService
from app.services.triage_service import TriageService
from app.workspace_store import (
    SUPABASE_POSTGRES_CA, WorkspaceStore, WorkspaceUnavailable, _postgres_connect_args, database_url,
)


WORKSPACE_HEADERS = {"X-IssuePilot-Request": "workspace"}
ORIGIN = "http://127.0.0.1:8000"
REPOSITORY = {
    "id": 42, "owner": {"login": "example"}, "name": "private-repo",
    "private": True, "description": "Private project", "language": "Python",
    "default_branch": "main", "permissions": {"push": True},
}
ISSUE = {
    "number": 7, "title": "Incorrect layout", "body": "The action overlaps another label.", "state": "open",
    "html_url": "https://github.com/example/private-repo/issues/7",
    "labels": [{"name": "bug"}], "user": {"login": "reporter"}, "created_at": "2025-01-01T00:00:00Z",
}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    key = Fernet.generate_key()
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setattr(settings, "SESSION_SECRET", SecretStr("test-session-secret-with-more-than-32-characters"))
    monkeypatch.setattr(settings, "SUPABASE_URL", None)
    monkeypatch.setattr(settings, "SUPABASE_PUBLISHABLE_KEY", None)
    monkeypatch.setattr(settings, "GITHUB_TOKEN_ENCRYPTION_KEY", SecretStr(key.decode()))
    monkeypatch.setattr(settings, "WORKSPACE_DATABASE_URL", SecretStr(f"sqlite:///{tmp_path}/workspace.db"))
    monkeypatch.setenv("GITHUB_TOKEN", "shared-token-must-never-be-used")

    def link(subject, github_id, token):
        WorkspaceStore(subject).connect(github_id, subject, Fernet(key).encrypt(token.encode()).decode())

    def client(subject):
        instance = TestClient(app, base_url=ORIGIN, follow_redirects=False)
        if subject:
            config = supabase_auth.config()
            claims = {"issuer": config.auth_url} if config else {}
            instance.cookies.set(SESSION_COOKIE, encode_cookie(SESSION_COOKIE, subject, 60, **claims))
        return instance

    return client, link


@pytest.fixture
def github_api(monkeypatch):
    calls = []

    async def get(client, url, params=None):
        token = client._headers().get("Authorization")
        calls.append((url, params, token))
        request = httpx.Request("GET", url)
        if token != "Bearer user-one-token":
            raise httpx.HTTPStatusError("forbidden", request=request, response=httpx.Response(404, request=request))
        headers = {}
        if url.endswith("/user/repos"):
            result = [REPOSITORY] if params["page"] == 1 else [
                {**REPOSITORY, "id": 43, "name": "public-repo", "private": False},
            ]
            if params["page"] == 1:
                headers["Link"] = '<https://api.github.com/user/repos?page=2>; rel="next"'
        elif url.endswith("/search/issues"):
            result = {"items": [{**ISSUE, "repository_url": "https://api.github.com/repos/example/private-repo"},
                                {**ISSUE, "repository_url": "https://api.github.com/repos/other/private-repo"}]}
        elif url.endswith("/issues"):
            result = [ISSUE, {**ISSUE, "number": 8, "pull_request": {}}]
        elif url.endswith("/issues/7"):
            result = ISSUE
        else:
            result = REPOSITORY
        return httpx.Response(200, request=request, json=result, headers=headers)

    monkeypatch.setattr(GitHubService, "_get", get)
    return calls


def test_repository_pages_issue_filters_and_user_isolation(workspace, github_api):
    client, connect = workspace
    connect("account-one", 11, "user-one-token")
    connect("account-two", 12, "user-two-token")
    with client("account-one") as first, client("account-two") as second, client(None) as anonymous:
        assert anonymous.get("/api/repositories").status_code == 401
        assert anonymous.get("/workspace/issues").headers["location"] == "/signin"
        assert first.get("/workspace/issues").status_code == 200
        assert first.put("/api/workspace/repository", json={"owner": "example", "repo": "private-repo"}).status_code == 403
        first_page = first.get("/api/repositories").json()
        assert first_page["has_more"] and first_page["items"][0]["visibility"] == "private"
        second_page = first.get("/api/repositories?page=2").json()
        assert not second_page["has_more"] and second_page["items"][0]["visibility"] == "public"
        route = "/api/workspace/repository"
        selection = {"owner": "example", "repo": "private-repo"}
        assert first.put(route, json=selection, headers=WORKSPACE_HEADERS).status_code == 200
        assert first.put(route, json=selection, headers=WORKSPACE_HEADERS).status_code == 200
        assert second.put(route, json=selection, headers=WORKSPACE_HEADERS).status_code == 404
        assert second.get("/api/workspace").json()["repository"] is None
        assert first.get("/api/workspace").json()["repository"]["default_branch"] == "main"
        result = first.get("/issues/example/private-repo?state=open")
        assert result.headers["cache-control"] == "private, no-store"
        assert result.json()["items"] == [{
            "number": 7, "title": "Incorrect layout", "state": "open", "labels": ["bug"],
            "author": "reporter", "created_at": "2025-01-01T00:00:00Z",
        }]
        assert first.get("/issues/example/private-repo", params={"q": '" repo:other/private-repo'}).json()["items"][0]["number"] == 7
        search_call = next(params for url, params, _ in github_api if url.endswith("/search/issues"))
        assert search_call["q"] == 'repo:example/private-repo is:issue "repo:other/private-repo" in:title,body'
        assert first.get("/issues/example/private-repo?q=%237&state=closed").json()["items"] == []
        assert second.get("/issues/example/private-repo/7").status_code == 404
        assert [e["event"] for e in first.get("/api/activity").json()["items"]] == ["repository_selected"]
        assert second.get("/api/activity").json()["items"] == []
        assert "user-one-token" not in first.get("/api/workspace").text
        assert all(token != "Bearer shared-token-must-never-be-used" for _, _, token in github_api)


def test_triage_records_completion_and_failure(workspace, github_api, monkeypatch):
    client, connect = workspace
    connect("account-one", 11, "user-one-token")

    async def analyze(self, **kwargs):
        return TriageResult(classification="bug", priority="low", summary="Layout regression.",
                            suggested_labels=["bug"], maintainer_response="Thanks for the report.",
                            prompt_injection_detected=False, confidence=0.9)

    monkeypatch.setattr(TriageService, "analyze", analyze)
    with client("account-one") as first, client("account-two") as second:
        response = first.post("/issues/example/private-repo/7/triage", headers=WORKSPACE_HEADERS)
        assert response.status_code == 200, response.text
        assert response.json()["classification"] == "bug"
        assert first.post("/issues/example/private-repo/999/triage", headers=WORKSPACE_HEADERS).status_code != 200
        items = first.get("/api/tasks").json()["items"]
        assert {(item["issue_number"], item["status"]) for item in items} == {(7, "completed"), (999, "failed")}
        assert next(item for item in items if item["issue_number"] == 7)["result"]["summary"] == "Layout regression."
        assert second.get("/api/tasks").json()["items"] == []
        assert len(first.get("/api/activity").json()["items"]) == 4
        assert all(token == "Bearer user-one-token" for _, _, token in github_api)


def test_fix_tracks_provider_results_without_cross_account_access(workspace, github_api, monkeypatch):
    client, connect = workspace
    connect("account-one", 11, "user-one-token")
    connect("account-two", 12, "user-two-token")
    statuses = iter(["running", "completed"])

    async def start(service, **kwargs):
        assert service.token == "user-one-token"
        assert kwargs["user_prompt"] == "Fix the layout"
        return {"job_id": "job-example", "status": None,
                "pull_request_url": "https://github.com/example/private-repo/pull/17"}

    async def refresh(service, **kwargs):
        assert service.token == "user-one-token"
        assert kwargs["job_id"] == "job-example"
        return {"job_id": "job-example", "status": next(statuses)}

    monkeypatch.setattr(GitHubMCPService, "start_fix", start)
    monkeypatch.setattr(GitHubMCPService, "get_job_status", refresh)
    with client("account-one") as first, client("account-two") as second:
        path = "/issues/example/private-repo/7/fix"
        assert first.post(path, json={"prompt": "Fix the layout"}).status_code == 403
        monkeypatch.setitem(REPOSITORY, "permissions", {"pull": True})
        assert first.post(path, headers=WORKSPACE_HEADERS, json={"prompt": "Fix the layout"}).status_code == 403
        assert first.get("/api/tasks").json()["items"] == []
        monkeypatch.setitem(REPOSITORY, "permissions", {"push": True})
        response = first.post(path, headers=WORKSPACE_HEADERS, json={"prompt": "Fix the layout"})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "pending"
        task_id = response.json()["task_id"]
        path = f"/api/tasks/{task_id}/refresh"
        assert second.post(path, headers=WORKSPACE_HEADERS).status_code == 404
        assert first.post(path, headers=WORKSPACE_HEADERS).json()["status"] == "running"
        assert first.post(path, headers=WORKSPACE_HEADERS).json()["status"] == "completed"
        assert first.post(path, headers=WORKSPACE_HEADERS).json()["status"] == "completed"
        events = first.get("/api/activity").json()["items"]
        assert {(e["event"], e["status"]) for e in events} == {("fix_requested", "pending"), ("task_result", "completed")}


SUPABASE_USER_ID = "44b59e13-e1f8-4204-aa1e-9d4218777998"
SUPABASE_SUBJECT = "supabase:" + SUPABASE_USER_ID


@pytest.fixture
def supabase_github(workspace, github_api, monkeypatch):
    client, connect = workspace
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_PUBLISHABLE_KEY", SecretStr("sb_publishable_test"))
    monkeypatch.setattr(settings, "APP_BASE_URL", ORIGIN)
    session = {"user": {"id": SUPABASE_USER_ID, "identities": [
        {"provider": "github", "identity_data": {"sub": "29"}},
    ]}, "access_token": "supabase-token", "provider_token": "user-one-token", "expires_in": 3600}
    exchanges = []

    async def exchange(config, endpoint, payload, **params):
        exchanges.append((endpoint, params))
        assert config.auth_url == "https://project.supabase.co/auth/v1"
        assert payload["auth_code"] == "provider-code"
        assert len(payload["code_verifier"]) > 32
        assert params["grant_type"] == "pkce"
        return session

    async def user(github):
        assert github.token == "user-one-token"
        return {"id": 29, "login": "octo"}, {"repo"}

    monkeypatch.setattr(supabase_auth, "post", exchange)
    monkeypatch.setattr(GitHubService, "user", user)
    return client, session, exchanges


def test_github_signin_exchanges_code_and_loads_private_repositories(supabase_github):
    client, _, exchanges = supabase_github
    with client(None) as browser:
        signin = browser.get("/signin")
        assert "Continue with GitHub" in signin.text
        assert "Continue with Google" in signin.text
        assert "Continue with GitHub" not in browser.get("/signup").text
        auth = browser.get("/auth/github")
        target = urlsplit(auth.headers["location"])
        query = parse_qs(target.query)
        assert target.netloc == "project.supabase.co"
        assert query["provider"] == ["github"]
        assert query["scopes"] == ["repo"]
        assert query["prompt"] == ["select_account"]
        assert query["redirect_to"] == [ORIGIN + "/auth/supabase/callback"]
        assert query["code_challenge_method"] == ["s256"]
        assert "user-one-token" not in auth.headers["set-cookie"]
        callback = browser.get("/auth/supabase/callback", params={"code": "provider-code"})
        assert callback.headers["location"] == "/workspace"
        assert callback.headers["cache-control"] == "private, no-store"
        assert "user-one-token" not in str(callback.headers)
        assert browser.get("/workspace").status_code == 200
        assert browser.get("/api/workspace").json()["github"] == {"login": "octo"}
        assert browser.get("/api/repositories").json()["items"][0]["visibility"] == "private"
        assert browser.get("/issues/example/private-repo?state=open").json()["items"][0]["number"] == 7
        assert exchanges == [("token", {"grant_type": "pkce"})]
        assert "user-one-token" not in WorkspaceStore(SUPABASE_SUBJECT).connection()["token"]


def test_logout_clears_auth_cookies_and_revokes_the_session(supabase_github):
    client, _, exchanges = supabase_github
    with client(None) as browser, client(None) as replay:
        browser.get("/signin")
        browser.get("/auth/github")
        browser.get("/auth/supabase/callback", params={"code": "provider-code"})
        original_session = browser.cookies[SESSION_COOKIE]
        browser.get("/auth/github?mode=connect")
        assert {SESSION_COOKIE, FLOW_COOKIE, FORM_COOKIE}.issubset(browser.cookies.keys())

        logout = browser.post("/auth/logout")
        assert logout.status_code == 303
        assert logout.headers["location"] == "/"
        assert logout.headers["cache-control"] == "private, no-store"
        deleted = logout.headers.get_list("set-cookie")
        assert {header.split("=", 1)[0] for header in deleted if "Max-Age=0" in header} == {
            SESSION_COOKIE, FLOW_COOKIE, FORM_COOKIE,
        }
        assert not browser.cookies
        assert browser.get("/workspace").headers["location"] == "/signin"
        assert browser.get("/api/workspace").status_code == 401
        assert browser.get("/auth/supabase/callback", params={"code": "abandoned-code"}).headers["location"] == (
            "/signin?auth=confirmation-signin"
        )
        assert len(exchanges) == 1

        replay.cookies.set(SESSION_COOKIE, original_session)
        assert replay.get("/workspace").headers["location"] == "/signin"
        assert replay.get("/api/repositories").status_code == 401
        assert replay.post("/auth/logout").status_code == 303
        anonymous_logout = browser.post("/auth/logout")
        assert anonymous_logout.status_code == 401
        assert "set-cookie" not in anonymous_logout.headers

        browser.get("/auth/github")
        assert browser.get("/auth/supabase/callback", params={"code": "provider-code"}).headers["location"] == "/workspace"
        assert browser.cookies[SESSION_COOKIE] != original_session
        assert browser.get("/api/workspace").status_code == 200
        replay.cookies.set(SESSION_COOKIE, original_session)
        assert replay.get("/api/workspace").status_code == 401


def test_github_account_switch_keeps_workspace_and_credentials_isolated(supabase_github, monkeypatch):
    client, first_session, _ = supabase_github
    second_id = "84524fab-10b9-4aeb-8ae8-f6fa5daf0b2a"
    second_session = {
        "user": {"id": second_id, "identities": [{"provider": "github", "identity_data": {"sub": "30"}}]},
        "access_token": "supabase-user-two", "provider_token": "user-two-token", "expires_in": 3600,
    }
    identities = {"first-code": first_session, "second-code": second_session}
    verifiers = []
    second_requests = []
    first_github_get = GitHubService._get

    async def exchange(config, endpoint, payload, **params):
        assert endpoint == "token" and params["grant_type"] == "pkce"
        verifiers.append(payload["code_verifier"])
        return identities[payload["auth_code"]]

    async def user(github):
        return {
            "user-one-token": ({"id": 29, "login": "octo"}, {"repo"}),
            "user-two-token": ({"id": 30, "login": "other"}, {"repo"}),
        }[github.token]

    async def github_get(github, url, params=None):
        if github.token == "user-one-token":
            return await first_github_get(github, url, params)
        assert github.token == "user-two-token"
        second_requests.append(url)
        request = httpx.Request("GET", url)
        if url.endswith("/user/repos"):
            return httpx.Response(200, request=request, json=[
                {**REPOSITORY, "id": 84, "owner": {"login": "other"}, "name": "second-private-repo"},
            ])
        raise httpx.HTTPStatusError("not found", request=request, response=httpx.Response(404, request=request))

    monkeypatch.setattr(supabase_auth, "post", exchange)
    monkeypatch.setattr(GitHubService, "user", user)
    monkeypatch.setattr(GitHubService, "_get", github_get)
    with client(None) as browser:
        browser.get("/auth/github")
        browser.get("/auth/supabase/callback", params={"code": "first-code"})
        first_cookie = browser.cookies[SESSION_COOKIE]
        first_namespace = account_namespace(SUPABASE_SUBJECT)
        first_page = browser.get("/workspace")
        assert first_namespace in first_page.text
        selection = {"owner": "example", "repo": "private-repo"}
        assert browser.put("/api/workspace/repository", json=selection, headers=WORKSPACE_HEADERS).status_code == 200
        assert browser.get("/api/activity").json()["items"]

        browser.post("/auth/logout")
        second_auth = browser.get("/auth/github")
        assert parse_qs(urlsplit(second_auth.headers["location"]).query)["prompt"] == ["select_account"]
        assert browser.get("/auth/supabase/callback", params={"code": "second-code"}).headers["location"] == "/workspace"
        assert browser.cookies[SESSION_COOKIE] != first_cookie
        assert len(verifiers) == 2 and verifiers[0] != verifiers[1]
        second_namespace = account_namespace(f"supabase:{second_id}")
        second_page = browser.get("/workspace")
        assert second_namespace in second_page.text and first_namespace not in second_page.text
        assert second_page.headers["cache-control"] == "no-store"
        assert browser.get("/api/workspace").json()["github"] == {"login": "other"}
        assert browser.get("/api/workspace").json()["repository"] is None
        assert browser.get("/api/activity").json()["items"] == []
        assert browser.get("/api/tasks").json()["items"] == []
        stale_headers = {**WORKSPACE_HEADERS, "X-IssuePilot-Account": first_namespace}
        assert browser.get("/api/repositories", headers=stale_headers).status_code == 401
        assert browser.put("/api/workspace/repository", json=selection, headers=stale_headers).status_code == 401
        assert second_requests == []
        repos = browser.get("/api/repositories", headers={"X-IssuePilot-Account": second_namespace})
        assert [repo["full_name"] for repo in repos.json()["items"]] == ["other/second-private-repo"]
        assert browser.get("/issues/example/private-repo/7").status_code == 404
        assert WorkspaceStore(SUPABASE_SUBJECT).connection()["repository"]["full_name"] == "example/private-repo"


def test_github_connect_rejects_session_changes_and_different_accounts(supabase_github):
    client, _, exchanges = supabase_github
    other = "supabase:84524fab-10b9-4aeb-8ae8-f6fa5daf0b2a"
    with client(SUPABASE_SUBJECT) as first, client(other) as second:
        first.get("/auth/github?mode=connect")
        second.cookies.set("issuepilot_google", first.cookies.get("issuepilot_google"))
        callback = second.get("/auth/supabase/callback", params={"code": "provider-code"})
        assert callback.headers["location"].endswith("github=failed")
        assert not exchanges
        second.get("/auth/github?mode=connect")
        callback = second.get("/auth/supabase/callback", params={"code": "provider-code"})
        assert callback.headers["location"].endswith("github=account-mismatch")
        assert second.get("/api/workspace").json()["github"] is None
        callback = first.get("/auth/supabase/callback", params={"code": "provider-code"})
        assert callback.headers["location"] == "/workspace"
        assert first.get("/api/workspace").json()["github"] == {"login": "octo"}


def test_github_callback_handles_denial_and_missing_provider_token(supabase_github):
    client, session, exchanges = supabase_github
    with client(None) as browser:
        browser.get("/auth/github")
        denied = browser.get("/auth/supabase/callback", params={"error": "access_denied"})
        assert denied.headers["location"] == "/signin?auth=github-failed"
        assert not exchanges
        assert browser.get("/workspace").headers["location"] == "/signin"
        browser.get("/auth/github")
        session.pop("provider_token")
        callback = browser.get("/auth/supabase/callback", params={"code": "provider-code"})
        assert callback.headers["location"] == "/workspace?github=token-missing"
        assert browser.get("/api/workspace").json()["github"] is None


def test_revoked_github_token_prompts_reconnect(supabase_github, monkeypatch):
    client, _, _ = supabase_github
    with client(None) as browser:
        browser.get("/auth/github")
        browser.get("/auth/supabase/callback", params={"code": "provider-code"})

        async def revoked(github, url, params=None):
            request = httpx.Request("GET", url)
            raise httpx.HTTPStatusError("revoked", request=request, response=httpx.Response(401, request=request))

        monkeypatch.setattr(GitHubService, "_get", revoked)
        response = browser.get("/api/repositories")
        assert response.status_code == 409
        assert "Reconnect GitHub" in response.json()["detail"]
        assert browser.get("/workspace").status_code == 200


def test_settings_accept_existing_supabase_env_names(tmp_path):
    dot_env = tmp_path / ".env"
    dot_env.write_text("SUPABASE_URL=\nVITE_SUPABASE_URL=https://project.supabase.co\n"
                       "VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_test\n")
    resolved = Settings(_env_file=dot_env)
    assert resolved.SUPABASE_URL == "https://project.supabase.co"
    assert resolved.SUPABASE_PUBLISHABLE_KEY.get_secret_value() == "sb_publishable_test"


def test_vercel_requires_durable_storage(workspace, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(WorkspaceUnavailable):
        database_url()
    monkeypatch.setattr(settings, "WORKSPACE_DATABASE_URL", None)
    with pytest.raises(WorkspaceUnavailable):
        database_url()
    monkeypatch.setattr(settings, "WORKSPACE_DATABASE_URL", SecretStr("postgresql://db.example.test/workspace"))
    assert database_url() == "postgresql+psycopg://db.example.test/workspace"


def test_workspace_uses_supabase_ca_only_for_pooler_system_trust():
    pooler = "postgresql+psycopg://aws-0-example.pooler.supabase.com:5432/postgres"
    system_trust = "?sslmode=verify-full&sslrootcert=system"
    assert SUPABASE_POSTGRES_CA.is_file()
    assert _postgres_connect_args(pooler + system_trust) == {
        "connect_timeout": 5, "sslrootcert": str(SUPABASE_POSTGRES_CA),
    }
    assert _postgres_connect_args(pooler + "?sslmode=verify-full&sslrootcert=/my/ca.pem") == {
        "connect_timeout": 5,
    }
    assert _postgres_connect_args("postgresql+psycopg://db.example.test/postgres" + system_trust) == {
        "connect_timeout": 5,
    }


def test_copilot_status_uses_reported_state():
    result = GitHubMCPService._extract_job_result(
        {"job_id": "42", "pull_request_url": "https://github.com/example/private-repo/pull/17"}, "",
    )
    assert result["status"] is None
    assert result["pull_request_url"].endswith("/17")
    result = GitHubMCPService._extract_job_result(None, '{"status":"completed","conclusion":"failure"}')
    assert result["status"] == "failed"


def test_supabase_google_sign_in_still_starts(workspace, monkeypatch):
    client, _ = workspace
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_PUBLISHABLE_KEY", SecretStr("sb_publishable_test"))
    monkeypatch.setattr(settings, "APP_BASE_URL", ORIGIN)

    async def exchange(config, endpoint, payload, **params):
        assert config.auth_url == "https://project.supabase.co/auth/v1"
        assert endpoint == "token"
        assert payload["auth_code"] == "google-code"
        assert len(payload["code_verifier"]) > 32
        assert params == {"grant_type": "pkce"}
        return {"user": {"id": SUPABASE_USER_ID}, "access_token": "supabase-token",
                "provider_token": "google-provider-token", "expires_in": 3600}

    monkeypatch.setattr(supabase_auth, "post", exchange)
    with client(None) as browser:
        assert "Continue with Google" in browser.get("/signin").text
        assert "Continue with Google" not in browser.get("/signup").text
        oauth = browser.get("/auth/google?mode=signin")
        target = urlsplit(oauth.headers["location"])
        assert target.hostname == "project.supabase.co"
        assert parse_qs(target.query)["provider"] == ["google"]
        assert parse_qs(target.query)["redirect_to"] == [ORIGIN + "/auth/supabase/callback"]
        assert re.search(r"issuepilot_google=", oauth.headers["set-cookie"])
        callback = browser.get("/auth/supabase/callback", params={"code": "google-code"})
        assert callback.headers["location"] == "/workspace"
        assert browser.get("/api/workspace").json()["github"] is None


@pytest.mark.parametrize("provider", ["google", "github"])
def test_supabase_oauth_requires_the_callback_origin(supabase_github, monkeypatch, provider):
    production = "https://app.example.test"
    monkeypatch.setattr(settings, "APP_BASE_URL", production)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "legacy-client")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", SecretStr("legacy-secret"))
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", ORIGIN + "/auth/google/callback")

    for origin in (ORIGIN, "http://app.example.test", "https://app.example.test:8443"):
        with TestClient(app, base_url=origin, follow_redirects=False) as browser:
            response = browser.get(f"/auth/{provider}")
            assert response.headers["location"] == f"/signin?auth={provider}-wrong-origin"
            assert "set-cookie" not in response.headers

    with TestClient(app, base_url=production, follow_redirects=False) as browser:
        response = browser.get(f"/auth/{provider}")
        target = urlsplit(response.headers["location"])
        assert (target.hostname, target.path) == ("project.supabase.co", "/auth/v1/authorize")
        params = parse_qs(target.query)
        assert params["provider"] == [provider]
        assert params["redirect_to"] == [production + "/auth/supabase/callback"]
        assert "redirect_uri" not in params
        assert "Secure" in response.headers["set-cookie"]


def test_direct_google_oauth_uses_explicit_callback_without_supabase(workspace, monkeypatch):
    client, _ = workspace
    callback = ORIGIN + "/auth/google/callback"
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "legacy-client")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", SecretStr("legacy-secret"))
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", callback)

    with client(None) as browser:
        response = browser.get("/auth/google")
        target = urlsplit(response.headers["location"])
        assert target.hostname == "accounts.google.com"
        assert parse_qs(target.query)["redirect_uri"] == [callback]

    with TestClient(app, base_url="http://localhost:8000", follow_redirects=False) as browser:
        response = browser.get("/auth/google")
        assert response.headers["location"] == "/signin?auth=google-wrong-origin"
        assert "set-cookie" not in response.headers


def test_latest_triage_reuses_the_issue_returned_by_github(workspace, github_api, monkeypatch):
    client, connect = workspace
    connect("account-one", 11, "user-one-token")

    async def analyze(self, **kwargs):
        assert kwargs["body"] == ISSUE["body"]
        return TriageResult(classification="bug", priority="low", summary="Layout regression.",
                            suggested_labels=["bug"], maintainer_response="Thanks for the report.",
                            prompt_injection_detected=False, confidence=0.9)

    monkeypatch.setattr(TriageService, "analyze", analyze)
    with client("account-one") as browser:
        response = browser.post("/issues/example/private-repo/triage-latest", headers=WORKSPACE_HEADERS)
        assert response.status_code == 200, response.text
        assert response.json()["issue_number"] == ISSUE["number"]
        assert not any(url.endswith("/issues/7") for url, _, _ in github_api)


def test_signup_policy_and_rate_limit_are_scoped_to_valid_attempts(workspace, monkeypatch):
    client, _ = workspace
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_PUBLISHABLE_KEY", SecretStr("sb_publishable_test"))
    monkeypatch.setattr(settings, "APP_BASE_URL", ORIGIN)
    monkeypatch.setattr(auth, "attempts", OrderedDict())
    calls = []

    async def post(config, endpoint, payload, **params):
        calls.append((endpoint, payload["email"], payload["password"]))
        if endpoint == "signup":
            raise supabase_auth.SupabaseAuthError("email-rate-limited")
        raise supabase_auth.SupabaseAuthError("rejected")

    monkeypatch.setattr(supabase_auth, "post", post)
    with client(None) as browser:
        form = browser.get("/signup")
        token = re.search(r'name="csrf_token" value="([^"]+)"', form.text)[1]
        assert 'minlength="8"' in form.text
        assert "uppercase letter" in form.text
        fields = {"csrf_token": token, "name": "Taylor", "education": "Engineering", "email": "one@example.com"}
        for password in ("Aab123!", "aabb123!", "AABB123!", "Aabbcdd!", "Aabb1234") * 3:
            result = browser.post("/auth/signup", data={**fields, "password": password, "confirm_password": password})
            assert result.headers["location"] == "/signup?auth=weak-password"
        assert calls == []

        valid = {**fields, "password": "Aabb123!", "confirm_password": "Aabb123!"}
        for _ in range(10):
            assert browser.post("/auth/signup", data=valid).headers["location"] == "/signup?auth=email-rate-limited"
        assert browser.post("/auth/signup", data=valid).headers["location"] == "/signup?auth=rate-limited"
        other = browser.post("/auth/signup", data={**valid, "email": "two@example.com"})
        assert other.headers["location"] == "/signup?auth=email-rate-limited"
        signin = browser.post("/auth/signin", data={"csrf_token": token, "email": "one@example.com", "password": "legacy"})
        assert signin.headers["location"] == "/signin?auth=invalid-credentials"
        assert calls[-1] == ("token", "one@example.com", "legacy")


def test_google_callback_reports_configuration_error(supabase_github):
    client, _, exchanges = supabase_github
    with client(None) as browser:
        browser.get("/auth/google")
        response = browser.get("/auth/supabase/callback", params={"error": "redirect_uri_mismatch"})
        assert response.headers["location"] == "/signin?auth=google-config"
        assert not exchanges
