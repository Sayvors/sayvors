"""Bind an OAuth state to the browser that started the connect flow.

Without this, the authorize URL is a bearer capability: whoever opens it and
approves links THEIR provider account to the tenant that created the state
(consent phishing / login CSRF). The nonce lives in a short-lived httpOnly
cookie and only its hash is stored with the server-side state, so the
callback must present both halves.

A state stored without a binding (rows created before this shipped, or by
server-side scripts) keeps its previous behavior for its short TTL; every
binding created through a browser connect is enforced.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from fastapi import Request, Response

from ...config import settings

COOKIE_PREFIX = "oauth_bind_"
# One connect is a minute of user time; ten minutes matches the state TTL.
TTL_SECONDS = 600


def new_binding() -> tuple[str, str]:
    """(nonce for the cookie, hash to store server-side)."""
    nonce = secrets.token_urlsafe(32)
    return nonce, binding_hash(nonce)


def binding_hash(nonce: str | None) -> str:
    return hashlib.sha256((nonce or "").encode()).hexdigest()


def matches(stored_hash: str | None, presented_nonce: str | None) -> bool:
    """True when the callback's cookie proves this browser started the flow."""
    if not stored_hash:
        return True
    if not presented_nonce:
        return False
    return hmac.compare_digest(stored_hash, binding_hash(presented_nonce))


def _cookie_name(provider: str) -> str:
    return COOKIE_PREFIX + provider


def set_binding_cookie(response: Response, provider: str, nonce: str) -> None:
    """httpOnly + SameSite=Lax: sent on the provider's top-level GET redirect.

    Deliberately host-only (no COOKIE_DOMAIN): the connect POST and the
    callback both hit the API origin, and the nonce has no business being
    readable or replayable from sibling subdomains.
    """
    response.set_cookie(
        key=_cookie_name(provider),
        value=nonce,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        max_age=TTL_SECONDS,
        path="/",
    )


def clear_binding_cookie(response: Response, provider: str) -> None:
    response.delete_cookie(_cookie_name(provider), path="/")


def read_binding(request: Request, provider: str) -> str | None:
    return request.cookies.get(_cookie_name(provider))
