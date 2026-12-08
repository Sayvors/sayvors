"""X OAuth 2.0 PKCE: protocol helpers, one-time state, token refresh.

The security contract under test: the browser never chooses the tenant, a
state is usable exactly once, tokens are encrypted at rest, and a dead
refresh grant expires the channel instead of retrying forever.
"""
import base64
import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from app.modules.channels.x import oauth, service
from app.modules.channels.x.client import XClient


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def test_pkce_pair_is_s256():
    verifier, challenge = oauth.pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == _challenge(verifier)


def test_authorize_url_carries_every_required_parameter(monkeypatch):
    monkeypatch.setattr(oauth.settings, "X_CLIENT_ID", "client-1")
    monkeypatch.setattr(oauth.settings, "X_REDIRECT_URI", "http://localhost:8000/cb")

    params = parse_qs(urlparse(oauth.authorize_url("state-1", "challenge-1")).query)

    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["client-1"]
    assert params["redirect_uri"] == ["http://localhost:8000/cb"]
    assert params["code_challenge"] == ["challenge-1"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == ["state-1"]
    assert params["scope"][0].split() == list(oauth.SCOPES)
    assert "offline.access" in params["scope"][0]


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200, text: str = ""):
        self._payload = payload
        self.status_code = status
        self.text = text

    def json(self):
        return self._payload


class _FakeHttp:
    last: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *, data, auth):
        type(self).last = {"url": url, "data": data, "auth": auth}
        return _FakeResponse({
            "token_type": "bearer", "access_token": "at",
            "refresh_token": "rt", "expires_in": 7200,
        })


