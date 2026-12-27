"""Core / Growth / Enterprise plan-alignment gates and catalog checks."""
from __future__ import annotations

import importlib.util
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.modules.audit.models import AuditRequest  # noqa: F401 - keep app import graph warm
from app.modules.billing.features import FEATURE_KEYS
from app.modules.billing.models import Plan
from app.modules.channels.models import Channel
from app.modules.guard import brand_protection as bp
from app.modules.guard import brand_worker, media_protection
from app.modules.guard import worker as guard_worker
from app.modules.guard.models import GuardAlert, GuardBrand
from app.modules.reports import worker as reports_worker
from app.modules.reports.models import LocationReport
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio
NOW = datetime.now(timezone.utc)


async def _set_feature(db, key: str, value: bool) -> None:
    plan = (await db.execute(select(Plan).where(Plan.slug == "free-trial"))).scalar_one()
    features = dict(plan.features or {})
    features[key] = value
    plan.features = features
    await db.commit()


def _migration_module():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "20261231390000_plan_alignment.py"
    )
    spec = importlib.util.spec_from_file_location("plan_alignment_migration", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


async def test_migration_feature_maps_match_catalog_and_tier_boundaries():
    mod = _migration_module()
    assert set(mod._CORE) == FEATURE_KEYS
    assert set(mod._GROWTH) == FEATURE_KEYS
    assert set(mod._ENTERPRISE) == FEATURE_KEYS

    # Core has branch operations + reports/mentions/benchmarking, no Growth /
    # Enterprise-only surfaces.
    for key in ("social_inbox", "leads", "review_requests", "guard", "brand_protection", "integrations_api"):
        assert mod._CORE[key] is False
    assert mod._CORE["reports"] is True
    assert mod._CORE["employee_mentions"] is True
    assert mod._CORE["benchmarking"] is True

    # Growth adds WhatsApp/social/leads/handoff, review requests and Guard,
    # but not Brand Protection, crawler or integrations/API.
    for key in ("social_inbox", "leads", "review_requests", "guard", "messaging"):
        assert mod._GROWTH[key] is True
    for key in ("brand_protection", "crawler", "integrations_api"):
        assert mod._GROWTH[key] is False

    # Enterprise includes every catalog feature.
    assert all(mod._ENTERPRISE.values())


async def test_public_plans_endpoint_only_returns_public_catalog(client, db):
    db.add_all([
        Plan(
            id="plan-core",
            slug="core",
            name="Core",
            description="From 3 branches",
            price_cents=10000,
            included_credit_cents=10000,
            max_channels=5,
            max_messages_per_month=25000,
            max_locations=3,
            max_team_members=10,
            max_regenerations_day=100,
            features={"reports": True, "social_inbox": False},
            is_active=True,
            is_public=True,
            sort_order=1,
        ),
        Plan(
            id="plan-growth",
            slug="growth",
            name="Growth",
            description="From 5 branches",
            price_cents=50000,
            included_credit_cents=50000,
            max_channels=25,
            max_messages_per_month=100000,
            max_locations=5,
            max_team_members=50,
            max_regenerations_day=500,
            features={"reports": True, "social_inbox": True, "guard": True},
            is_active=True,
            is_public=True,
            sort_order=2,
        ),
        Plan(
            id="plan-enterprise",
            slug="enterprise",
            name="Enterprise",
            description="From 20 branches",
            price_cents=100000,
            included_credit_cents=100000,
            max_locations=None,
            features={"reports": True, "social_inbox": True, "brand_protection": True},
            is_active=True,
            is_public=True,
            sort_order=3,
        ),
    ])
    await db.commit()

    response = client.get("/api/v1/billing/plans")
    assert response.status_code == 200, response.text
    plans = response.json()
    assert [p["slug"] for p in plans] == ["core", "growth", "enterprise"]
    by_slug = {p["slug"]: p for p in plans}
    assert by_slug["core"]["max_locations"] == 3
    assert by_slug["growth"]["max_locations"] == 5
    assert by_slug["enterprise"]["max_locations"] is None
    assert all(p["is_public"] is True for p in plans)


async def test_employee_mentions_gate_on_staff_api(client, db):
    await _set_feature(db, "employee_mentions", False)
    denied = client.get("/api/v1/staff")
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "employee_mentions"

    await _set_feature(db, "employee_mentions", True)
    allowed = client.get("/api/v1/staff")
    assert allowed.status_code == 200, allowed.text


async def test_reports_gate_on_api_and_worker(client, db, channel_id, user_id, monkeypatch):
    from conftest import TEST_SESSION

    await _set_feature(db, "reports", False)
    denied = client.get("/api/v1/reports")
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "reports"

    # Worker skips tenants without the plan feature (no report or email).
    monkeypatch.setattr(reports_worker, "async_session", TEST_SESSION)
    totals = await reports_worker.monthly_reports_once(
        session_factory=TEST_SESSION,
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert totals["generated"] == 0
    assert totals.get("skipped_plan", 0) == 1
    assert (
        await db.execute(select(LocationReport).where(LocationReport.channel_id == channel_id))
    ).scalars().first() is None

    await _set_feature(db, "reports", True)
    allowed = client.get("/api/v1/reports")
    assert allowed.status_code == 200, allowed.text


async def test_leads_gate_on_api(client, db):
    await _set_feature(db, "leads", False)
    denied = client.get("/api/v1/leads")
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "leads"

    await _set_feature(db, "leads", True)
    allowed = client.get("/api/v1/leads")
    assert allowed.status_code == 200, allowed.text


async def _seed_brand_and_alerts(db, user_id: str):
    brand = (
        await db.execute(select(GuardBrand).where(GuardBrand.tenant_id == user_id))
    ).scalar_one_or_none()
    if brand is None:
        brand = GuardBrand(
            id="align-brand",
            tenant_id=user_id,
            name="Tamkeen HR",
            normalized_name="tamkeen hr",
        )
        db.add(brand)
    brand.scan_enabled = True
    brand.next_scan_at = None
    db.add(brand)
    db.add_all([
        GuardAlert(
            id="align-media-alert",
            tenant_id=user_id,
            brand_id=brand.id,
            alert_type=bp.ALERT_TYPE_MEDIA,
            status=bp.STATUS_OPEN,
            place_id="ChIJ-media",
            listing_name="Tamkeen HR",
            severity="high",
            source="scheduled",
            first_seen_at=NOW,
            last_seen_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        ),
        GuardAlert(
            id="align-fake-alert",
            tenant_id=user_id,
            brand_id=brand.id,
            alert_type=bp.ALERT_TYPE_FAKE,
            status=bp.STATUS_OPEN,
            place_id="ChIJ-fake",
            listing_name="Tamkeen Fake",
            severity="high",
            source="scheduled",
            first_seen_at=NOW,
            last_seen_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        ),
    ])
    await db.commit()
    return brand


async def test_guard_and_brand_protection_gating_on_routes(client, db, user_id):
    await _seed_brand_and_alerts(db, user_id)

    await _set_feature(db, "guard", False)
    denied = client.get("/api/v1/guard/locations")
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "guard"

    # Growth: Guard is on, Brand Protection is off.
    await _set_feature(db, "guard", True)
    await _set_feature(db, "brand_protection", False)
    ok = client.get("/api/v1/guard/locations")
    assert ok.status_code == 200, ok.text

    brand = client.get("/api/v1/guard/brand")
    assert brand.status_code == 403, brand.text
    assert brand.headers.get("X-Entitlement-Denied") == "brand_protection"

    alerts = client.get("/api/v1/guard/alerts")
    assert alerts.status_code == 200, alerts.text
    body = alerts.json()
    assert [item["alert_type"] for item in body["items"]] == [bp.ALERT_TYPE_MEDIA]
    assert body["total"] == 1

    explicit = client.get("/api/v1/guard/alerts", params={"alert_type": bp.ALERT_TYPE_FAKE})
    assert explicit.status_code == 403
    assert explicit.headers.get("X-Entitlement-Denied") == "brand_protection"

    media_guide = client.get("/api/v1/guard/alerts/align-media-alert/report-guide")
    assert media_guide.status_code == 200, media_guide.text
    media_packet = client.get("/api/v1/guard/alerts/align-media-alert/evidence-packet")
    assert media_packet.status_code == 403
    assert media_packet.headers.get("X-Entitlement-Denied") == "brand_protection"

    # Enterprise: Brand Protection unlocks the full brand surface.
    await _set_feature(db, "brand_protection", True)
    assert client.get("/api/v1/guard/brand").status_code == 200
    all_alerts = client.get("/api/v1/guard/alerts")
    assert all_alerts.status_code == 200
    assert all_alerts.json()["total"] == 2


async def test_guard_worker_and_brand_worker_skip_ungated_plans(
    db, channel_id, user_id, monkeypatch
):
    from conftest import TEST_SESSION

    monkeypatch.setattr(guard_worker, "async_session", TEST_SESSION)
    called: list[str] = []

    async def fake_capture(db, channel, **kwargs):
        called.append(channel.id)
        return {"changed": 0}

    monkeypatch.setattr(guard_worker, "capture_channel", fake_capture)

    await _set_feature(db, "guard", False)
    skipped = await guard_worker._capture_channel(channel_id)
    assert skipped["skipped"] is True and skipped.get("reason") == "plan"
    assert called == []

    await _set_feature(db, "guard", True)
    captured = await guard_worker._capture_channel(channel_id)
    assert captured == {"changed": 0}
    assert called == [channel_id]

    brand = await _seed_brand_and_alerts(db, user_id)
    called_brand: list[str] = []
    called_media: list[str] = []

    async def fake_sync(*args, **kwargs):
        return None

    async def fake_scan(db, b, **kwargs):
        called_brand.append(b.id)
        return {"configured": True}

    async def fake_media(db, b, **kwargs):
        called_media.append(b.id)
        return {"configured": True}

    monkeypatch.setattr(bp, "sync_whitelist_from_channels", fake_sync)
    monkeypatch.setattr(bp, "scan_brand", fake_scan)
    monkeypatch.setattr(bp, "scan_guard_media_only", fake_media)
    monkeypatch.setattr(media_protection, "media_scan_enabled", lambda: True)

    # Growth: guard on, brand_protection off -> media-only scan.
    await _set_feature(db, "guard", True)
    await _set_feature(db, "brand_protection", False)
    result = await brand_worker._scan_one(TEST_SESSION, brand.id, NOW)
    assert result == {"configured": True}
    assert called_media == [brand.id] and called_brand == []

    # Enterprise: brand_protection on -> full brand scan.
    await _set_feature(db, "brand_protection", True)
    result = await brand_worker._scan_one(TEST_SESSION, brand.id, NOW)
    assert result == {"configured": True}
    assert called_brand == [brand.id]


async def test_social_inbox_gate_on_channel_connect(client, db, monkeypatch):
    async def should_not_create(*args, **kwargs):
        raise AssertionError("create_channel must not run without social_inbox")

    monkeypatch.setattr("app.modules.channels.router.create_channel", should_not_create)
    await _set_feature(db, "social_inbox", False)

    denied = client.post("/api/v1/channels/", json={"platform": "whatsapp"})
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "social_inbox"

    # Google location connect stays allowed on Core (social_inbox=false).
    async def gate_passed(*args, **kwargs):
        raise ValueError("gate-passed")

    monkeypatch.setattr("app.modules.channels.router.create_channel", gate_passed)
    google = client.post("/api/v1/channels/", json={"platform": "google_reviews"})
    assert google.status_code == 409, google.text
    assert google.json()["detail"] == "gate-passed"

    await _set_feature(db, "social_inbox", True)
    allowed = client.post("/api/v1/channels/", json={"platform": "whatsapp"})
    assert allowed.status_code == 409, allowed.text


async def test_review_requests_gate_on_analytics_routes(client, db):
    await _set_feature(db, "review_requests", False)
    denied = client.post("/api/v1/analytics/campaigns/missing/cancel")
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "review_requests"

    await _set_feature(db, "review_requests", True)
    missing = client.post("/api/v1/analytics/campaigns/missing/cancel")
    assert missing.status_code == 404, missing.text


async def test_integrations_api_gate_on_foodics(client, db):
    await _set_feature(db, "integrations_api", False)
    denied = client.get("/api/v1/integrations/foodics")
    assert denied.status_code == 403, denied.text
    assert denied.headers.get("X-Entitlement-Denied") == "integrations_api"

    await _set_feature(db, "integrations_api", True)
    allowed = client.get("/api/v1/integrations/foodics")
    assert allowed.status_code == 200, allowed.text
    assert allowed.json() == []


@contextmanager
def _mcp_context(tenant: str, scopes=None):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    scopes_token = auth._current_scopes.set(
        frozenset(scopes) if scopes is not None else None
    )
    credential_token = auth._current_credential.set(None)
    try:
        yield
    finally:
        auth._current_credential.reset(credential_token)
        auth._current_scopes.reset(scopes_token)
        auth._current_tenant.reset(tenant_token)


async def test_mcp_tool_gate_enforces_plan_feature(db, user_id, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.mcp_server.tooling import guarded

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)

    async def fake_tool() -> str:
        return "ok"

    fake_tool.__name__ = "sayvors_guard_status"
    wrapped = guarded(fake_tool, required_scope="sayvors:read", read_only=True)

    await _set_feature(db, "guard", False)
    with _mcp_context(user_id, scopes={"sayvors:read"}):
        with pytest.raises(ToolError) as excinfo:
            await wrapped()
    assert "Plan access denied" in str(excinfo.value)
    assert "guard" in str(excinfo.value)

    await _set_feature(db, "guard", True)
    with _mcp_context(user_id, scopes={"sayvors:read"}):
        assert await wrapped() == "ok"
