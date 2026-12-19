import app.modules.admin.models  # noqa: F401 (registers tables)
"""Platform admin auth: separate password, token gate (no network, no DB writes)."""
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.config import settings

# bcrypt(4 rounds) of "test-admin-pass" — fast for tests, never production.
TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"
_HOST = {"host": "localhost"}


@pytest.fixture(autouse=True)
def _clean_llm_overlay():
    """The provider overlay is process-global; isolate tests from each other."""
    from app.modules.llm.providers import registry

    registry.reset_provider_cache()
    yield
    registry.reset_provider_cache()


@pytest.fixture(autouse=True)
def _clean_llm_overlay():
    """The provider overlay is process-global; isolate tests from each other."""
    from app.modules.llm.providers import registry

    registry.reset_provider_cache()
    yield
    registry.reset_provider_cache()


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    """Admin login is rate-limited against real Redis in dev; isolate tests."""

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.auth.rate_limit.rate_limit", _allow)


@pytest.mark.asyncio
async def test_admin_disabled_without_hash(client, db, monkeypatch):
    from sqlalchemy import delete

    from app.modules.admin.models import PlatformOperator

    # Use the test session, never app.database.async_session: the latter points
    # at the dev Postgres database and would delete real operator accounts.
    await db.execute(delete(PlatformOperator))
    await db.commit()
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", "")
    r = client.post("/api/v1/admin/login", json={"username": "admin", "password": "x"}, headers=_HOST)
    assert r.status_code == 503


