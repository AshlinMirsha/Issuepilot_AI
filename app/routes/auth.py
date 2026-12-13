"""OAuth authorization code flows and signed application sessions."""
import base64
import hashlib
import re
import secrets
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from os import environ
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.database import account_database_url, add_account, find_account
from app.services import supabase_auth
from app.services.github_service import GitHubService
from app.workspace_store import WorkspaceStore, WorkspaceUnavailable, github_token_cipher

router = APIRouter(prefix="/auth", include_in_schema=False)
SESSION_COOKIE = "issuepilot_session"
FLOW_COOKIE = "issuepilot_google"
FORM_COOKIE = "issuepilot_form"
SESSION_SECONDS = 8 * 60 * 60
FLOW_SECONDS = 10 * 60
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+")
PASSWORD_PATTERN = r"(?=.*[A-Z])(?=.*[a-z])(?=.*[0-9])(?=.*[\x21-\x2F\x3A-\x40\x5B-\x60\x7B-\x7E]).{8,}"
PASSWORD_HELP = "Use at least 8 characters, including an uppercase letter, a lowercase letter, a number, and a symbol."
attempts: OrderedDict[tuple[str, ...], tuple[float, int]] = OrderedDict()
attempts_lock = Lock()


def signing_key() -> str:
    return settings.SESSION_SECRET.get_secret_value() if settings.SESSION_SECRET else ""


def legacy_google_enabled() -> bool:
    try:
        uri = urlsplit(settings.GOOGLE_REDIRECT_URI or "")
    except ValueError:
        return False
    secure_uri = uri.scheme == "https" or (
        uri.scheme == "http" and uri.hostname in {"localhost", "127.0.0.1"}
    )
    return bool(
        settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET
        and len(signing_key()) >= 32 and secure_uri and uri.hostname
        and not (uri.query or uri.fragment or uri.username)
        and uri.path == "/auth/google/callback"
    )


def encode_cookie(purpose: str, value: str, lifetime: int, **claims: str) -> str:
    return jwt.encode({
        **claims, "sub": value, "aud": purpose,
        "exp": datetime.now(timezone.utc) + timedelta(seconds=lifetime),
    }, signing_key(), algorithm="HS256")


def read_cookie(request: Request, name: str) -> dict:
    token = request.cookies.get(name)
    if not token or len(signing_key()) < 32:
        return {}
    try:
        return jwt.decode(token, signing_key(), algorithms=["HS256"], audience=name,
                          options={"require": ["exp", "sub", "aud"]})
    except jwt.InvalidTokenError:
        return {}


def read_session(request: Request) -> dict:
    session = read_cookie(request, SESSION_COOKIE)
    if not session:
        return {}
    if supabase_auth.selected():
        config = supabase_auth.config()
        if not config or session.get("issuer") != config.auth_url:
            return {}
    elif session.get("issuer"):
        return {}
    return session


def session_digest(request: Request) -> str:
    # The signed portion is stable even if the signature has another valid encoding.
    signed = request.cookies[SESSION_COOKIE].rsplit(".", 1)[0]
    return hashlib.sha256(signed.encode("ascii")).hexdigest()


def account_namespace(subject: str) -> str:
    return hashlib.sha256(subject.encode()).hexdigest()


def current_subject(request: Request) -> str | None:
    session = read_session(request)
    if not session or WorkspaceStore(session["sub"]).session_is_revoked(session_digest(request)):
        return None
    return session["sub"]


def require_session(request: Request) -> str:
    subject = current_subject(request)
    if not subject:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    expected_account = request.headers.get("X-IssuePilot-Account")
    if expected_account is not None and expected_account != account_namespace(subject):
        raise HTTPException(status_code=401, detail="The active account changed. Reload the workspace.")
    return subject


def cookie_options(request: Request) -> dict:
    return {
        "httponly": True, "samesite": "lax",
        "secure": request.url.scheme == "https" or request.url.hostname not in {"localhost", "127.0.0.1"},
    }


def redirect(location: str) -> RedirectResponse:
    return RedirectResponse(location, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })


def set_session(request: Request, response: RedirectResponse, subject: str,
                *, lifetime: int = SESSION_SECONDS, **claims: str) -> None:
    token = encode_cookie(SESSION_COOKIE, subject, lifetime, jti=secrets.token_urlsafe(24), **claims)
    response.set_cookie(SESSION_COOKIE, token,
                        max_age=lifetime, **cookie_options(request))


def form_token(request: Request) -> str:
    return read_cookie(request, FORM_COOKIE).get("sub") or secrets.token_urlsafe(32)


def new_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def set_supabase_flow(request: Request, response: RedirectResponse, verifier: str,
                      account_path: str, lifetime: int = FLOW_SECONDS, **claims: str) -> None:
    token = encode_cookie(FLOW_COOKIE, "supabase", lifetime, verifier=verifier,
                          account_path=account_path, **claims)
    response.set_cookie(FLOW_COOKIE, token, max_age=lifetime, **cookie_options(request))


