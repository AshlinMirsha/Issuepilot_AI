"""Server-side calls to the Supabase Auth API."""
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from app.config import settings


@dataclass(frozen=True)
class SupabaseConfig:
    auth_url: str
    publishable_key: str
    callback_url: str
    secret_key: str | None = None


class SupabaseAuthError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def selected() -> bool:
    return bool(settings.SUPABASE_URL or settings.SUPABASE_PUBLISHABLE_KEY)


def config() -> SupabaseConfig | None:
    url = (settings.SUPABASE_URL or "").rstrip("/")
    app_url = (settings.APP_BASE_URL or "").rstrip("/")
    key = settings.SUPABASE_PUBLISHABLE_KEY
    if not key or not key.get_secret_value().startswith("sb_publishable_"):
        return None
    try:
        service = urlsplit(url)
        app = urlsplit(app_url)
    except ValueError:
        return None
    if service.scheme != "https" or not service.hostname:
        return None
    if not app.hostname or not (app.scheme == "https" or (
        app.scheme == "http" and app.hostname in {"localhost", "127.0.0.1"}
    )):
        return None
    if any(uri.path or uri.query or uri.fragment or uri.username is not None for uri in (service, app)):
        return None
    secret = settings.SUPABASE_SECRET_KEY
    secret_key = secret.get_secret_value() if secret else None
    return SupabaseConfig(f"{url}/auth/v1", key.get_secret_value(), f"{app_url}/auth/supabase/callback",
                          secret_key if secret_key and secret_key.startswith("sb_secret_") else None)


async def post(settings: SupabaseConfig, endpoint: str, payload: dict[str, object],
               *, client_ip: str | None = None, **params: str) -> dict:
    headers = {"apikey": settings.publishable_key}
    if settings.secret_key and client_ip:
        headers = {"apikey": settings.secret_key, "Sb-Forwarded-For": client_ip}
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.post(f"{settings.auth_url}/{endpoint}", params=params, json=payload,
                                         headers=headers)
        if response.status_code == 429:
            try:
                body = response.json()
            except ValueError:
                body = {}
            if isinstance(body, dict) and "over_email_send_rate_limit" in (body.get("error_code"), body.get("code")):
                raise SupabaseAuthError("email-rate-limited")
            raise SupabaseAuthError("provider-rate-limited")
        data = response.json()
        if not isinstance(data, dict):
            raise SupabaseAuthError("password-unavailable")
        if response.is_error:
            if data.get("error_code") == "email_not_confirmed":
                raise SupabaseAuthError("email-not-confirmed")
            if data.get("error_code") == "weak_password":
                raise SupabaseAuthError("provider-password-policy")
            if response.status_code in {400, 422}:
                raise SupabaseAuthError("rejected")
            raise SupabaseAuthError("password-unavailable")
        return data
    except (httpx.HTTPError, ValueError):
        raise SupabaseAuthError("password-unavailable") from None


def session_identity(data: dict) -> tuple[str, int] | None:
    user = data.get("user")
    if not isinstance(user, dict) or not isinstance(data.get("access_token"), str) or not data["access_token"]:
        return None
    try:
        subject = str(UUID(user["id"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    expires_in = data.get("expires_in")
    if type(expires_in) is not int or expires_in <= 0:
        return None
    return subject, expires_in