@pytest.mark.asyncio
async def test_admin_wrong_password(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    r = client.post("/api/v1/admin/login", json={"username": "admin", "password": "nope"}, headers=_HOST)
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_admin_login_and_me(client, monkeypatch):
    from app.security import decode_token

    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    r = client.post(
        "/api/v1/admin/login", json={"username": "admin", "password": "test-admin-pass"}, headers=_HOST
    )
    assert r.status_code == 200
    body = r.json()
    assert body["expires_in_minutes"] == settings.ADMIN_SESSION_MINUTES
    assert "access_token" not in body  # token never exposed to JS
    cookie = r.cookies.get(settings.ADMIN_COOKIE_NAME)
    assert cookie
    payload = decode_token(cookie)
    assert payload["type"] == "admin"
    assert payload["sub"]  # operator id (UUID) or "admin" for legacy

    # Cookie auth without the CSRF header is refused (admin paths are
    # exempt from the global CSRF middleware, so the header is the guard).
    me = client.get("/api/v1/admin/me", headers=_HOST)
    assert me.status_code == 403
    # With the header, the httpOnly-cookie session works.
    me = client.get(
        "/api/v1/admin/me",
        headers={**_HOST, "X-Requested-With": "XMLHttpRequest"},
    )
    assert me.status_code == 200
    assert me.json() == {"admin": True}


@pytest.mark.asyncio
async def test_admin_logout_revokes_and_clears(client, monkeypatch):
    """Logout blacklists the session token and clears the cookie (B1)."""
    from app.security import create_admin_token

    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    login = client.post(
        "/api/v1/admin/login", json={"username": "admin", "password": "test-admin-pass"}, headers=_HOST
    )
    assert login.status_code == 200
    csrf = {**_HOST, "X-Requested-With": "XMLHttpRequest"}
    assert client.get("/api/v1/admin/me", headers=csrf).status_code == 200

    out = client.post("/api/v1/admin/logout", headers=csrf)
    assert out.status_code == 200
    # Cookie cleared — same-jar request is now unauthenticated.
    assert client.get("/api/v1/admin/me", headers=csrf).status_code == 401

    # A stolen copy of the same token is blacklisted too, even via Bearer.
    stale = login.cookies.get(settings.ADMIN_COOKIE_NAME)
    r = client.get(
        "/api/v1/admin/me",
        headers={**_HOST, "Authorization": f"Bearer {stale}"},
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_admin_gate_rejects_user_token(client, user_id):
    from app.security import create_access_token

    user_token = create_access_token(user_id)
    r = client.get(
        "/api/v1/admin/me",
        headers={**_HOST, "Authorization": f"Bearer {user_token}"},
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_admin_gate_rejects_anonymous(client):
    r = client.get("/api/v1/admin/me", headers=_HOST)
    assert r.status_code in (401, 403)


def test_every_admin_route_is_gated_except_login():
    """Regression guard: no future admin endpoint ships without the gate."""
    from app.core.deps import require_admin, require_superadmin
    from app.modules.admin.router import router as admin_router

    # require_superadmin depends on require_admin and is strictly stronger,
    # so a route carrying it is gated too.
    gates = (require_admin, require_superadmin)

    assert admin_router.prefix == "/api/v1/admin"
    for route in admin_router.routes:
        # FastAPI 0.141 defers include_router: the child's routes are not
        # copied in, and the include-level dependencies live on the context.
        include_context = getattr(route, "include_context", None)
        if include_context is not None:
            # Include-level deps are fastapi.params.Depends (not Dependant),
            # so the callable lives on `.dependency`.
            calls = [
                getattr(d, "dependency", getattr(d, "call", None))
                for d in include_context.dependencies
            ]
            assert any(gate in calls for gate in gates), (
                f"included router {include_context.prefix} missing require_admin"
            )
            assert include_context.prefix == "/api/v1/admin"
            continue

        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if path == "/api/v1/admin/login" and methods == {"POST"}:
            continue
        if path == "/api/v1/admin/logout" and methods == {"POST"}:
            # Logout is intentionally ungated: it revokes whatever token is
            # presented and clears the cookie. No data is exposed.
            continue
        dependant = getattr(route, "dependant", None)
        calls = [getattr(d, "call", None) for d in (dependant.dependencies if dependant else [])]
        assert any(gate in calls for gate in gates), f"{path} missing require_admin"


def test_admin_prefix_belongs_only_to_admin_router():
    """No tenant router may mount under /api/v1/admin (either direction)."""
    import app.main as main_module

    routers = {
        name: obj
        for name, obj in vars(main_module).items()
        if name.endswith("_router") and hasattr(obj, "prefix")
    }
    assert routers, "expected mounted routers"
    # Both routers are admin-only surfaces: every route on each carries
    # Depends(require_admin), which test_every_admin_route_requires_admin
    # verifies route by route. The rule below is about tenant routers that
    # must never be mounted under the admin prefix.
    admin_routers = {"admin_router", "jobs_admin_router"}
    for name, router in routers.items():
        if name in admin_routers:
            assert router.prefix == "/api/v1/admin"
        else:
            assert not str(router.prefix).startswith("/api/v1/admin"), name


@pytest.mark.asyncio
async def test_user_token_rejected_on_all_admin_gets(client, user_id):
    from app.security import create_access_token

    headers = {**_HOST, "Authorization": f"Bearer {create_access_token(user_id)}"}
    for path in (
        "/api/v1/admin/me",
        "/api/v1/admin/overview",
        "/api/v1/admin/tenants",
        "/api/v1/admin/tenants/abc",
    ):
        r = client.get(path, headers=headers)
        assert r.status_code in (401, 403, 404), (path, r.status_code)


@pytest.mark.asyncio
async def test_admin_token_rejected_on_tenant_routes(client, monkeypatch):
    # NOTE: the client fixture overrides get_current_user with a fake user,
    # which would mask real token validation. Drop that override here so the
    # real dependency runs (DB override stays, so no live database needed).
    from app import main as main_module
    from app.core import deps as core_deps

    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    login = client.post(
        "/api/v1/admin/login", json={"username": "admin", "password": "test-admin-pass"}, headers=_HOST
    )
    assert login.status_code == 200
    from app.security import create_admin_token

    headers = {**_HOST, "Authorization": f"Bearer {create_admin_token()}"}

    key = core_deps.get_current_user
    saved = main_module.app.dependency_overrides.pop(key, None)
    try:
        for path in (
            "/api/v1/analytics/overview?days=30",
            "/api/v1/analytics/reviews/insights",
            "/api/v1/channels?limit=100",
        ):
            r = client.get(path, headers=headers)
            assert r.status_code == 401, (path, r.status_code, r.text[:120])
    finally:
        if saved is not None:
            main_module.app.dependency_overrides[key] = saved


@pytest.mark.asyncio
async def test_admin_overview_counts(db, user_id, channel_id):
    from datetime import datetime, timezone

    from app.modules.analytics.models import ReviewInsight
    from app.modules.admin import service as admin_service
    from app.modules.users.models import User

    db.add(User(
        id=user_id, email="test@sayvors.com", first_name="Test",
        last_name="User", password_hash="x", onboarded=True,
    ))
    db.add(ReviewInsight(
        id="ins-admin-1", user_id=user_id, channel_id=channel_id,
        review_id="r1", rating=5, review_text="Great!", reviewer_name="A",
        sentiment="positive", sentiment_score=0.9, topics=[], products=[],
        problems=[], enrichment_status="done", replied=False,
        review_updated_at=datetime.now(timezone.utc),
    ))
    await db.commit()

    ov = await admin_service.get_overview(db)
    assert ov["users_total"] >= 1
    assert ov["connections"] >= 1
    assert ov["reviews_total"] >= 1

    items, total = await admin_service.list_tenants(db, None, 50, 0)
    assert total >= 1
    mine = next(t for t in items if t["id"] == user_id)
    assert mine["has_connection"] is True
    assert mine["reviews"] >= 1

    detail = await admin_service.get_tenant(db, user_id)
    assert detail is not None
    assert detail["listing_name"] == "Test Burgers"
    assert len(detail["recent_reviews"]) >= 1

    assert await admin_service.get_tenant(db, "no-such-user") is None


@pytest.mark.asyncio
async def test_admin_overview_http(client, monkeypatch):
    headers = _admin_headers(client, monkeypatch)
    r = client.get("/api/v1/admin/overview", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert "users_total" in body
    assert "outbox_pending" in body


@pytest.mark.asyncio
async def test_admin_health_structure(db):
    from app.modules.admin import service as admin_service

    health = await admin_service.get_health(db, probe=False)
    assert health["status"] in ("ok", "degraded", "down")
    names = [s["name"] for s in health["services"]]
    assert "Database" in names
    assert "Redis" in names
    assert "Kafka" in names
    # AI services only appear when at least one LLM provider is configured in
    # the DB. The test DB has none, so skip the assertion when the list is empty.
    if any(isinstance(s, dict) and s.get("kind") == "llm" for s in health["services"]):
        assert any(n.startswith("AI:") for n in names)
    db_svc = next(s for s in health["services"] if s["name"] == "Database")
    assert db_svc["ok"] is True
    assert isinstance(health["recent_failures"], list)


@pytest.mark.asyncio
async def test_admin_health_ignores_superseded_ingest_jobs(db):
    """A reindex job superseded by a re-crawl must not appear as a failure."""
    from app.modules.admin import service as admin_service
    from app.modules.rag.models import Databank, IngestJob

    bank = Databank(id="bank-health", user_id="tenant-health", name="Health")
    db.add(bank)
    db.add_all([
        IngestJob(
            id="job-superseded", user_id="tenant-health", databank_id=bank.id,
            job_type="reindex", status="failed", error="superseded by re-crawl",
        ),
        IngestJob(
            id="job-real-fail", user_id="tenant-health", databank_id=bank.id,
            job_type="scrape", status="failed", error="HTTP 500",
        ),
    ])
    await db.commit()

    health = await admin_service.get_health(db, probe=False)
    failures = health["recent_failures"]
    ingest_failures = [f for f in failures if f["source"] == "ingest"]
    assert ingest_failures, "the real failure must still show"
    assert all("superseded" not in (f.get("message") or "") for f in ingest_failures)
    assert ingest_failures[0]["message"] == "HTTP 500"


@pytest.mark.asyncio
async def test_admin_health_http(client, monkeypatch):
    headers = _admin_headers(client, monkeypatch)
    for url in ("/api/v1/admin/health", "/api/v1/admin/health?probe=false"):
        r = client.get(url, headers=headers)
        assert r.status_code == 200, url
        body = r.json()
        assert body["probe"] is False
        assert any(s["name"] == "Database" and s["ok"] for s in body["services"])


def _admin_headers(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    login = client.post(
        "/api/v1/admin/login", json={"username": "admin", "password": "test-admin-pass"}, headers=_HOST
    )
    assert login.status_code == 200
    # Session is an httpOnly cookie; cookie-auth requests must carry the
    # CSRF header. The TestClient jar stores the cookie (path-scoped to
    # /api/v1/admin) and replays it automatically.
    return {**_HOST, "X-Requested-With": "XMLHttpRequest"}


@pytest.mark.asyncio
async def test_admin_llm_list_and_set_round_trip(client, monkeypatch):
    headers = _admin_headers(client, monkeypatch)

    r = client.get("/api/v1/admin/llm", headers=headers)
    assert r.status_code == 200
    providers = {p["provider"]: p for p in r.json()}
    assert "groq" in providers
    assert "gsk" not in r.text  # key material never leaks

    # Unknown provider rejected.
    r = client.put("/api/v1/admin/llm/nope", json={"enabled": True}, headers=headers)
    assert r.status_code == 404

    # Store a key -> source becomes database, still no leak.
    r = client.put(
        "/api/v1/admin/llm/groq", json={"api_key": "gsk_test_123"}, headers=headers
    )
    assert r.status_code == 200
    assert r.json()["key_source"] == "database"
    assert r.json()["enabled"] is True
    assert "gsk_test_123" not in r.text

    r = client.get("/api/v1/admin/llm", headers=headers)
    groq = next(p for p in r.json() if p["provider"] == "groq")
    assert groq["key_source"] == "database"
    assert groq["has_key"] is True

    # Kill-switch off -> disabled.
    r = client.put("/api/v1/admin/llm/groq", json={"enabled": False}, headers=headers)
    assert r.json()["key_source"] == "disabled"

    # Clear the key -> no key.
    r = client.put("/api/v1/admin/llm/groq", json={"api_key": "", "enabled": True}, headers=headers)
    assert r.json()["key_source"] in ("env", "none")


@pytest.mark.asyncio
async def test_admin_llm_test_endpoint(client, monkeypatch):
    import app.modules.admin.service as admin_service

    headers = _admin_headers(client, monkeypatch)
    # Store a key first (test endpoint needs one configured).
    put = client.put(
        "/api/v1/admin/llm/groq", json={"api_key": "gsk_test_123"}, headers=headers
    )
    assert put.status_code == 200

    async def _fake_probe(name, url, timeout=10):
        return "reachable (M models listed)"

    monkeypatch.setattr(admin_service, "_probe_ai_provider", _fake_probe)
    r = client.post("/api/v1/admin/llm/groq/test", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["provider"] == "groq"

    r = client.post("/api/v1/admin/llm/nope/test", headers=headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_admin_custom_model_crud(client, monkeypatch):
    headers = _admin_headers(client, monkeypatch)
    # Tenant calls need the provider keyed, otherwise nothing is visible.
    put = client.put(
        "/api/v1/admin/llm/groq", json={"api_key": "gsk_test_123"}, headers=headers
    )
    assert put.status_code == 200
    payload = {
        "id": "groq:test-custom-1", "name": "Test Custom",
        "provider": "groq", "api_model": "test-custom-1",
        "context_window": 8000, "max_output": 1000, "supports_stream": False,
    }
    # Unknown provider rejected.
    r = client.post("/api/v1/admin/llm/models", json={**payload, "provider": "nope"}, headers=headers)
    assert r.status_code == 404
    # Bad id shape rejected.
    r = client.post("/api/v1/admin/llm/models", json={**payload, "id": "nocolon"}, headers=headers)
    assert r.status_code == 422
    # A catalog id can be saved as an explicit override row.
    override = {**payload, "id": "groq:oss-120b", "name": "OSS 120B", "api_model": "oss-120b"}
    r = client.post("/api/v1/admin/llm/models", json=override, headers=headers)
    assert r.status_code == 201, r.text[:200]
    # Same id again -> duplicate row rejected.
    r = client.post("/api/v1/admin/llm/models", json=override, headers=headers)
    assert r.status_code == 409
    # Override row deletes cleanly (it is admin-saved).
    r = client.delete("/api/v1/admin/llm/groq/models/groq:oss-120b", headers=headers)
    assert r.status_code == 204
    # Create custom works.
    r = client.post("/api/v1/admin/llm/models", json=payload, headers=headers)
    assert r.status_code == 201, r.text[:200]
    body = r.json()
    assert body["custom"] is True
    assert body["name"] == "Test Custom"
    # Shows up flagged custom in the list.
    r = client.get("/api/v1/admin/llm", headers=headers)
    groq = next(p for p in r.json() if p["provider"] == "groq")
    custom = next(m for m in groq["models"] if m["id"] == "groq:test-custom-1")
    assert custom["custom"] is True
    # Duplicate create rejected.
    r = client.post("/api/v1/admin/llm/models", json=payload, headers=headers)
    assert r.status_code == 409
    # Tenant catalog sees it too � and nothing else unsaved.
    r = client.get("/api/v1/llm/models", headers=_user_headers(client))
    ids = [m["id"] for m in r.json()["models"]]
    assert "groq:test-custom-1" in ids
    assert "groq:oss-120b" not in ids  # override deleted; catalog stays hidden
    # Catalog models can't be deleted (no row left).
    r = client.delete("/api/v1/admin/llm/groq/models/groq:oss-120b", headers=headers)
    assert r.status_code == 400
    # Custom one deletes cleanly.
    r = client.delete("/api/v1/admin/llm/groq/models/groq:test-custom-1", headers=headers)
    assert r.status_code == 204
    r = client.get("/api/v1/llm/models", headers=_user_headers(client))
    assert "groq:test-custom-1" not in [m["id"] for m in r.json()["models"]]


def _user_headers(client):
    # Any authenticated tenant token works for the catalog endpoint; reuse
    # the client fixture's fake user via a scratch login is overkill, so use
    # the dependency override path the fixture already installed: hit the
    # endpoint with a dummy bearer (override ignores it).
    return {**_HOST, "Authorization": "Bearer test-fake-token"}


@pytest.mark.asyncio
async def test_tenant_models_mirror_admin_saved_rows(client, monkeypatch):
    """Tenants see exactly the admin's saved+enabled rows — never the catalog."""
    headers = _admin_headers(client, monkeypatch)
    tenant = _user_headers(client)

    # Fresh database: nothing saved -> tenants see nothing.
    r = client.get("/api/v1/llm/models", headers=tenant)
    assert r.status_code == 200
    assert r.json()["models"] == []

    # A provider key alone changes nothing — models need explicit rows.
    put = client.put(
        "/api/v1/admin/llm/groq", json={"api_key": "gsk_test_123"}, headers=headers
    )
    assert put.status_code == 200
    r = client.get("/api/v1/llm/models", headers=tenant)
    assert r.json()["models"] == []

    # Admin opts a catalog model in -> tenant sees exactly that one, usable.
    t = client.put(
        "/api/v1/admin/llm/groq/models/groq:oss-120b",
        json={"enabled": True},
        headers=headers,
    )
    assert t.status_code == 200
    r = client.get("/api/v1/llm/models", headers=tenant)
    models = r.json()["models"]
    assert [m["id"] for m in models] == ["groq:oss-120b"]
    assert models[0]["available"] is True

    # Admin switches it off -> gone again.
    t = client.put(
        "/api/v1/admin/llm/groq/models/groq:oss-120b",
        json={"enabled": False},
        headers=headers,
    )
    assert t.status_code == 200
    r = client.get("/api/v1/llm/models", headers=tenant)
    assert r.json()["models"] == []


@pytest.mark.asyncio
async def test_admin_models_list(client, monkeypatch):
    headers = _admin_headers(client, monkeypatch)
    r = client.get("/api/v1/admin/models", headers=headers)
    assert r.status_code == 200
    assert isinstance(r.json(), list)


@pytest.mark.asyncio
async def test_admin_models_list_reports_supports_vision(client, monkeypatch):
    """The saved-model list carries the vision flag the admin UI binds to."""
    headers = _admin_headers(client, monkeypatch)
    payload = {
        "id": "groq:vision-custom-1", "name": "Vision Custom",
        "provider": "groq", "api_model": "vision-custom-1",
        "context_window": 8000, "max_output": 1000,
        "supports_stream": False, "supports_vision": True,
    }
    r = client.post("/api/v1/admin/llm/models", json=payload, headers=headers)
    assert r.status_code == 201, r.text[:300]

    r = client.get("/api/v1/admin/models", headers=headers)
    assert r.status_code == 200
    row = next(m for m in r.json() if m["id"] == payload["id"])
    assert row["supports_vision"] is True

    # A catalog model defaults to no vision; an explicit admin override wins
    # in both directions (checking and unchecking the box).
    for value in (True, False):
        put = client.put(
            "/api/v1/admin/llm/groq/models/groq:oss-120b",
            json={"enabled": True, "supports_vision": value},
            headers=headers,
        )
        assert put.status_code == 200, put.text[:300]
        r = client.get("/api/v1/admin/models", headers=headers)
        row = next(m for m in r.json() if m["id"] == "groq:oss-120b")
        assert row["supports_vision"] is value


@pytest.mark.asyncio
async def test_admin_remote_models_unknown_provider(client, monkeypatch):
    headers = _admin_headers(client, monkeypatch)
    r = client.get("/api/v1/admin/llm/nope/remote-models", headers=headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_admin_remote_models_needs_key(client, monkeypatch):
    from app.modules.llm.providers import registry

    headers = _admin_headers(client, monkeypatch)
    monkeypatch.setattr(registry, "_db_overlay", {})
    r = client.get("/api/v1/admin/llm/openai/remote-models", headers=headers)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_admin_remote_models_parses_shapes(client, monkeypatch):
    import httpx
    from app.modules.llm.providers import registry

    headers = _admin_headers(client, monkeypatch)
    monkeypatch.setattr(
        registry, "_db_overlay",
        {"groq": {"key_encrypted": None, "enabled": True}},
        raising=False,
    )
    # Give groq a fake key through the overlay is impossible without encrypt;
    # instead patch resolve to hand back a dummy key.
    monkeypatch.setattr(
        registry, "resolve_provider_key", lambda p: ("dummy", "database")
    )

    class _FakeResp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "model-a"}, {"id": "model-b"}]}

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResp())
    r = client.get("/api/v1/admin/llm/groq/remote-models", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body == [
        # `expiration_date` is part of the RemoteModel contract; it is only
        # known for OpenRouter, so other providers report None.
        {"id": "groq:model-a", "name": "model-a", "expiration_date": None},
        {"id": "groq:model-b", "name": "model-b", "expiration_date": None},
    ]


# ── G1 access-token revocation ─────────────────────────────

def _real_auth_client(client):
    """Drop the fake-user override so the real get_current_user runs."""
    from app import main as main_module
    from app.core import deps as core_deps

    key = core_deps.get_current_user
    saved = main_module.app.dependency_overrides.pop(key, None)
    return key, saved


@pytest.mark.asyncio
async def test_access_token_blacklist_rejected(client, db, user_id):
    """A blacklisted access jti must 401 even before expiry (G1)."""
    from app import main as main_module
    from app.modules.auth.rate_limit import blacklist_token
    from app.modules.users.models import User
    from app.security import create_access_token, decode_token

    db.add(User(id=user_id, email="g1@sayvors.com", first_name="G",
                last_name="One", password_hash="x", onboarded=True))
    await db.commit()

    key, saved = _real_auth_client(client)
    try:
        token = create_access_token(user_id, 0)
        headers = {**_HOST, "Authorization": f"Bearer {token}"}
        assert client.get("/api/v1/review-engine/strategies", headers=headers).status_code == 200

        jti = decode_token(token)["jti"]
        # Run on the TestClient portal loop so the blacklist write uses the
        # same loop-bound Redis client the app reads from. Awaiting it on the
        # pytest loop can cross-loop corrupt the client on CI and surface as a
        # 500 or "This portal is not running".
        client.portal.call(blacklist_token, jti, 60)
        r = client.get("/api/v1/review-engine/strategies", headers=headers)
        assert r.status_code == 401
    finally:
        if saved is not None:
            main_module.app.dependency_overrides[key] = saved


@pytest.mark.asyncio
async def test_access_token_stale_version_rejected(client, db, user_id):
    """Bumping token_version (password change / logout-all) kills old tokens (G1)."""
    from app import main as main_module
    from app.modules.users.models import User
    from app.security import create_access_token

    db.add(User(id=user_id, email="g1v@sayvors.com", first_name="G",
                last_name="One", password_hash="x", onboarded=True))
    await db.commit()

    key, saved = _real_auth_client(client)
    try:
        old = create_access_token(user_id, 0)
        headers = {**_HOST, "Authorization": f"Bearer {old}"}
        assert client.get("/api/v1/review-engine/strategies", headers=headers).status_code == 200

        from sqlalchemy import update
        await db.execute(update(User).where(User.id == user_id).values(token_version=1))
        await db.commit()

        assert client.get("/api/v1/review-engine/strategies", headers=headers).status_code == 401
        fresh = create_access_token(user_id, 1)
        fresh_headers = {**_HOST, "Authorization": f"Bearer {fresh}"}
        assert client.get("/api/v1/review-engine/strategies", headers=fresh_headers).status_code == 200
    finally:
        if saved is not None:
            main_module.app.dependency_overrides[key] = saved


@pytest.mark.asyncio
async def test_logout_kills_presented_access_token(client, db, user_id):
    """Logout blacklists the presented access token; logout-all bumps version (G1)."""
    from app import main as main_module
    from app.modules.users.models import User
    from app.security import create_access_token

    db.add(User(id=user_id, email="g1l@sayvors.com", first_name="G",
                last_name="One", password_hash="x", onboarded=True))
    await db.commit()

    key, saved = _real_auth_client(client)
    try:
        token = create_access_token(user_id, 0)
        headers = {**_HOST, "Authorization": f"Bearer {token}"}
        r = client.post("/api/v1/auth/logout", json={}, headers=headers)
        assert r.status_code == 200
        # Same access token is now dead.
        assert client.get("/api/v1/review-engine/strategies", headers=headers).status_code == 401

        token2 = create_access_token(user_id, 0)
        headers2 = {**_HOST, "Authorization": f"Bearer {token2}"}
        r2 = client.post("/api/v1/auth/logout", json={"all_devices": True}, headers=headers2)
        assert r2.status_code == 200
        # Version bumped → even a freshly minted ver-0 token is rejected.
        assert client.get("/api/v1/review-engine/strategies", headers=headers2).status_code == 401
    finally:
        if saved is not None:
            main_module.app.dependency_overrides[key] = saved


@pytest.mark.asyncio
async def test_logout_revokes_the_cookie_session(client, db, user_id, monkeypatch):
    """H-5: the SPA sends no body token; the httpOnly cookies must be revoked.

    Before the fix, logout with no Authorization header and no body refresh
    token blacklisted nothing and deleted nothing, so the refresh cookie kept
    rotating and the access token stayed valid.
    """
    from datetime import datetime, timedelta, timezone

    from app.config import settings as cfg
    from app.modules.auth import service as auth_service
    from app.modules.auth.models import RefreshToken
    from app.modules.users.models import User
    from app.security import (
        create_access_token,
        create_refresh_token,
        decode_token,
        hash_token,
    )
    from sqlalchemy import select

    db.add(User(id=user_id, email="cookie-logout@sayvors.com", first_name="C",
                last_name="L", password_hash="x", onboarded=True))
    raw_refresh = create_refresh_token(user_id)
    db.add(RefreshToken(
        user_id=user_id,
        token_hash=hash_token(raw_refresh),
        fingerprint="test-fingerprint",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    ))
    await db.commit()

    blacklisted: list[tuple] = []

    async def _record(jti, ttl):
        blacklisted.append((jti, ttl))

    monkeypatch.setattr(auth_service, "blacklist_token", _record)

    access = create_access_token(user_id, 0)
    client.cookies.set(cfg.ACCESS_COOKIE_NAME, access)
    client.cookies.set(cfg.REFRESH_COOKIE_NAME, raw_refresh)

    r = client.post("/api/v1/auth/logout", json={})

    assert r.status_code == 200
    assert blacklisted and blacklisted[0][0] == decode_token(access)["jti"]
    remaining = (
        await db.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_refresh))
        )
    ).scalar_one_or_none()
    assert remaining is None  # the session cannot be refreshed again
