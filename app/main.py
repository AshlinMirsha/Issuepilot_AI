from hashlib import sha256
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.routes.auth import (
    FLOW_SECONDS, FORM_COOKIE, PASSWORD_HELP, PASSWORD_PATTERN, cookie_options, current_subject, encode_cookie,
    form_token, redirect, require_session, router as auth_router, signing_key,
)
from app.routes.chat import router as chat_router
from app.routes.issues import router as issues_router
from app.routes.workspace import router as workspace_router
from app.workspace_store import WorkspaceUnavailable

app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    debug=False,
    docs_url="/docs" if settings.APP_ENV == "development" else None,
    redoc_url=None,
    openapi_url="/openapi.json"
    if settings.APP_ENV == "development"
    else None
)
app.include_router(auth_router)
app.include_router(issues_router, dependencies=[Depends(require_session)])
app.include_router(chat_router, dependencies=[Depends(require_session)])
app.include_router(workspace_router)

STATIC_DIR = Path(__file__).parent / "static"


@app.exception_handler(WorkspaceUnavailable)
@app.exception_handler(SQLAlchemyError)
def workspace_storage_error(request: Request, error: Exception):
    detail = str(error) if isinstance(error, WorkspaceUnavailable) else "Workspace storage is unavailable. Try again."
    return JSONResponse({"detail": detail}, status_code=503)


@app.middleware("http")
async def private_account_data(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith(("/api/", "/issues/", "/auth/")):
        response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/assets/theme.css", include_in_schema=False)
def theme_stylesheet():
    return FileResponse(STATIC_DIR / "theme.css", media_type="text/css")


@app.get("/assets/inter-v4.1.woff2", include_in_schema=False)
def inter_font():
    return FileResponse(STATIC_DIR / "inter-v4.1.woff2", media_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/assets/workspace.js", include_in_schema=False)
def workspace_script():
    return FileResponse(STATIC_DIR / "workspace.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/")
def home():
    return FileResponse(
        STATIC_DIR / "landing.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/workspace", include_in_schema=False)
@app.get("/workspace/{view}", include_in_schema=False)
def workspace(request: Request, view: Literal["issues", "repositories", "tasks", "activity", "agents", "settings"] | None = None):
    subject = current_subject(request)
    if not subject:
        return redirect("/signin")
    namespace = sha256(subject.encode()).hexdigest()
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(
        html.replace("__ISSUEPILOT_HISTORY_NAMESPACE__", namespace),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/signin", include_in_schema=False)
@app.get("/signup", include_in_schema=False)
def account_page(request: Request):
    if current_subject(request):
        return redirect("/workspace")

    signup = request.url.path == "/signup"
    message = {
        "failed": "Google sign-in was not completed. Please try again.",
        "google-denied": "Google denied access. Try another account or check with your Google Workspace administrator.",
        "google-config": "Google rejected this app’s OAuth settings. Contact the IssuePilot administrator.",
        "unavailable": "Google sign-in is not configured for this deployment.",
        "google-wrong-origin": "Open IssuePilot on the address registered for Google sign-in and try again.",
        "github-failed": "GitHub sign-in was not completed. Try Continue with GitHub again.",
        "github-unavailable": "GitHub sign-in is unavailable. Check the Supabase settings for this deployment.",
        "github-wrong-origin": "Open IssuePilot on the address registered for its Supabase callback and try again.",
        "password-unavailable": "Email and password access is not available right now.",
        "invalid-form": "Check the form and try again.",
        "weak-password": PASSWORD_HELP,
        "provider-password-policy": "This deployment requires a stronger password. Add more characters and try again.",
        "password-mismatch": "Your passwords do not match.",
        "invalid-credentials": "The email or password is incorrect.",
        "signup-failed": "This account could not be created. If you already have an account, sign in.",
        "rate-limited": "Too many attempts. Wait a minute and try again.",
        "provider-rate-limited": "The sign-in service is receiving too many requests. Wait a few minutes and try again.",
        "email-rate-limited": "A confirmation email was sent recently or this service reached its email quota. Check your inbox before trying again later.",
        "check-email": "Check your email for a confirmation link. Then sign in to open your workspace.",
        "email-not-confirmed": "Confirm your email before signing in.",
        "confirmation-signin": "If you confirmed your email, sign in. For Google or GitHub, restart sign-in in this browser.",
    }.get(request.query_params.get("auth"), "")
    token = form_token(request)
    html = (STATIC_DIR / "account.html").read_text(encoding="utf-8")
    before_google, google_section, after_google = html.split("<!-- SIGNIN_ONLY -->")
    html = before_google + ("" if signup else google_section) + after_google
    html = (
        html.replace("__TITLE__", "Create your account" if signup else "Sign in to IssuePilot AI")
        .replace("__DESCRIPTION__", "Create an account to open your workspace." if signup else "Sign in with email, Google, or GitHub to open your workspace.")
        .replace("__MODE__", "signup" if signup else "signin")
        .replace("__SIGNIN_NAV__", '' if signup else 'class="theme-selection" aria-current="page"')
        .replace("__SIGNUP_NAV__", 'class="theme-selection" aria-current="page"' if signup else '')
        .replace("__FORM_LABEL__", "Create account" if signup else "Sign in")
        .replace("__SIGNUP_ONLY__", "" if signup else "hidden disabled")
        .replace("__PASSWORD_RULE__", f'minlength="8" pattern="{PASSWORD_PATTERN}" aria-describedby="password-help"' if signup else "")
        .replace("__PASSWORD_HELP__", PASSWORD_HELP)
        .replace("__PASSWORD_AUTOCOMPLETE__", "new-password" if signup else "current-password")
        .replace("__CSRF_TOKEN__", token)
        .replace("__SWITCH_PROMPT__", "Already have an account?" if signup else "New to IssuePilot?")
        .replace("__SWITCH_URL__", "/signin" if signup else "/signup")
        .replace("__SWITCH_LABEL__", "Sign in" if signup else "Sign up")
        .replace("__MESSAGE__", message)
    )
    response = HTMLResponse(html, headers={"Cache-Control": "no-store"})
    if len(signing_key()) >= 32:
        response.set_cookie(FORM_COOKIE, encode_cookie(FORM_COOKIE, token, FLOW_SECONDS),
                            max_age=FLOW_SECONDS, **cookie_options(request))
    return response


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