@pytest.mark.asyncio
async def test_exchange_code_posts_the_verifier(monkeypatch):
    monkeypatch.setattr(oauth.httpx, "AsyncClient", _FakeHttp)
    monkeypatch.setattr(oauth.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(oauth.settings, "X_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(oauth.settings, "X_REDIRECT_URI", "http://localhost:8000/cb")

    tokens = await oauth.exchange_code("code-1", "verifier-1")

    assert tokens["access_token"] == "at"
    sent = _FakeHttp.last
    assert sent["url"] == oauth.TOKEN_URL
    assert sent["data"]["grant_type"] == "authorization_code"
    assert sent["data"]["code_verifier"] == "verifier-1"
    assert sent["auth"] == ("cid", "csecret")


@pytest.mark.asyncio
async def test_refresh_uses_the_refresh_grant(monkeypatch):
    monkeypatch.setattr(oauth.httpx, "AsyncClient", _FakeHttp)
    monkeypatch.setattr(oauth.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(oauth.settings, "X_CLIENT_SECRET", "csecret")

    await oauth.refresh_access_token("rt-1")

    assert _FakeHttp.last["data"] == {
        "grant_type": "refresh_token", "refresh_token": "rt-1", "client_id": "cid",
    }


async def _tokens(code: str, verifier: str) -> dict:
    return {"access_token": "at", "refresh_token": "rt", "expires_in": 7200}


async def _me(self) -> dict:
    return {"id": "2244994945", "username": "XDevelopers", "name": "Developers"}


@pytest.mark.asyncio
async def test_state_is_tenant_bound_one_time_and_tokens_are_encrypted(db, monkeypatch):
    monkeypatch.setattr(service.settings, "X_CONNECT_ENABLED", True)
    monkeypatch.setattr(service.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(service.settings, "X_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(oauth, "exchange_code", _tokens)
    monkeypatch.setattr(XClient, "get_me", _me)

    url, nonce = await service.start_connect(db, "tenant-a")
    state = parse_qs(urlparse(url).query)["state"][0]

    channel = await service.complete_connect(
        db, state=state, code="c1", browser_nonce=nonce
    )
    assert channel.user_id == "tenant-a"
    assert channel.platform == "x"
    assert channel.platform_user_id == "2244994945"
    assert channel.access_token != "at"  # encrypted at rest

    from app.modules.channels.service import decrypt_token

    assert decrypt_token(channel.access_token) == "at"

    with pytest.raises(service.XConnectError):
        await service.complete_connect(
            db, state=state, code="c2", browser_nonce=nonce
        )


@pytest.mark.asyncio
async def test_a_state_planted_in_another_browser_is_rejected(db, monkeypatch):
    """Consent phishing: the approve URL is opened by a different browser."""
    monkeypatch.setattr(service.settings, "X_CONNECT_ENABLED", True)
    monkeypatch.setattr(service.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(service.settings, "X_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(oauth, "exchange_code", _tokens)
    monkeypatch.setattr(XClient, "get_me", _me)

    url, nonce = await service.start_connect(db, "tenant-a")
    state = parse_qs(urlparse(url).query)["state"][0]

    with pytest.raises(service.XConnectError):
        await service.complete_connect(
            db, state=state, code="c1", browser_nonce="someone-elses-browser"
        )
    with pytest.raises(service.XConnectError):
        await service.complete_connect(db, state=state, code="c1", browser_nonce=None)

    # A fresh flow in the right browser still completes.
    url2, nonce2 = await service.start_connect(db, "tenant-a")
    state2 = parse_qs(urlparse(url2).query)["state"][0]
    channel = await service.complete_connect(
        db, state=state2, code="c2", browser_nonce=nonce2
    )
    assert channel.platform == "x"


@pytest.mark.asyncio
async def test_connect_is_refused_when_the_flag_is_off(db, monkeypatch):
    monkeypatch.setattr(service.settings, "X_CONNECT_ENABLED", False)

    with pytest.raises(service.XConnectError):
        await service.start_connect(db, "tenant-a")


@pytest.mark.asyncio
async def test_refresh_rotates_and_is_skipped_while_valid(db, monkeypatch):
    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token

    channel = Channel(
        id="x-ch", user_id="t1", platform="x", platform_user_id="1",
        listing_key="1", status="active",
        access_token=encrypt_token("old"), refresh_token=encrypt_token("rt-1"),
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    db.add(channel)
    await db.commit()

    calls: list[str] = []

    async def _refresh(refresh_token: str) -> dict:
        calls.append(refresh_token)
        return {"access_token": "new", "refresh_token": "rt-2", "expires_in": 7200}

    monkeypatch.setattr(oauth, "refresh_access_token", _refresh)

    assert await service.fresh_access_token(db, channel) == "new"
    assert calls == ["rt-1"]
    assert channel.refresh_token != "rt-2"  # rotated value is encrypted

    # A second call inside the validity window spends nothing.
    assert await service.fresh_access_token(db, channel) == "new"
    assert calls == ["rt-1"]


@pytest.mark.asyncio
async def test_a_refused_refresh_expires_the_channel(db, monkeypatch):
    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token

    channel = Channel(
        id="x-ch-2", user_id="t1", platform="x", platform_user_id="2",
        listing_key="2", status="active",
        access_token=encrypt_token("old"), refresh_token=encrypt_token("dead"),
        token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    db.add(channel)
    await db.commit()

    async def _refresh(refresh_token: str) -> dict:
        raise oauth.XOAuthError(400, "invalid_grant")

    monkeypatch.setattr(oauth, "refresh_access_token", _refresh)

    with pytest.raises(service.XConnectError):
        await service.fresh_access_token(db, channel)
    assert channel.status == "expired"


def test_connect_endpoint_is_gated_by_the_flag(client, monkeypatch):
    from app.modules.channels.x import router as x_router

    monkeypatch.setattr(x_router.settings, "X_CONNECT_ENABLED", False)

    assert client.post("/api/v1/channels/x/connect").status_code == 403


def test_connect_endpoint_returns_the_authorize_url(client, monkeypatch):
    from app.modules.channels.x import router as x_router

    monkeypatch.setattr(x_router.settings, "X_CONNECT_ENABLED", True)
    monkeypatch.setattr(x_router.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(x_router.settings, "X_CLIENT_SECRET", "csecret")

    res = client.post("/api/v1/channels/x/connect")

    assert res.status_code == 200
    assert res.json()["authorize_url"].startswith("https://x.com/i/oauth2/authorize?")
    # The browser binding cookie is httpOnly and rides the same response.
    cookie = res.headers.get("set-cookie", "")
    assert "oauth_bind_x=" in cookie
    assert "httponly" in cookie.lower()


def test_callback_maps_an_api_forbidden_to_a_safe_code(client, monkeypatch):
    """The browser gets a fixed code; X's detail stays in the server log."""
    from app.modules.channels.x import router as x_router
    from app.modules.channels.x.client import XError

    async def _fail(db, *, state, code, browser_nonce=None):
        raise XError(403, "client-not-enrolled")

    monkeypatch.setattr(x_router._service, "complete_connect", _fail)

    res = client.get(
        "/api/v1/channels/x/callback?code=c&state=s", follow_redirects=False
    )

    assert res.status_code in (302, 307)
    assert "x_error=forbidden" in res.headers["location"]
