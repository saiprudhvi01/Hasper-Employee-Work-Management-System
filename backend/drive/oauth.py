"""Google OAuth 2.0 helpers for personal Gmail accounts.

Uses minimum necessary scope: https://www.googleapis.com/auth/drive.file
No secrets or refresh tokens are written to disk or hardcoded.
"""

from __future__ import annotations

import secrets
import time
import urllib.parse
from typing import Any, Dict

from google_auth_oauthlib.flow import Flow

from backend.config import get_settings

_STATE_TTL_SECONDS = 600
_pending_states: Dict[str, float] = {}


def _build_client_config() -> Dict[str, Any]:
    settings = get_settings()
    if not settings.google_oauth_configured:
        raise ValueError(
            "Google OAuth credentials are not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
        )
    return {
        "web": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.google_redirect_uri],
        }
    }


def _prune_states() -> None:
    now = time.monotonic()
    expired = [k for k, exp in _pending_states.items() if exp < now]
    for k in expired:
        _pending_states.pop(k, None)


def create_authorization_url() -> Dict[str, str]:
    settings = get_settings()
    _prune_states()
    state = secrets.token_urlsafe(32)
    _pending_states[state] = time.monotonic() + _STATE_TTL_SECONDS

    flow = Flow.from_client_config(
        _build_client_config(),
        scopes=settings.google_scopes,
        redirect_uri=settings.google_redirect_uri,
    )
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="false",
        state=state,
    )
    return {"authorization_url": auth_url, "state": state}


def verify_and_consume_state(state: str) -> bool:
    _prune_states()
    exp = _pending_states.pop(state, None)
    return exp is not None and exp >= time.monotonic()


def exchange_code_for_tokens(code: str) -> Dict[str, Any]:
    settings = get_settings()
    flow = Flow.from_client_config(
        _build_client_config(),
        scopes=settings.google_scopes,
        redirect_uri=settings.google_redirect_uri,
    )
    flow.fetch_token(code=code)
    creds = flow.credentials
    return {
        "refresh_token": creds.refresh_token or "",
        "scopes": list(creds.scopes or []),
        "expiry": creds.expiry.isoformat() if creds.expiry else None,
    }


def build_oauth_redirect_hint() -> str:
    settings = get_settings()
    parsed = urllib.parse.urlparse(settings.google_redirect_uri)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
