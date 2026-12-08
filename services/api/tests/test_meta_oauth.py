"""Meta OAuth transaction tests: valid/invalid/expired/reused/wrong-tenant."""
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.modules.channels.meta import oauth as _oauth
from app.modules.channels.meta import service as _service
from app.modules.channels.meta.models import MetaConnection, MetaOAuthTransaction

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _meta_connect_flags_enabled(monkeypatch):
    """OAuth mechanics tests exercise the flow, so open both providers.

    Production defaults are false; the dedicated flag tests cover that.
    """
    monkeypatch.setattr(
        "app.modules.channels.meta.router.settings.META_FACEBOOK_CONNECT_ENABLED",
        True,
    )
    monkeypatch.setattr(
        "app.modules.channels.meta.router.settings.META_INSTAGRAM_CONNECT_ENABLED",
        True,
    )


async def test_create_and_consume_valid(db):
    state, row = await _oauth.create_transaction(db, "tenant-a", "whatsapp")
    assert state and row.status == "pending"

    claimed = await _oauth.consume_transaction(db, state, "whatsapp")
    assert claimed is not None
    assert claimed.tenant_id == "tenant-a"
    assert claimed.status == "completed"


async def test_consume_invalid_state(db):
    assert await _oauth.consume_transaction(db, "nope-not-real", "whatsapp") is None


async def test_consume_reused_state(db):
    state, _ = await _oauth.create_transaction(db, "tenant-a", "facebook")
    assert await _oauth.consume_transaction(db, state, "facebook") is not None
    # One-time use: second claim fails.
    assert await _oauth.consume_transaction(db, state, "facebook") is None


async def test_consume_expired_state(db):
    state, row = await _oauth.create_transaction(db, "tenant-a", "instagram")
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.add(row)
    await db.commit()

    assert await _oauth.consume_transaction(db, state, "instagram") is None
    await db.refresh(row)
    assert row.status == "expired"


async def test_consume_wrong_provider(db):
    state, _ = await _oauth.create_transaction(db, "tenant-a", "whatsapp")
    assert await _oauth.consume_transaction(db, state, "facebook") is None


async def test_state_bound_to_original_tenant(db):
    """The tenant comes from the row — a callback can never rebind it."""
    state, _ = await _oauth.create_transaction(db, "tenant-original", "whatsapp")
    claimed = await _oauth.consume_transaction(db, state, "whatsapp")
    assert claimed is not None
    assert claimed.tenant_id == "tenant-original"


async def test_create_unknown_provider(db):
    with pytest.raises(ValueError):
        await _oauth.create_transaction(db, "tenant-a", "tiktok")