def supabase_session(request: Request, response: RedirectResponse, config: supabase_auth.SupabaseConfig,
                     data: dict) -> bool:
    identity = supabase_auth.session_identity(data)
    if not identity:
        return False
    subject, expires_in = identity
    set_session(request, response, f"supabase:{subject}", lifetime=min(expires_in, SESSION_SECONDS),
                issuer=config.auth_url)
    response.headers["location"] = "/workspace"
    return True


async def supabase_password(request: Request, config: supabase_auth.SupabaseConfig,
                            email: str, password: str, profile: dict[str, str] | None) -> RedirectResponse:
    page = "/signup" if profile is not None else "/signin"
    payload: dict[str, object] = {"email": email, "password": password}
    upstream = supabase_client_options(request, config)
    try:
        if profile is not None:
            verifier, challenge = new_pkce()
            payload.update(data=profile, code_challenge=challenge, code_challenge_method="s256")
            data = await supabase_auth.post(config, "signup", payload, redirect_to=config.callback_url, **upstream)
        else:
            data = await supabase_auth.post(config, "token", payload, grant_type="password", **upstream)
    except supabase_auth.SupabaseAuthError as exc:
        problem = exc.code
        if problem == "rejected":
            problem = "signup-failed" if profile is not None else "invalid-credentials"
        return redirect(f"{page}?auth={problem}")

    response = redirect("/signin?auth=check-email" if profile is not None else "/signin?auth=invalid-credentials")
    if supabase_session(request, response, config, data):
        response.delete_cookie(FORM_COOKIE, **cookie_options(request))
    elif profile is not None:
        set_supabase_flow(request, response, verifier, "/signup", lifetime=24 * 60 * 60)
    return response


def client_address(request: Request) -> str | None:
    # On Vercel the platform sets this header. Elsewhere use the server's trusted ASGI client.
    forwarded = request.headers.get("x-vercel-forwarded-for") if environ.get("VERCEL") == "1" else None
    address = forwarded or (request.client.host if request.client else "")
    try:
        return str(ip_address(address))
    except ValueError:
        return None


def supabase_client_options(request: Request, config: supabase_auth.SupabaseConfig) -> dict[str, str]:
    address = client_address(request) if config.secret_key else None
    return {"client_ip": address} if address else {}


def allow_attempt(client: str, email: str, *, signup: bool) -> bool:
    now = monotonic()
    action = "signup" if signup else "signin"
    buckets = [((action, client, email), 10), ((action, client), 60)]
    with attempts_lock:
        updates = []
        for key, limit in buckets:
            since, count = attempts.get(key, (now, 0))
            if now - since >= 60:
                since, count = now, 0
            if count >= limit:
                return False
            updates.append((key, since, count + 1))
        for key, since, count in updates:
            attempts[key] = since, count
            attempts.move_to_end(key)
        while len(attempts) > 4096:
            attempts.popitem(last=False)
    return True


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def authenticate_password(url: str, email: str, password: str) -> str | None:
    account = find_account(url, email)
    digest = password_digest(password, account.password_salt if account else bytes(16))
    if account and secrets.compare_digest(digest, account.password_hash):
        return account.id
    return None


def register_password(url: str, email: str, password: str, name: str, education: str) -> str | None:
    subject = secrets.token_hex(16)
    salt = secrets.token_bytes(16)
    created = add_account(url, id=subject, email=email, name=name, education=education,
                          password_salt=salt, password_hash=password_digest(password, salt))
    return subject if created else None


