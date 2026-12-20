"""MCP plan access: included on every active plan, cut off when it lapses."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.asyncio


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


async def _plan(db, slug: str):
    from app.modules.billing.models import Plan

    row = (await db.execute(select(Plan).where(Plan.slug == slug))).scalar_one_or_none()
    if row is not None:
        return row
    row = Plan(
        id=f"plan-{slug}",
        slug=slug,
        name=slug.replace("-", " ").title(),
        price_cents=1000,
        included_credit_cents=1000,
        is_active=True,
        features={"ai_replies": True},
    )
    db.add(row)
    await db.commit()
    return row


async def _seed_tenant(
    db,
    user_id: str,
    *,
    plan_slug: str = "free-trial",
    status: str = "active",
    period_start: datetime | None = None,
    period_end: datetime | None = None,
    granted_until: datetime | None = None,
    with_subscription: bool = True,
):
    from app.modules.billing.models import TenantSubscription
    from app.modules.users.models import User

    if await db.get(User, user_id) is None:
        db.add(
            User(
                id=user_id,
                email=f"{user_id}@example.com",
                first_name="Plan",
                last_name="Owner",
                password_hash="x",
                onboarded=True,
            )
        )
    plan = await _plan(db, plan_slug)
    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one_or_none()
    if not with_subscription:
        if sub is not None:
            await db.delete(sub)
        await db.commit()
        return None
    if sub is None:
        sub = TenantSubscription(tenant_id=user_id, plan_id=plan.id)
        db.add(sub)
    sub.plan_id = plan.id
    sub.status = status
    sub.period_start = period_start
    sub.period_end = period_end
    sub.granted_until = granted_until
    await db.commit()
    return sub


async def _set_grace(db, days: int = 3) -> None:
    from app.modules.admin.models import PlatformConfig

    row = await db.get(PlatformConfig, "default")
    if row is None:
        row = PlatformConfig(id="default", subscription_grace_days=days)
        db.add(row)
    else:
        row.subscription_grace_days = days
    await db.commit()


async def test_plan_access_matrix_all_active_plans_and_lapsed_states(db, user_id):
    from app.modules.billing.entitlements import (
        get_effective_plan,
        get_entitlements,
        get_plan_access,
    )

    now = datetime.now(UTC)
    await _set_grace(db, 3)

    # Every active plan slug (including custom plans) gets MCP access.
    for slug in ("free-trial", "starter", "pro", "growth", "enterprise", "custom-agency"):
        await _seed_tenant(
            db,
            user_id,
            plan_slug=slug,
            status="active",
            period_start=now - timedelta(days=1),
            period_end=now + timedelta(days=30),
        )
        access = await get_plan_access(user_id, db)
        assert access.active is True, slug

    # Free trial ends hard at period_end with no paid grace.
    await _seed_tenant(
        db,
        user_id,
        plan_slug="free-trial",
        status="active",
        period_start=now - timedelta(days=14),
        period_end=now - timedelta(minutes=1),
    )
    access = await get_plan_access(user_id, db)
    assert access.active is False
    assert access.reason == "trial_ended"
    ent = await get_entitlements(user_id, db)
    assert ent.access_active is False
    assert ent.access_reason == "trial_ended"
    # Non-MCP fallback behaviour is preserved (still resolves free-trial plan).
    assert ent.plan_slug == "free-trial"

    # Paid term: active, grace, then lapsed; non-MCP still falls back to
    # free-trial after the grace window as before.
    await _seed_tenant(
        db,
        user_id,
        plan_slug="pro",
        status="active",
        period_start=now - timedelta(days=20),
        period_end=now + timedelta(days=10),
    )
    assert (await get_plan_access(user_id, db)).active is True

    sub = await _seed_tenant(
        db,
        user_id,
        plan_slug="pro",
        status="active",
        period_start=now - timedelta(days=31),
        period_end=now - timedelta(days=1),
    )
    grace = await get_plan_access(user_id, db)
    assert grace.active is True and grace.reason == "grace"

    sub.period_end = now - timedelta(days=10)
    await db.commit()
    lapsed = await get_plan_access(user_id, db)
    assert lapsed.active is False and lapsed.reason == "plan_expired"
    assert (await get_entitlements(user_id, db)).plan_slug == "free-trial"
    assert (await get_effective_plan(user_id, db))[0].slug == "free-trial"

    # Canceled runs to period_end, then stops.
    sub.status = "canceled"
    sub.period_end = now + timedelta(days=2)
    await db.commit()
    assert (await get_plan_access(user_id, db)).active is True
    sub.period_end = now - timedelta(minutes=1)
    await db.commit()
    canceled = await get_plan_access(user_id, db)
    assert canceled.active is False

    # Explicit admin "expired" cuts MCP immediately even if period_end is future.
    sub.status = "expired"
    sub.period_end = now + timedelta(days=5)
    await db.commit()
    assert (await get_plan_access(user_id, db)).active is False

    # Active promo grant keeps access even when the base term has lapsed.
    await _seed_tenant(
        db,
        user_id,
        plan_slug="pro",
        status="active",
        period_start=now - timedelta(days=40),
        period_end=now - timedelta(days=10),
        granted_until=now + timedelta(days=7),
    )
    promo = await get_plan_access(user_id, db)
    assert promo.active is True and promo.reason == "promo"

    # Legacy rows without period_end stay grandfathered.
    await _seed_tenant(
        db,
        user_id,
        plan_slug="pro",
        status="active",
        period_start=None,
        period_end=None,
    )
    legacy = await get_plan_access(user_id, db)
    assert legacy.active is True and legacy.reason == "legacy"

    # No subscription row (legacy/test tenant) keeps the existing fallback.
    await _seed_tenant(db, user_id, with_subscription=False)
    absent = await get_plan_access(user_id, db)
    assert absent.active is True and absent.reason == "legacy"


async def test_signup_trial_gets_explicit_14_day_period(db, user_id):
    from app.modules.billing import service as billing_service
    from app.modules.billing.entitlements import get_plan_access
    from app.modules.billing.models import TenantSubscription
    from app.modules.users.models import User

    user = User(
        id=user_id,
        email="trial-period@example.com",
        first_name="Trial",
        last_name="Owner",
        password_hash="x",
    )
    db.add(user)
    await db.commit()
    assert await billing_service.grant_trial_credit(user, db) is True
    await db.commit()
    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one()
    assert sub.status == "active"
    assert sub.period_start is not None and sub.period_end is not None
    start = sub.period_start
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    end = sub.period_end
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    assert timedelta(days=13, hours=23) <= (end - start) <= timedelta(days=14, minutes=1)
    active = await get_plan_access(user_id, db)
    assert active.active is True and active.reason == "trialing"

    sub.period_end = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    ended = await get_plan_access(user_id, db)
    assert ended.active is False and ended.reason == "trial_ended"


async def test_mcp_middleware_access_endpoint_and_token_creation_follow_plan(
    client, db, user_id, monkeypatch
):
    from app.modules.billing.models import TenantSubscription
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.models import McpToken

    _factory(db, monkeypatch)
    now = datetime.now(UTC)
    await _seed_tenant(
        db,
        user_id,
        plan_slug="free-trial",
        period_start=now - timedelta(days=1),
        period_end=now + timedelta(days=7),
    )

    created = client.post("/api/v1/mcp/tokens", json={"name": "Plan test"})
    assert created.status_code == 201, created.text
    raw = created.json()["token"]
    token_id = created.json()["id"]

    access = client.get("/api/v1/mcp/access")
    assert access.status_code == 200, access.text
    assert access.json()["active"] is True

    async def _run_middleware(token: str):
        seen = {"called": False, "tenant": None}
        messages = []

        async def inner(scope, receive, send):
            seen["called"] = True
            seen["tenant"] = auth.current_tenant()
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def send(message):
            messages.append(message)

        middleware = auth.McpAuthMiddleware(inner)
        await middleware(
            {
                "type": "http",
                "headers": [(b"authorization", f"Bearer {token}".encode())],
            },
            None,
            send,
        )
        return seen, messages

    seen, messages = await _run_middleware(raw)
    assert seen == {"called": True, "tenant": user_id}
    assert messages[0]["status"] == 204

    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one()
    sub.period_end = now - timedelta(seconds=1)
    await db.commit()

    access = client.get("/api/v1/mcp/access")
    assert access.status_code == 200
    assert access.json()["active"] is False
    assert access.json()["reason"] == "trial_ended"

    seen, messages = await _run_middleware(raw)
    assert seen["called"] is False
    assert messages[0]["status"] == 403
    headers = {k.lower(): v for k, v in messages[0]["headers"]}
    assert b"www-authenticate" not in headers
    assert headers[b"x-entitlement-denied"] == b"plan"
    denied = json.loads(messages[1]["body"])
    assert denied["error"] == "plan_inactive"
    assert denied["reason"] == "trial_ended"
    assert "free trial" in denied["message"].lower()

    # Creation is blocked, but the owner can still inspect and revoke.
    blocked = client.post("/api/v1/mcp/tokens", json={"name": "Blocked"})
    assert blocked.status_code == 403
    assert "plan_inactive" in blocked.json()["detail"]
    assert blocked.headers.get("x-entitlement-denied") == "plan"
    listed = client.get("/api/v1/mcp/tokens")
    assert listed.status_code == 200
    assert any(row["id"] == token_id for row in listed.json())
    assert client.delete(f"/api/v1/mcp/tokens/{token_id}").status_code == 204

    # Renewal restores access without minting a new credential: the stored
    # token was revoked above, so create a fresh one while active.
    sub.period_end = now + timedelta(days=7)
    await db.commit()
    assert client.get("/api/v1/mcp/access").json()["active"] is True
    recreated = client.post("/api/v1/mcp/tokens", json={"name": "Renewed"})
    assert recreated.status_code == 201, recreated.text
    seen, messages = await _run_middleware(recreated.json()["token"])
    assert seen["called"] is True
    assert messages[0]["status"] == 204
    assert (await db.get(McpToken, recreated.json()["id"])) is not None


async def test_oauth_consent_token_refresh_and_middleware_block_when_lapsed(
    client, db, user_id, monkeypatch
):
    from app.config import settings
    from app.modules.billing.models import TenantSubscription
    from app.modules.mcp_server import auth

    _factory(db, monkeypatch)
    now = datetime.now(UTC)
    await _seed_tenant(
        db,
        user_id,
        plan_slug="free-trial",
        period_start=now - timedelta(days=1),
        period_end=now + timedelta(days=5),
    )

    reg = client.post(
        "/api/v1/mcp/oauth/register",
        json={
            "client_name": "Plan OAuth Client",
            "redirect_uris": ["http://localhost:9999/callback"],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert reg.status_code == 201, reg.text
    client_id = reg.json()["client_id"]
    verifier = "p" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": "http://localhost:9999/callback",
        "state": "plan-state",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "sayvors:read",
        "resource": f"{settings.PUBLIC_API_URL.rstrip('/')}/api/v1/mcp",
    }
    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one()

    # Lapsed workspace: consent info and decision are denied before any code.
    sub.period_end = now - timedelta(seconds=1)
    await db.commit()
    info = client.get("/api/v1/mcp/oauth/authorize/info", params=params)
    assert info.status_code == 403, info.text
    assert "plan_inactive" in info.json()["detail"]
    decision = client.post(
        "/api/v1/mcp/oauth/authorize/decision",
        json={**params, "decision": "allow"},
    )
    assert decision.status_code == 403
    assert "plan_inactive" in decision.json()["detail"]

    # Renew and complete consent.
    sub.period_end = now + timedelta(days=5)
    await db.commit()
    info = client.get("/api/v1/mcp/oauth/authorize/info", params=params)
    assert info.status_code == 200, info.text
    decision = client.post(
        "/api/v1/mcp/oauth/authorize/decision",
        json={**params, "decision": "allow"},
    )
    assert decision.status_code == 200, decision.text
    code = parse_qs(urlsplit(decision.json()["redirect_to"]).query)["code"][0]
    token_form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": "http://localhost:9999/callback",
        "client_id": client_id,
        "code_verifier": verifier,
    }

    # Token exchange is refused while lapsed, and the code is not consumed so
    # it still works after renewal within its short TTL.
    sub.period_end = now - timedelta(seconds=1)
    await db.commit()
    refused = client.post("/api/v1/mcp/oauth/token", data=token_form)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"] == "access_denied"
    assert "plan_inactive" in refused.json()["error_description"]
    assert refused.headers.get("x-entitlement-denied") == "plan"

    sub.period_end = now + timedelta(days=5)
    await db.commit()
    exchange = client.post("/api/v1/mcp/oauth/token", data=token_form)
    assert exchange.status_code == 200, exchange.text
    tokens = exchange.json()
    access = tokens["access_token"]
    refresh = tokens["refresh_token"]

    # Refresh is refused while lapsed without rotating the refresh token.
    sub.period_end = now - timedelta(seconds=1)
    await db.commit()
    refresh_form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": client_id,
    }
    refused_refresh = client.post("/api/v1/mcp/oauth/token", data=refresh_form)
    assert refused_refresh.status_code == 403, refused_refresh.text
    assert refused_refresh.json()["error"] == "access_denied"

    # Existing access token is refused at the MCP transport.
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    messages = []

    async def send(message):
        messages.append(message)

    await auth.McpAuthMiddleware(inner)(
        {"type": "http", "headers": [(b"authorization", f"Bearer {access}".encode())]},
        None,
        send,
    )
    assert messages[0]["status"] == 403

    # Renewal restores both the existing access token and refresh rotation.
    sub.period_end = now + timedelta(days=5)
    await db.commit()
    messages.clear()
    await auth.McpAuthMiddleware(inner)(
        {"type": "http", "headers": [(b"authorization", f"Bearer {access}".encode())]},
        None,
        send,
    )
    assert messages[0]["status"] == 204
    refreshed = client.post("/api/v1/mcp/oauth/token", data=refresh_form)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["refresh_token"] != refresh


async def test_executor_refuses_approved_request_when_plan_lapsed(
    db, user_id, monkeypatch
):
    from app.modules.billing.models import TenantSubscription
    from app.modules.mcp_server import approvals, executor
    from app.modules.mcp_server.models import McpApprovalRequest

    now = datetime.now(UTC)
    await _seed_tenant(
        db,
        user_id,
        plan_slug="free-trial",
        period_start=now - timedelta(days=1),
        period_end=now + timedelta(days=5),
    )
    calls: list[str] = []

    async def fake_handler(db, *, row, target, payload, actor_user_id):
        calls.append(row.id)
        return {"summary": "ran"}

    monkeypatch.setitem(executor._HANDLERS, "report_generate", fake_handler)
    payload = approvals.encode_payload({"month": "2026-12"})

    def make_request(req_id: str) -> McpApprovalRequest:
        return McpApprovalRequest(
            id=req_id,
            tenant_id=user_id,
            kind="report_generate",
            target={"channel_id": "ch-plan"},
            payload_encrypted=payload,
            status="approved",
            scope_required="sayvors:publish",
            execution_kind="report_generate",
        )

    db.add(make_request("plan-req-expired"))
    await db.commit()
    sub = (
        await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == user_id)
        )
    ).scalar_one()
    sub.period_end = now - timedelta(seconds=1)
    await db.commit()

    failed = await executor.execute_approved_request(
        db, request_id="plan-req-expired", actor_user_id=user_id
    )
    assert failed.status == "failed"
    assert "free trial" in (failed.error or "").lower()
    assert calls == []

    # Renewed workspace executes normally afterwards.
    sub.period_end = now + timedelta(days=5)
    await db.commit()
    db.add(make_request("plan-req-active"))
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id="plan-req-active", actor_user_id=user_id
    )
    assert executed.status == "executed"
    assert calls == ["plan-req-active"]
