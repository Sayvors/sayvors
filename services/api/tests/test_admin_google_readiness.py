"""Admin Google readiness: aggregate counts, never tenant identity or secrets."""
from datetime import datetime, timedelta, timezone

import pytest

import app.modules.admin.models  # noqa: F401 (registers admin tables)

TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"
_HOST = {"host": "localhost"}


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.auth.rate_limit.rate_limit", _allow)


@pytest.fixture
def admin_csrf(client, monkeypatch):
    monkeypatch.setattr("app.config.settings.ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    login = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers=_HOST,
    )
    assert login.status_code == 200
    return {**_HOST, "X-Requested-With": "XMLHttpRequest"}


async def _channel(
    db,
    channel_id: str,
    user_id: str,
    *,
    account: str,
    platform: str = "google_reviews",
    status: str = "active",
    tokens: bool = True,
    name: str = "Place",
) -> None:
    from app.modules.channels.models import Channel

    db.add(Channel(
        id=channel_id,
        user_id=user_id,
        platform=platform,
        platform_user_id=account,
        display_name=name,
        access_token="enc-at" if tokens else None,
        refresh_token="enc-rt" if tokens else None,
        status=status,
    ))
    await db.flush()


async def _verification(
    db, channel_id: str, status: str, *, age_days: int = 0
) -> None:
    from app.modules.channels.models import VerificationRecord

    db.add(VerificationRecord(
        channel_id=channel_id,
        status=status,
        updated_at=datetime.now(timezone.utc) - timedelta(days=age_days),
    ))
    await db.flush()


@pytest.mark.asyncio
async def test_readiness_counts_are_aggregate_only(client, db, user_id, admin_csrf):
    await _channel(
        db, "ch-ready-1", user_id, account="acc-1", name="Riyadh Secret Branch"
    )
    await _channel(db, "ch-ready-2", user_id, account="acc-2", name="Jeddah Branch")
    await _channel(
        db, "ch-ready-3", user_id, account="acc-2",
        status="expired", tokens=False, name="Dammam Branch",
    )
    await _channel(
        db, "ch-ready-4", user_id, account="acc-3",
        tokens=False, name="Khobar Branch",
    )
    await _channel(
        db, "ch-ready-wa", user_id, account="wa-1",
        platform="whatsapp", name="WhatsApp Only",
    )
    await _verification(db, "ch-ready-1", "pending", age_days=10)
    await _verification(db, "ch-ready-2", "verified")
    await db.commit()

    resp = client.get("/api/v1/admin/google-readiness", headers=admin_csrf)

    assert resp.status_code == 200
    body = resp.json()
    assert body["channels"] == {
        "total": 4,
        "active": 3,
        "inactive": 1,
        "with_tokens": 2,
        "active_without_tokens": 1,
        "accounts": 3,
        "missing_verification_record": 2,
        "by_status": {"active": 3, "expired": 1},
    }
    assert body["verifications"]["by_status"] == {"pending": 1, "verified": 1}
    assert body["verifications"]["awaiting"] == 1
    assert body["verifications"]["verified"] == 1
    assert body["verifications"]["stale_pending"] == 1
    assert set(body["config"]) == {
        "oauth_configured", "redirect_configured", "places_key_configured"
    }

    alert_keys = {alert["key"] for alert in body["alerts"]}
    assert {"missing_tokens", "verification_coverage", "stale_verification"} <= alert_keys

    # Aggregate-only: neither the tenant nor the location names may appear.
    assert user_id not in resp.text
    assert "Riyadh Secret Branch" not in resp.text
    assert "Jeddah Branch" not in resp.text
    assert "Khobar Branch" not in resp.text


@pytest.mark.asyncio
async def test_empty_fleet_reports_no_locations(client, admin_csrf):
    resp = client.get("/api/v1/admin/google-readiness", headers=admin_csrf)

    assert resp.status_code == 200
    body = resp.json()
    assert body["channels"]["total"] == 0
    assert body["verifications"]["by_status"] == {}
    assert "no_locations" in {alert["key"] for alert in body["alerts"]}


def test_requires_admin(client):
    resp = client.get("/api/v1/admin/google-readiness", headers=_HOST)

    assert resp.status_code == 401