@router.post("/signin")
@router.post("/signup")
async def password_account(request: Request):
    signup = request.url.path == "/auth/signup"
    page = "/signup" if signup else "/signin"
    config = supabase_auth.config()
    url = account_database_url() if not supabase_auth.selected() else None
    if not (config or url) or len(signing_key()) < 32:
        return redirect(f"{page}?auth=password-unavailable")
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        return redirect(f"{page}?auth=invalid-form")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 8192:
            return redirect(f"{page}?auth=invalid-form")
        body.extend(chunk)
    try:
        fields = parse_qs(body.decode(), max_num_fields=6, errors="strict")
    except ValueError:
        return redirect(f"{page}?auth=invalid-form")

    def field(name: str) -> str:
        values = fields.get(name, [])
        return values[0] if len(values) == 1 else ""

    expected = read_cookie(request, FORM_COOKIE).get("sub")
    if not expected or not secrets.compare_digest(field("csrf_token").encode(), expected.encode()):
        return redirect(f"{page}?auth=invalid-form")
    email, password = field("email").strip().casefold(), field("password")
    if not (len(email) <= 254 and EMAIL_PATTERN.fullmatch(email) and 1 <= len(password) <= 128):
        return redirect(f"{page}?auth={'invalid-form' if signup else 'invalid-credentials'}")
    profile = None
    if signup:
        name, education = field("name").strip(), field("education").strip()
        if not (1 <= len(name) <= 120 and 1 <= len(education) <= 120):
            return redirect(f"{page}?auth=invalid-form")
        if not re.fullmatch(PASSWORD_PATTERN, password):
            return redirect(f"{page}?auth=weak-password")
        if password != field("confirm_password"):
            return redirect(f"{page}?auth=password-mismatch")
        profile = {"full_name": name, "education": education}
    if not allow_attempt(client_address(request) or "unknown", email, signup=signup):
        return redirect(f"{page}?auth=rate-limited")
    if config:
        return await supabase_password(request, config, email, password, profile)

    try:
        if profile:
            subject = await run_in_threadpool(register_password, url, email, password, name, education)
        else:
            subject = await run_in_threadpool(authenticate_password, url, email, password)
    except (SQLAlchemyError, OSError, ImportError):
        return redirect(f"{page}?auth=password-unavailable")
    if not subject:
        return redirect(f"{page}?auth={'signup-failed' if signup else 'invalid-credentials'}")
    response = redirect("/workspace")
    set_session(request, response, f"password:{subject}")
    response.delete_cookie(FORM_COOKIE, **cookie_options(request))
    return response


def matches_callback_origin(request: Request, callback_url: str) -> bool:
    # The browser must return to the origin that received the PKCE cookie.
    incoming = urlsplit(str(request.url))
    callback = urlsplit(callback_url)
    if (incoming.scheme, incoming.hostname) != (callback.scheme, callback.hostname):
        return False
    default_port = 443 if callback.scheme == "https" else 80
    try:
        return (incoming.port or default_port) == (callback.port or default_port)
    except ValueError:
        return False


def google_oauth_problem(error: str, error_code: str = "") -> str:
    codes = {error, error_code}
    if codes & {"redirect_uri_mismatch", "invalid_client", "unauthorized_client", "provider_disabled"}:
        return "google-config"
    if codes & {"access_denied", "admin_policy_enforced", "org_internal", "disallowed_useragent"}:
        return "google-denied"
    return "failed"


def start_supabase_oauth(request: Request, config: supabase_auth.SupabaseConfig,
                         provider: str, account_path: str, subject: str = ""):
    verifier, challenge = new_pkce()
    params = {"provider": provider, "redirect_to": config.callback_url,
              "code_challenge": challenge, "code_challenge_method": "s256"}
    if provider == "github":
        params["scopes"] = "repo"
        params["prompt"] = "select_account"
    response = redirect(f"{config.auth_url}/authorize?{urlencode(params)}")
    set_supabase_flow(request, response, verifier, account_path, provider=provider, linking_subject=subject)
    return response


@router.get("/github")
def start_github_login(request: Request, mode: str = "signin"):
    subject = current_subject(request)
    if mode == "connect" and not subject:
        return redirect("/signin")
    config = supabase_auth.config()
    page = "/workspace/repositories?github=" if subject else "/signin?auth=github-"
    if not config or len(signing_key()) < 32:
        return redirect(page + "unavailable")
    if not matches_callback_origin(request, config.callback_url):
        return redirect(page + "wrong-origin")
    if subject and not github_token_cipher():
        return redirect(page + "storage-unavailable")
    return start_supabase_oauth(request, config, "github", "/signin", subject or "")


@router.get("/google")
def start_google_login(request: Request, mode: str = "signin"):
    account_path = "/signup" if mode == "signup" else "/signin"
    if supabase_auth.selected():
        config = supabase_auth.config()
        if not config or len(signing_key()) < 32:
            return redirect(f"{account_path}?auth=unavailable")
        if not matches_callback_origin(request, config.callback_url):
            return redirect(f"{account_path}?auth=google-wrong-origin")
        return start_supabase_oauth(request, config, "google", account_path)
    if not legacy_google_enabled():
        return redirect(f"{account_path}?auth=unavailable")
    if not matches_callback_origin(request, settings.GOOGLE_REDIRECT_URI or ""):
        return redirect(f"{account_path}?auth=google-wrong-origin")
    state = secrets.token_urlsafe(32)
    verifier, challenge = new_pkce()
    params = urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code", "scope": "openid", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    response = redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")
    response.set_cookie(FLOW_COOKIE, encode_cookie(FLOW_COOKIE, state, FLOW_SECONDS,
                                                  verifier=verifier, account_path=account_path),
                        max_age=FLOW_SECONDS, **cookie_options(request))
    return response


