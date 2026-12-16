"""Foodics OAuth 2.0 (authorization code) and API origins.

Two hosts matter and they are NOT the same path:
- the console that shows the consent screen: console.foodics.com
  (console-sandbox.foodics.com in the sandbox);
- the API: api.foodics.com/v5 (api-sandbox.foodics.com/v5), with the token
  endpoint at the origin root: /oauth/token (no /v5).

Which pair is used is decided by FOODICS_API_BASE: a base containing
"sandbox" points the console at the sandbox too, so a sandbox token can never
be minted against the production console by accident.
"""
from __future__ import annotations

from urllib.parse import urlencode, urlparse

import httpx

from ....config import settings


class FoodicsOAuthError(Exception):
    """Token exchange/revoke refused. ``status`` is Foodics' HTTP status."""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"Foodics OAuth {status}: {detail[:200]}")
        self.status = status
        self.detail = detail


def api_base() -> str:
    """The v5 API base, no trailing slash (e.g. https://api-sandbox.foodics.com/v5)."""
    return (settings.FOODICS_API_BASE or "https://api-sandbox.foodics.com/v5").rstrip("/")


def api_origin() -> str:
    parsed = urlparse(api_base())
    return f"{parsed.scheme}://{parsed.netloc}"


def console_origin() -> str:
    return (
        "https://console-sandbox.foodics.com"
        if "sandbox" in api_base()
        else "https://console.foodics.com"
    )


def authorize_url(state: str) -> str:
    return f"{console_origin()}/authorize?" + urlencode(
        {"client_id": settings.FOODICS_CLIENT_ID, "state": state}
    )


async def exchange_code(code: str, http: httpx.AsyncClient | None = None) -> dict:
    """Swap the (600 s) authorization code for the long-lived access token."""
    if not settings.FOODICS_CLIENT_ID or not settings.FOODICS_CLIENT_SECRET:
        raise FoodicsOAuthError(503, "Foodics app credentials are not configured")
    body = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": settings.FOODICS_CLIENT_ID,
        "client_secret": settings.FOODICS_CLIENT_SECRET,
        "redirect_uri": settings.FOODICS_REDIRECT_URI,
    }
    url = f"{api_origin()}/oauth/token"
    try:
        if http is not None:
            resp = await http.post(url, json=body)
        else:
            async with httpx.AsyncClient(timeout=20) as owned:
                resp = await owned.post(url, json=body)
    except httpx.HTTPError as exc:
        raise FoodicsOAuthError(0, f"unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise FoodicsOAuthError(resp.status_code, resp.text)
    return resp.json()


async def revoke_token(access_token: str, http: httpx.AsyncClient | None = None) -> bool:
    """Best-effort revoke (DELETE /v5/tokens/client). False when Foodics refused.

    Called on disconnect: the token must not stay alive on Foodics' side
    after the tenant removed the connection. A failure is logged by the
    caller, never raised - the local purge is what matters most.
    """
    if not access_token:
        return False
    url = f"{api_base()}/tokens/client"
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    try:
        if http is not None:
            resp = await http.delete(url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=20) as owned:
                resp = await owned.delete(url, headers=headers)
    except httpx.HTTPError:
        return False
    return resp.status_code < 400
