"""Thin X API v2 client: one place for auth, errors and rate limits.

The caller owns token refresh (see ``service.fresh_access_token``); this client
only sends the token it is given. ``http`` is injectable so tests never open a
socket.
"""
from __future__ import annotations

import httpx

API_BASE = "https://api.x.com/2"


class XError(Exception):
    """An X API request failed; ``status`` is X's HTTP status."""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"X API {status}: {detail[:200]}")
        self.status = status
        self.detail = detail


class XRateLimited(XError):
    """429: the caller must retry after ``retry_after`` seconds.

    Retries are only safe for reads and for sends whose outcome is known; an
    ambiguous send must never be retried blindly (it could double-message).
    """

    def __init__(self, retry_after: int):
        super().__init__(429, "rate limited")
        self.retry_after = retry_after


class XClient:
    """User-context calls for one connected X account."""

    def __init__(self, access_token: str, http: httpx.AsyncClient | None = None):
        self._token = access_token
        self._http = http

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"}

    async def get(self, path: str, params: dict | None = None) -> dict:
        url = API_BASE + path
        if self._http is not None:
            resp = await self._http.get(url, params=params, headers=self._headers())
        else:
            async with httpx.AsyncClient(timeout=20) as http:
                resp = await http.get(url, params=params, headers=self._headers())
        return self._unwrap(resp)

    async def post(self, path: str, body: dict) -> dict:
        url = API_BASE + path
        if self._http is not None:
            resp = await self._http.post(url, json=body, headers=self._headers())
        else:
            async with httpx.AsyncClient(timeout=20) as http:
                resp = await http.post(url, json=body, headers=self._headers())
        return self._unwrap(resp)

    async def delete(self, path: str) -> dict:
        url = API_BASE + path
        if self._http is not None:
            resp = await self._http.delete(url, headers=self._headers())
        else:
            async with httpx.AsyncClient(timeout=20) as http:
                resp = await http.delete(url, headers=self._headers())
        return self._unwrap(resp)

    @staticmethod
    def _unwrap(resp) -> dict:
        if resp.status_code == 429:
            raise XRateLimited(int(resp.headers.get("retry-after") or 60))
        if resp.status_code >= 400:
            try:
                detail = str(resp.json())
            except Exception:  # noqa: BLE001 - the status is the useful part
                detail = ""
            raise XError(resp.status_code, detail)
        return resp.json()

    async def get_me(self) -> dict:
        """The authenticated account, with the fields the profile UI shows."""
        data = await self.get("/users/me", {
            "user.fields": (
                "id,name,username,description,profile_image_url,"
                "profile_banner_url,url,location,public_metrics,verified,"
                "verified_type,created_at"
            ),
        })
        return data["data"]