@router.get("/google/callback")
async def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if supabase_auth.selected() or not legacy_google_enabled():
        return redirect("/signin?auth=unavailable")
    flow = read_cookie(request, FLOW_COOKIE)
    account_path = "/signup" if flow.get("account_path") == "/signup" else "/signin"
    response = redirect(f"{account_path}?auth=failed")
    response.delete_cookie(FLOW_COOKIE, **cookie_options(request))
    expected_state = flow.get("sub")
    if not expected_state or not secrets.compare_digest(state.encode(), expected_state.encode()):
        return response
    if error:
        response.headers["location"] = f"{account_path}?auth={google_oauth_problem(error)}"
        return response
    if not code:
        return response

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            token_response = await client.post("https://oauth2.googleapis.com/token", data={
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET.get_secret_value(),
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code", "code": code,
                "code_verifier": flow["verifier"],
            })
            token_response.raise_for_status()
            access_token = token_response.json()["access_token"]
            profile = await client.get("https://openidconnect.googleapis.com/v1/userinfo",
                                       headers={"Authorization": f"Bearer {access_token}"})
            profile.raise_for_status()
            subject = profile.json()["sub"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return response

    if not isinstance(subject, str) or not subject or len(subject) > 255:
        return response
    response.headers["location"] = "/workspace"
    set_session(request, response, subject)
    return response


async def save_github_connection(subject: str, data: dict) -> str | None:
    provider_token = data.get("provider_token")
    if not isinstance(provider_token, str) or not provider_token:
        return "token-missing"
    cipher = github_token_cipher()
    if not cipher:
        return "storage-unavailable"
    try:
        profile, scopes = await GitHubService(token=provider_token).user()
        github_id, login = profile["id"], profile["login"]
        if type(github_id) is not int or not isinstance(login, str) or not login or len(login) > 100:
            return "token-invalid"
        identities = data["user"].get("identities") or []
        github_ids = {str(item["identity_data"]["sub"]) for item in identities
                      if item.get("provider") == "github" and (item.get("identity_data") or {}).get("sub")}
        if github_ids and str(github_id) not in github_ids:
            return "token-invalid"
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        return "token-invalid"
    try:
        store = await run_in_threadpool(WorkspaceStore, subject)
        encrypted = cipher.encrypt(provider_token.encode()).decode("ascii")
        await run_in_threadpool(store.connect, github_id, login, encrypted)
    except (WorkspaceUnavailable, SQLAlchemyError, OSError):
        return "storage-unavailable"
    return "limited-scope" if scopes is not None and "repo" not in scopes else None


@router.get("/supabase/callback")
async def supabase_callback(request: Request, code: str = "", error: str = "", error_code: str = ""):
    config = supabase_auth.config()
    if not config:
        return redirect("/signin?auth=unavailable")
    flow = read_cookie(request, FLOW_COOKIE)
    if code and flow.get("sub") != "supabase":
        return redirect("/signin?auth=confirmation-signin")
    page = "/signup" if flow.get("account_path") == "/signup" else "/signin"
    github = flow.get("provider") == "github"
    linking_subject = flow.get("linking_subject") if github else ""
    subject = await run_in_threadpool(current_subject, request) if github else None
    problem = "github-failed" if github else "failed"
    if flow.get("provider") == "google" and flow.get("sub") == "supabase":
        problem = google_oauth_problem(error, error_code)
    response = redirect("/workspace/repositories?github=failed" if linking_subject and subject else
                        f"{page}?auth={problem}")
    response.delete_cookie(FLOW_COOKIE, **cookie_options(request))
    if linking_subject and linking_subject != subject:
        return response
    verifier = flow.get("verifier")
    if not (error or error_code) and code and len(code) <= 2048 and verifier and flow.get("sub") == "supabase":
        try:
            data = await supabase_auth.post(config, "token", {"auth_code": code, "code_verifier": verifier},
                                            grant_type="pkce", **supabase_client_options(request, config))
        except supabase_auth.SupabaseAuthError as exc:
            if not github and exc.code == "provider-rate-limited":
                response.headers["location"] = f"{page}?auth={exc.code}"
            return response
        if github:
            identity = supabase_auth.session_identity(data)
            if not identity:
                return response
            github_subject = f"supabase:{identity[0]}"
            if subject and github_subject != subject:
                response.headers["location"] = "/workspace/repositories?github=account-mismatch"
                return response
            warning = await save_github_connection(github_subject, data)
            supabase_session(request, response, config, data)
            if warning:
                response.headers["location"] = f"/workspace?github={warning}"
        else:
            supabase_session(request, response, config, data)
    return response


@router.post("/logout")
def logout(request: Request):
    session = read_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    WorkspaceStore(session["sub"]).revoke_session(session_digest(request), session["exp"])
    response = redirect("/")
    for name in (SESSION_COOKIE, FLOW_COOKIE, FORM_COOKIE):
        response.delete_cookie(name, **cookie_options(request))
    return response
