"""Competitor monitoring MCP read + approval-gated refresh request."""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token
from app.modules.mcp_server.models import McpApprovalRequest

pytestmark = pytest.mark.asyncio


def _channel(user_id: str) -> Channel:
    return Channel(
        id="comp-ch",
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="account-1",
        listing_key="loc-comp",
        display_name="Sayvors Riyadh",
        status="active",
        access_token=encrypt_token("access-token"),
        refresh_token=encrypt_token("refresh-token"),
        metadata_json=json.dumps(
            {
                "location_id": "loc-comp",
                "address": "King Fahd Rd, Riyadh",
                "category": "Cafe",
            }
        ),
    )


@contextmanager
def _mcp_context(tenant: str):
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.constants import SUPPORTED_SCOPES

    tenant_token = auth._current_tenant.set(tenant)
    scope_token = auth._current_scopes.set(frozenset(SUPPORTED_SCOPES))
    try:
        yield
    finally:
        auth._current_scopes.reset(scope_token)
        auth._current_tenant.reset(tenant_token)


def _wire(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)
    return factory


async def test_competitor_report_reads_saved_peers_with_provenance(
    db, user_id, monkeypatch
):
    _wire(db, monkeypatch)
    from app.modules.analytics import competitors
    from app.modules.mcp_server.tools.competitors import sayvors_competitor_report

    monkeypatch.setattr(competitors, "places_configured", lambda: True)

    async def _peer_set(db_, tenant):
        return {
            "configured": True,
            "available": True,
            "count": 4,
            "source": "google_places",
            "radius_m": 5000,
            "category": "Cafe",
            "fetched_at": "2026-12-19T10:00:00Z",
            "stale": False,
            "median_rating": 4.35,
            "median_reviews": 120,
            "delta_window_days": 30,
            "median_rating_delta": 0.1,
            "median_reviews_delta": 12,
            "median_velocity_per_month": 12.0,
            "peers": [
                {
                    "place_id": "place-1",
                    "name": "Rival Coffee",
                    "category": "Cafe",
                    "rating": 4.6,
                    "review_count": 240,
                    "rating_delta": 0.2,
                    "reviews_delta": 25,
                    "velocity_per_month": 25.0,
                    "baseline_days": 30,
                },
                {
                    "place_id": "place-2",
                    "name": "Corner Roasters",
                    "category": "Cafe",
                    "rating": 4.2,
                    "review_count": 90,
                    "rating_delta": None,
                    "reviews_delta": None,
                    "velocity_per_month": None,
                    "baseline_days": None,
                },
            ],
        }

    monkeypatch.setattr(competitors, "get_external_peer_set", _peer_set)
    with _mcp_context(user_id):
        out = await sayvors_competitor_report(limit=1)
    assert "Competitor report" in out
    assert "Source: google_places" in out
    assert "Radius: 5000 m" in out
    assert "Cohort: 4 peer(s)" in out
    assert "Medians trusted: yes" in out
    assert "Median rating: 4.35" in out
    assert "Rival Coffee" in out
    assert "Corner Roasters" not in out
    assert "1 more peer(s) not shown" in out
    assert "stored Google Places snapshots" in out


async def test_competitor_report_is_pro_gated_and_handles_missing_key(
    db, user_id, monkeypatch
):
    _wire(db, monkeypatch)
    from app.modules.billing import entitlements
    from app.modules.mcp_server.tools.competitors import sayvors_competitor_report

    class _NoEnt:
        def has_feature(self, feature):
            return False

    async def _denied(tenant, db_):
        return _NoEnt()

    monkeypatch.setattr(entitlements, "get_entitlements", _denied)
    with _mcp_context(user_id):
        denied = await sayvors_competitor_report()
    assert "Pro feature" in denied

    class _YesEnt:
        def has_feature(self, feature):
            return True

    async def _allowed(tenant, db_):
        return _YesEnt()

    monkeypatch.setattr(entitlements, "get_entitlements", _allowed)
    from app.modules.analytics import competitors

    monkeypatch.setattr(competitors, "places_configured", lambda: False)
    with _mcp_context(user_id):
        missing = await sayvors_competitor_report()
    assert "GOOGLE_PLACES_API_KEY is not configured" in missing


