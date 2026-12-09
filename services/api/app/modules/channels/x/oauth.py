"""OAuth 2.0 Authorization Code with PKCE for X.

X only supports OAuth 2.0 for new apps (OAuth 1.0a retires 2027-01-31). The
access token lives two hours, so ``offline.access`` is always requested: it is
the only scope that yields the refresh token the connection needs to survive
past the first session.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import urlencode

import httpx

from ....config import settings

AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
REVOKE_URL = "https://api.x.com/2/oauth2/revoke"

# Everything the integration uses. Asking for less means a later feature
# silently 403s; asking for more makes the consent screen scarier than needed.
SCOPES = (
    "tweet.read",
    "tweet.write",
    "users.read",
    "dm.read",
    "dm.write",
    "media.write",
    "like.write",
    "bookmark.write",
    "offline.access",
)


class XOAuthError(Exception):
    """The token endpoint refused a grant.

    ``status`` is X's HTTP status: a 400 on refresh means the refresh token is
    dead (revoked, rotated elsewhere or expired) and the channel must be
    marked expired instead of retried forever.
    """

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"X OAuth {status}: {detail[:200]}")
        self.status = status
        self.detail = detail


def pkce_pair() -> tuple[str, str]:
    """A verifier and its S256 challenge (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorize_url(state: str, challenge: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": settings.X_CLIENT_ID,
        "redirect_uri": settings.X_REDIRECT_URI,
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


async def _token_request(data: dict) -> dict:
    """POST the token endpoint as a confidential client.

    The client id also goes in the body: X requires it for public clients and
    accepts it alongside HTTP Basic for confidential ones.
    """
    async with httpx.AsyncClient(timeout=20) as http:
        resp = await http.post(
            TOKEN_URL,
            data={**data, "client_id": settings.X_CLIENT_ID},
            auth=(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET),
        )
    if resp.status_code >= 400:
        raise XOAuthError(resp.status_code, resp.text)
    return resp.json()


async def exchange_code(code: str, verifier: str) -> dict:
    return await _token_request({
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": settings.X_REDIRECT_URI,
        "code_verifier": verifier,
    })


async def refresh_access_token(refresh_token: str) -> dict:
    return await _token_request({
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })


async def revoke_token(token: str) -> None:
    """Best-effort revocation on disconnect; X ignores unknown tokens."""
    async with httpx.AsyncClient(timeout=20) as http:
        await http.post(
            REVOKE_URL,
            data={"token": token, "token_type_hint": "access_token"},
            auth=(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET),
        )
