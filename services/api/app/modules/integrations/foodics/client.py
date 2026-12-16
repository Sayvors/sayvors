"""Foodics v5 API client: one place for auth, errors and rate limits.

The token belongs to the merchant and never expires, so a 401/403 is not a
transient failure - it means they revoked us. That surfaces as
``FoodicsAuthError`` and the caller flips the connection to ``needs_reauth``
instead of retrying forever.
"""
from __future__ import annotations

import httpx

from . import oauth


class FoodicsError(Exception):
    """A Foodics request failed; ``status`` is their HTTP status."""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"Foodics API {status}: {detail[:200]}")
        self.status = status
        self.detail = detail


class FoodicsAuthError(FoodicsError):
    """401/403: access was revoked (or the token is wrong). Reauth needed."""


class FoodicsRateLimited(FoodicsError):
    """429: back off for ``retry_after`` seconds (90 req/min per token+IP)."""

    def __init__(self, retry_after: int):
        super().__init__(429, "rate limited")
        self.retry_after = retry_after


class FoodicsClient:
    """Calls for one connected Foodics business.

    ``http`` is injectable so tests never open a socket.
    """

    def __init__(self, access_token: str, http: httpx.AsyncClient | None = None):
        self._token = access_token
        self._http = http

    def _headers(self) -> dict:
        # "Bearer" is case sensitive on Foodics' side, and the API requires
        # both the Accept and Content-Type headers on every request.
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def get(self, path: str, params: dict | None = None) -> dict:
        url = oauth.api_base() + path
        if self._http is not None:
            resp = await self._http.get(url, params=params, headers=self._headers())
        else:
            async with httpx.AsyncClient(timeout=20) as http:
                resp = await http.get(url, params=params, headers=self._headers())
        # Their rate headers feed the shared gate before the error is raised,
        # so a 429 pauses every caller on this host.
        from .ratelimit import observe_headers

        await observe_headers(getattr(resp, "headers", {}))
        return self._unwrap(resp)

    @staticmethod
    def _unwrap(resp) -> dict:
        if resp.status_code in (401, 403):
            raise FoodicsAuthError(resp.status_code, resp.text[:200])
        if resp.status_code == 429:
            raise FoodicsRateLimited(int(resp.headers.get("Retry-After") or 60))
        if resp.status_code >= 400:
            raise FoodicsError(resp.status_code, resp.text[:200])
        try:
            return resp.json()
        except ValueError:
            return {}

    async def branches(self, **params) -> dict:
        """Paged branches; callers bound the pages they read."""
        return await self.get("/branches", params or None)

    async def products(self, **params) -> dict:
        """Paged menu products; callers bound the pages they read."""
        return await self.get("/products", params or None)

    async def orders(self, **params) -> dict:
        """Paged orders; callers bound the pages they read and send only
        Foodics' own documented params (no invented filters)."""
        return await self.get("/orders", params or None)

    async def whoami(self) -> dict:
        """The business, owner and token scopes - the connect-time identity."""
        payload = await self.get("/whoami")
        return payload.get("data") or {}