async def test_competitor_refresh_request_and_execution(db, user_id, monkeypatch):
    db.add(_channel(user_id))
    await db.commit()
    _wire(db, monkeypatch)
    from app.modules.analytics import competitors
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.competitors import (
        sayvors_request_competitor_refresh,
    )

    monkeypatch.setattr(competitors, "places_configured", lambda: True)
    with _mcp_context(user_id):
        out = await sayvors_request_competitor_refresh(
            "comp-ch", idempotency_key="comp-refresh-1"
        )
        assert "Action request — Refresh competitor peers" in out
        assert "paid Google Places API lookup" in out
        replay = await sayvors_request_competitor_refresh(
            "comp-ch", idempotency_key="comp-refresh-1"
        )
        assert "Existing request returned" in replay
        missing = await sayvors_request_competitor_refresh("loc-nope")
        assert "No location 'loc-nope' in this workspace" in missing

    monkeypatch.setattr(competitors, "places_configured", lambda: False)
    with _mcp_context(user_id):
        no_key = await sayvors_request_competitor_refresh("comp-ch")
    assert "GOOGLE_PLACES_API_KEY is not configured" in no_key

    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "competitor_refresh",
            )
        )
    ).scalar_one()
    assert row.status == "pending"
    assert row.execution_kind == "competitor_refresh"
    assert row.target == {"channel_id": "comp-ch"}

    monkeypatch.setattr(competitors, "places_configured", lambda: True)
    captured: dict = {}

    async def _refresh(db_, tenant, *, name, address, category):
        captured.update(
            {
                "tenant": tenant,
                "name": name,
                "address": address,
                "category": category,
            }
        )
        return {"configured": True, "inserted": 4, "reason": None}

    monkeypatch.setattr(competitors, "refresh_external_peers", _refresh)
    row.status = "approved"
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert executed.status == "executed", executed.error
    assert executed.result_ref["refreshed"] is True
    assert executed.result_ref["inserted"] == 4
    assert captured == {
        "tenant": user_id,
        "name": "Sayvors Riyadh",
        "address": "King Fahd Rd, Riyadh",
        "category": "Cafe",
    }


async def test_competitor_changes_mcp_tool_lists_stored_diffs(
    db, user_id, other_user_id, monkeypatch
):
    from datetime import datetime, timezone

    from app.modules.analytics.models import CompetitorChange

    _wire(db, monkeypatch)
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            CompetitorChange(
                id="cc-mcp-own",
                tenant_id=user_id,
                place_id="place-1",
                competitor_name="Rival Coffee",
                field="rating",
                label="Rating",
                old_value=4.2,
                new_value=4.4,
                detected_at=now,
            ),
            CompetitorChange(
                id="cc-mcp-other",
                tenant_id=other_user_id,
                place_id="place-2",
                competitor_name="Other",
                field="rating",
                label="Rating",
                old_value=4.0,
                new_value=4.9,
                detected_at=now,
            ),
        ]
    )
    await db.commit()
    from app.modules.mcp_server.tools.competitors import (
        sayvors_list_competitor_changes,
    )

    with _mcp_context(user_id):
        out = await sayvors_list_competitor_changes(days=30)
    assert "Competitor changes" in out
    assert "Rival Coffee" in out
    assert "4.20" in out
    assert "4.40" in out
    assert "Other" not in out
    assert "Showing 1 of 1 change(s)" in out


async def test_competitor_refresh_executor_fails_closed_when_key_missing(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    await db.commit()
    _wire(db, monkeypatch)
    from app.modules.analytics import competitors
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.competitors import (
        sayvors_request_competitor_refresh,
    )

    monkeypatch.setattr(competitors, "places_configured", lambda: True)
    with _mcp_context(user_id):
        out = await sayvors_request_competitor_refresh("comp-ch")
        assert "Refresh competitor peers" in out
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "competitor_refresh",
            )
        )
    ).scalar_one()
    monkeypatch.setattr(competitors, "places_configured", lambda: False)
    row.status = "approved"
    await db.commit()
    failed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert failed.status == "failed"
    assert "GOOGLE_PLACES_API_KEY is not configured" in (failed.error or "")