async def test_callback_resolves_instagram_state_on_facebook_url(
    client, engine, db, monkeypatch
):
    """Both Login dialogs share one redirect URI (the facebook callback).

    An Instagram transaction arriving at /facebook/callback must resolve
    its provider from the state row — never be rejected as expired.
    """
    tenant = "test-user-0000-0000-0000-000000000001"
    state, _ = await _oauth.create_transaction(db, tenant, "instagram")

    class _FakeAdapter:
        async def exchange_code(self, code, redirect_uri=None):
            return {"access_token": "fake-ig-token", "token_type": "bearer"}

    monkeypatch.setattr(_service, "get_adapter", lambda _p: _FakeAdapter())

    resp = client.get(
        "/api/v1/meta/facebook/callback",
        params={"code": "fake-code", "state": state},
        headers={"host": "localhost"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    location = resp.headers.get("location", "")
    assert "meta_error" not in location
    # IG reuses the Facebook credentials row; frontend continues there.
    assert "meta_connected=facebook" in location

    rows = (await db.execute(select(MetaConnection))).scalars().all()
    assert len(rows) == 2
    assert {r.provider for r in rows} == {"facebook", "instagram"}
    assert all(r.tenant_id == tenant for r in rows)
    # The instagram row is a marker riding the Facebook credential — the
    # channels page reads it, or the IG card offers Connect forever.
    ig_row = next(r for r in rows if r.provider == "instagram")
    assert ig_row.connection_type == "via_facebook"


async def test_callback_returns_to_the_origin_that_started_connect(
    client, engine, db, monkeypatch
):
    """Connect started from a tunnel/domain records that origin on the
    transaction, and the OAuth return redirects THERE — not to
    FRONTEND_URL, which would drop a tunnel-browsing tenant on localhost."""
    tenant = "test-user-0000-0000-0000-000000000001"

    class _FakeAdapter:
        def build_auth_entry(self, state):
            seen_states.append(state)
            return {"auth_url": f"https://facebook.com/dialog?state={state}"}

        async def exchange_code(self, code, redirect_uri=None):
            return {"access_token": "fake-fb-token", "token_type": "bearer"}

        async def discover_assets(self, credentials):
            return []

    seen_states: list[str] = []
    monkeypatch.setattr(_service, "get_adapter", lambda _p: _FakeAdapter())

    resp = client.post(
        "/api/v1/meta/facebook/connect",
        headers={"host": "any.api.example", "origin": "https://my-tunnel.example"},
    )
    assert resp.status_code == 200
    row = (await db.execute(
        select(MetaOAuthTransaction).where(
            MetaOAuthTransaction.tenant_id == tenant,
            MetaOAuthTransaction.provider == "facebook",
        )
    )).scalar_one()
    assert row.transaction_metadata.get("frontend_origin") == "https://my-tunnel.example"

    resp = client.get(
        "/api/v1/meta/facebook/callback",
        params={"code": "fake-code", "state": seen_states[0]},
        headers={"host": "callback.example"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    location = resp.headers.get("location", "")
    # The tenant lands on the origin their connect came from…
    assert location.startswith("https://my-tunnel.example/dashboard/channels")
    assert "meta_connected=facebook" in location
    # …never on FRONTEND_URL (the localhost trap), and never on the
    # callback request's own host.
    assert "localhost" not in location
    assert "callback.example" not in location


async def test_connect_records_next_path_and_callback_returns_to_it(
    client, engine, db, monkeypatch
):
    """A connect started from an onboarding screen resumes on that screen.

    The channels page and the per-channel wizard are different routes; without
    this the OAuth return always dropped the tenant on /dashboard/channels.
    """
    tenant = "test-user-0000-0000-0000-000000000001"
    seen_states: list[str] = []

    class _FakeAdapter:
        def build_auth_entry(self, state):
            seen_states.append(state)
            return {"auth_url": f"https://facebook.com/dialog?state={state}"}

        async def exchange_code(self, code, redirect_uri=None):
            return {"access_token": "fake-fb-token", "token_type": "bearer"}

        async def discover_assets(self, credentials):
            return []

    monkeypatch.setattr(_service, "get_adapter", lambda _p: _FakeAdapter())

    resp = client.post(
        "/api/v1/meta/facebook/connect",
        params={"next": "/dashboard/channels/facebook/connect"},
        headers={"host": "any.api.example", "origin": "https://app.example"},
    )
    assert resp.status_code == 200
    row = (await db.execute(
        select(MetaOAuthTransaction).where(
            MetaOAuthTransaction.tenant_id == tenant,
            MetaOAuthTransaction.provider == "facebook",
        )
    )).scalar_one()
    assert row.transaction_metadata.get("next") == "/dashboard/channels/facebook/connect"

    resp = client.get(
        "/api/v1/meta/facebook/callback",
        params={"code": "fake-code", "state": seen_states[0]},
        headers={"host": "callback.example"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    location = resp.headers.get("location", "")
    assert location.startswith(
        "https://app.example/dashboard/channels/facebook/connect"
    )
    assert "meta_connected=facebook" in location


async def test_connect_ignores_off_site_next(client, engine, db, monkeypatch):
    """`next` must never become an open redirect.

    Only same-app absolute paths are stored; a scheme or host is dropped and
    the callback falls back to the channels page.
    """
    tenant = "test-user-0000-0000-0000-000000000001"
    seen_states: list[str] = []

    class _FakeAdapter:
        def build_auth_entry(self, state):
            seen_states.append(state)
            return {"auth_url": f"https://facebook.com/dialog?state={state}"}

        async def exchange_code(self, code, redirect_uri=None):
            return {"access_token": "fake-fb-token", "token_type": "bearer"}

        async def discover_assets(self, credentials):
            return []

    monkeypatch.setattr(_service, "get_adapter", lambda _p: _FakeAdapter())

    resp = client.post(
        "/api/v1/meta/facebook/connect",
        params={"next": "https://evil.example/steal"},
        headers={"host": "any.api.example", "origin": "https://app.example"},
    )
    assert resp.status_code == 200
    row = (await db.execute(
        select(MetaOAuthTransaction).where(
            MetaOAuthTransaction.tenant_id == tenant,
            MetaOAuthTransaction.provider == "facebook",
        )
    )).scalar_one()
    assert "next" not in (row.transaction_metadata or {})

    resp = client.get(
        "/api/v1/meta/facebook/callback",
        params={"code": "fake-code", "state": seen_states[0]},
        headers={"host": "callback.example"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307)
    location = resp.headers.get("location", "")
    assert location.startswith("https://app.example/dashboard/channels?")
    assert "evil.example" not in location


async def test_sdk_proxy_serves_and_caches(client, engine, monkeypatch):
    """GET /api/v1/meta/connect-sdk proxies the Meta SDK once, then serves cache."""
    from app.modules.channels.meta import router as _router

    calls = {"n": 0}

    class _FakeResp:
        status_code = 200
        text = "/* fake sdk */ window.FB={};"

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            calls["n"] += 1
            assert "connect.facebook.net" in url
            return _FakeResp()

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)
    _router._sdk_cache.update(body=None, at=0.0)

    try:
        r1 = client.get("/api/v1/meta/connect-sdk", headers={"host": "localhost"})
        r2 = client.get("/api/v1/meta/connect-sdk", headers={"host": "localhost"})
    finally:
        _router._sdk_cache.update(body=None, at=0.0)

    assert r1.status_code == 200
    assert "fake sdk" in r1.text
    assert "javascript" in r1.headers["content-type"]
    assert r2.status_code == 200
    assert calls["n"] == 1  # second hit served from memory cache


async def test_sdk_proxy_failure_returns_inert_stub(client, engine, monkeypatch):
    """Upstream failure must not leak errors — frontend falls into retry."""
    from app.modules.channels.meta import router as _router

    class _FailClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            raise ConnectionError("upstream down")

    monkeypatch.setattr("httpx.AsyncClient", _FailClient)
    _router._sdk_cache.update(body=None, at=0.0)

    try:
        resp = client.get("/api/v1/meta/connect-sdk", headers={"host": "localhost"})
    finally:
        _router._sdk_cache.update(body=None, at=0.0)

    assert resp.status_code == 200
    assert "window.FB" not in resp.text


async def test_sdk_proxy_rewrites_bundle_url_to_same_origin(client, engine, monkeypatch):
    """The bootstrap's hardcoded bundle URL must point at our proxy, not facebook.net."""
    from app.modules.channels.meta import router as _router

    class _FakeResp:
        status_code = 200
        text = (
            '/* fake sdk */ ("https:\\/\\/connect.facebook.net\\/en_US\\/'
            'bundle\\/sdk.js\\/", 123, "FB", [], false);'
        )

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            return _FakeResp()

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)
    _router._sdk_cache.update(body=None, at=0.0)

    try:
        resp = client.get(
            "/api/v1/meta/connect-sdk", headers={"host": "localhost:8000"}
        )
    finally:
        _router._sdk_cache.update(body=None, at=0.0)

    assert resp.status_code == 200
    assert (
        "http:\\/\\/localhost:8000\\/api\\/v1\\/meta\\/connect-sdk-bundle"
        in resp.text
    )
    assert "connect.facebook.net" not in resp.text


async def test_sdk_bundle_proxy_serves_and_caches(client, engine, monkeypatch):
    """GET /api/v1/meta/connect-sdk-bundle proxies the real SDK bundle."""
    from app.modules.channels.meta import router as _router

    calls = {"n": 0}

    class _FakeResp:
        status_code = 200
        text = "/* fake bundle */ window.FB_LOCAL_GLOBAL={};"

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            calls["n"] += 1
            assert "bundle/sdk.js" in url
            return _FakeResp()

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)
    _router._bundle_cache.update(body=None, at=0.0)

    try:
        r1 = client.get("/api/v1/meta/connect-sdk-bundle", headers={"host": "localhost"})
        r2 = client.get("/api/v1/meta/connect-sdk-bundle", headers={"host": "localhost"})
    finally:
        _router._bundle_cache.update(body=None, at=0.0)

    assert r1.status_code == 200
    assert "fake bundle" in r1.text
    assert "javascript" in r1.headers["content-type"]
    assert r2.status_code == 200
    assert calls["n"] == 1  # second hit served from memory cache


async def test_a_state_planted_in_another_browser_is_rejected(
    client, engine, db, monkeypatch
):
    """Consent phishing: the approve URL opened by a different browser."""
    seen_states: list[str] = []

    class _FakeAdapter:
        def build_auth_entry(self, state):
            seen_states.append(state)
            return {"auth_url": f"https://facebook.com/dialog?state={state}"}

        async def exchange_code(self, code, redirect_uri=None):
            raise AssertionError("a planted state must never reach the exchange")

    monkeypatch.setattr(_service, "get_adapter", lambda _p: _FakeAdapter())

    resp = client.post(
        "/api/v1/meta/facebook/connect", headers={"host": "localhost"}
    )
    assert resp.status_code == 200

    # Another browser: the nonce cookie does not match the stored hash.
    client.cookies.clear()
    client.cookies.set("oauth_bind_facebook", "someone-elses-browser")
    resp = client.get(
        "/api/v1/meta/facebook/callback",
        params={"code": "fake-code", "state": seen_states[0]},
        headers={"host": "localhost"},
        follow_redirects=False,
    )

    assert resp.status_code in (302, 307)
    assert "meta_error=invalid_state" in resp.headers.get("location", "")
