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


def _cookie_domain(request: Request | None) -> str | None:
    """Share the binding across web/API subdomains when that is configured.

    The connect starts on the web origin (the SPA proxies the API) while the
    provider redirects the browser to the API origin, so in a deployed
    environment the cookie must span both - COOKIE_DOMAIN is exactly that
    parent domain. On localhost (or any host outside it) it stays host-only:
    a .sayvors.com cookie would be rejected by the browser there.
    """
    configured = (settings.COOKIE_DOMAIN or "").strip().lstrip(".").lower()
    if not configured or request is None:
        return None
    host = (request.headers.get("host") or "").split(":")[0].strip().lower()
    if host == configured or host.endswith("." + configured):
        return "." + configured
    return None


def set_binding_cookie(
    response: Response, provider: str, nonce: str, request: Request | None = None
) -> None:
    """httpOnly + SameSite=Lax: sent on the provider's top-level GET redirect.

    Host-only unless COOKIE_DOMAIN covers the request host, in which case it
    is scoped to that parent domain so the callback on the API subdomain can
    read what the connect on the web subdomain set.
    """
    response.set_cookie(
        key=_cookie_name(provider),
        value=nonce,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        max_age=TTL_SECONDS,
        path="/",
        domain=_cookie_domain(request),
    )


def clear_binding_cookie(
    response: Response, provider: str, request: Request | None = None
) -> None:
    # The domain must match the one that set it, or the browser keeps it.
    response.delete_cookie(
        _cookie_name(provider), path="/", domain=_cookie_domain(request)
    )


def read_binding(request: Request, provider: str) -> str | None:
    return request.cookies.get(_cookie_name(provider))
