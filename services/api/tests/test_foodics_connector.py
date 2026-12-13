"""F0 - the Foodics connector: OAuth state, token vault, reauth, revoke."""
from urllib.parse import parse_qs, urlparse

import pytest

from app.config import settings
from app.modules.integrations.foodics import client as foodics_client
from app.modules.integrations.foodics import oauth, service
from app.modules.integrations.foodics.models import (
    FoodicsOAuthTransaction,
    PosConnection,
)
from app.modules.channels.service import decrypt_token

pytestmark = pytest.mark.asyncio

TOKEN = "foodics-token-1"


@pytest.fixture(autouse=True)
def _foodics_ready(monkeypatch):
    monkeypatch.setattr(settings, "FOODICS_CONNECT_ENABLED", True)
    monkeypatch.setattr(settings, "FOODICS_CLIENT_ID", "cid")
    monkeypatch.setattr(settings, "FOODICS_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(
        settings,
        "FOODICS_REDIRECT_URI",
        "http://localhost:8000/api/v1/integrations/foodics/callback",
    )
    monkeypatch.setattr(settings, "FOODICS_API_BASE", "https://api-sandbox.foodics.com/v5")


async def _start(client) -> str:
    res = client.post("/api/v1/integrations/foodics/connect")
    assert res.status_code == 200, res.text
    url = res.json()["authorize_url"]
    assert url.startswith("https://console-sandbox.foodics.com/authorize")
    return parse_qs(urlparse(url).query)["state"][0]


async def test_the_authorize_url_is_the_sandbox_console_and_state_is_hashed(db, client):
    state = await _start(client)

    row = (
        await db.execute(
            FoodicsOAuthTransaction.__table__.select()
        )
    ).first()
    assert row is not None
    # The raw state is never stored.
    assert row.state_hash != state
    assert row.status == "pending"
    assert row.browser_hash


async def test_the_callback_stores_an_encrypted_token(db, client, monkeypatch):
    state = await _start(client)

    async def _exchange(code):
        assert code == "the-code"
        return {"token_type": "Bearer", "access_token": TOKEN}

    monkeypatch.setattr(oauth, "exchange_code", _exchange)

    res = client.get(
        f"/api/v1/integrations/foodics/callback?code=the-code&state={state}",
        follow_redirects=False,
    )

    assert res.status_code in (302, 307)
    assert "foodics_connected=1" in res.headers["location"]
    row = (await db.execute(PosConnection.__table__.select())).first()
    assert row is not None
    # Encrypted at rest, readable only through the key.
    assert row.access_token != TOKEN
    assert decrypt_token(row.access_token) == TOKEN
    assert row.status == "active"


async def test_a_replayed_state_is_rejected(db, client, monkeypatch):
    state = await _start(client)

    async def _exchange(code):
        return {"access_token": TOKEN}

    monkeypatch.setattr(oauth, "exchange_code", _exchange)
    first = client.get(
        f"/api/v1/integrations/foodics/callback?code=c&state={state}",
        follow_redirects=False,
    )
    assert "foodics_connected=1" in first.headers["location"]

    second = client.get(
        f"/api/v1/integrations/foodics/callback?code=c&state={state}",
        follow_redirects=False,
    )
    assert "foodics_error=invalid_state" in second.headers["location"]


async def test_a_state_from_another_browser_is_rejected(db, client, monkeypatch):
    state = await _start(client)
    client.cookies.clear()  # the binding cookie is gone

    async def _exchange(code):  # must never be reached
        raise AssertionError("exchange must not run without the binding cookie")

    monkeypatch.setattr(oauth, "exchange_code", _exchange)

    res = client.get(
        f"/api/v1/integrations/foodics/callback?code=c&state={state}",
        follow_redirects=False,
    )

    assert "foodics_error=invalid_state" in res.headers["location"]


async def test_connect_is_refused_when_disabled(db, client, monkeypatch):
    monkeypatch.setattr(settings, "FOODICS_CONNECT_ENABLED", False)

    res = client.post("/api/v1/integrations/foodics/connect")

    assert res.status_code == 503


async def test_a_revoked_token_flips_the_connection_to_reauth(db):
    connection = PosConnection(
        tenant_id="tenant-1", provider="foodics", access_token="enc", status="active"
    )
    db.add(connection)
    await db.commit()

    await service.mark_needs_reauth(db, connection, "401 revoked")

    await db.refresh(connection)
    assert connection.status == "needs_reauth"
    assert "401" in connection.last_error


class _Resp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}
        self.text = str(payload or "")

    def json(self):
        return self._payload


class _Http:
    def __init__(self, response):
        self._response = response

    async def get(self, url, params=None, headers=None):
        return self._response


async def test_401_is_an_auth_error_not_a_generic_failure(monkeypatch):
    cl = foodics_client.FoodicsClient("tok", http=_Http(_Resp(401, {"message": "nope"})))
    with pytest.raises(foodics_client.FoodicsAuthError):
        await cl.get("/branches")


async def test_429_carries_retry_after(monkeypatch):
    cl = foodics_client.FoodicsClient(
        "tok", http=_Http(_Resp(429, {}, {"Retry-After": "17"}))
    )
    with pytest.raises(foodics_client.FoodicsRateLimited) as err:
        await cl.get("/branches")
    assert err.value.retry_after == 17


async def test_disconnect_revokes_and_purges(db, client, monkeypatch):
    state = await _start(client)

    async def _exchange(code):
        return {"access_token": TOKEN}

    monkeypatch.setattr(oauth, "exchange_code", _exchange)
    client.get(
        f"/api/v1/integrations/foodics/callback?code=c&state={state}",
        follow_redirects=False,
    )
    row = (await db.execute(PosConnection.__table__.select())).first()

    revoked: list[str] = []

    async def _revoke(token):
        revoked.append(token)
        return True

    monkeypatch.setattr(oauth, "revoke_token", _revoke)
    res = client.delete(f"/api/v1/integrations/foodics/{row.id}")
    assert res.status_code == 204
    assert revoked == [TOKEN]
    assert (await db.execute(PosConnection.__table__.select())).first() is None
