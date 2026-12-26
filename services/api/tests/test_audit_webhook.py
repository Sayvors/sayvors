from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.modules.admin.models import AdminNotification
from app.modules.audit.models import AuditRequest

pytestmark = pytest.mark.asyncio

SECRET = "test-audit-webhook-secret"
TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"


def _payload(**overrides):
    base = {
        "event": "audit.requested",
        "received_at": "2026-12-26T09:14:22.481Z",
        "contact": {
            "name": "Syab Ahmad",
            "email": "Syab@Example.com",
            "mobile": "0535643335",
            "locale": "en",
        },
        "business": {
            "place_id": "ChIJ-test-place",
            "no_business_yet": False,
            "gmaps_link": None,
        },
        "source": {
            "page": "/audit",
            "user_agent": "Mozilla/5.0",
            "ip": "203.0.113.42",
        },
    }
    base.update(overrides)
    return base


def _signed(
    payload,
    *,
    secret: str = SECRET,
    timestamp: int | None = None,
    delivery: str | None = None,
    event: str | None = "audit.requested",
):
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ts = int(time.time() if timestamp is None else timestamp)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Sayvors-Audit-Webhook/1.0",
        "X-Sayvors-Event": event or "audit.requested",
        "X-Sayvors-Delivery": delivery or str(uuid.uuid4()),
        "X-Sayvors-Timestamp": str(ts),
    }
    if secret:
        headers["X-Sayvors-Signature"] = "sha256=" + hmac.new(
            secret.encode("utf-8"),
            str(ts).encode("utf-8") + b"." + raw,
            hashlib.sha256,
        ).hexdigest()
    return raw, headers


async def test_signed_audit_webhook_stores_lead_normalizes_and_notifies_admin(
    client, db, monkeypatch
):
    monkeypatch.setattr(settings, "AUDIT_WEBHOOK_SECRET", SECRET)
    payload = _payload()
    raw, headers = _signed(payload, delivery="delivery-1")
    res = client.post("/webhooks/sayvors-audit", content=raw, headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["status"] == "received"
    assert body["dedupe"] is None

    rows = list((await db.execute(select(AuditRequest))).scalars().all())
    assert len(rows) == 1
    row = rows[0]
    assert row.id == body["id"]
    assert row.delivery_id == "delivery-1"
    assert row.name == "Syab Ahmad"
    assert row.email == "syab@example.com"
    # 0535643335 normalizes to E.164.
    assert row.mobile == "+966535643335"
    assert row.locale == "en"
    assert row.place_id == "ChIJ-test-place"
    assert row.no_business_yet is False
    assert row.gmaps_link is None
    assert row.source_page == "/audit"
    assert row.source_user_agent == "Mozilla/5.0"
    assert row.source_ip == "203.0.113.42"
    assert row.status == "received"
    assert row.received_at is not None
    assert row.raw_payload["event"] == "audit.requested"

    notifications = list(
        (await db.execute(select(AdminNotification))).scalars().all()
    )
    assert len(notifications) == 1
    note = notifications[0]
    assert note.kind == "audit_request"
    assert note.href == "/audit-requests"
    assert "Syab Ahmad" in note.title
    assert "syab@example.com" in (note.body or "")
    assert "+966535643335" in (note.body or "")

    # Same delivery id replay: 200 duplicate, no duplicate row or bell entry.
    raw2, headers2 = _signed(payload, delivery="delivery-1")
    replay = client.post("/webhooks/sayvors-audit", content=raw2, headers=headers2)
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "duplicate"
    assert replay.json()["id"] == row.id
    assert replay.json()["dedupe"] == "delivery"
    assert (await db.execute(select(func.count(AuditRequest.id)))).scalar_one() == 1
    assert (
        await db.execute(select(func.count(AdminNotification.id)))
    ).scalar_one() == 1

    # Same email with a new delivery id is a lead duplicate (email key).
    raw3, headers3 = _signed(payload, delivery="delivery-2")
    again = client.post("/webhooks/sayvors-audit", content=raw3, headers=headers3)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "duplicate"
    assert again.json()["dedupe"] == "email"
    assert (await db.execute(select(func.count(AuditRequest.id)))).scalar_one() == 1

    # Same delivery id with a different email is a retry duplicate too.
    other = _payload(
        contact={**payload["contact"], "email": "different@example.com"}
    )
    raw4, headers4 = _signed(other, delivery="delivery-1")
    retry_other = client.post("/webhooks/sayvors-audit", content=raw4, headers=headers4)
    assert retry_other.status_code == 200, retry_other.text
    assert retry_other.json()["status"] == "duplicate"
    assert retry_other.json()["dedupe"] == "delivery"
    assert retry_other.json()["id"] == row.id

    # New delivery + new email creates a new lead.
    new_lead = _payload(
        contact={
            "name": "Second Lead",
            "email": "second@example.com",
            "mobile": "0500000002",
            "locale": "en",
        }
    )
    raw5, headers5 = _signed(new_lead, delivery="delivery-3")
    created2 = client.post("/webhooks/sayvors-audit", content=raw5, headers=headers5)
    assert created2.status_code == 200, created2.text
    assert created2.json()["status"] == "received"
    assert created2.json()["dedupe"] is None
    assert created2.json()["id"] != row.id
    assert (await db.execute(select(func.count(AuditRequest.id)))).scalar_one() == 2
    assert (
        await db.execute(select(func.count(AdminNotification.id)))
    ).scalar_one() == 2


async def test_audit_webhook_rejects_bad_signature_and_stale_timestamp(
    client, db, monkeypatch
):
    monkeypatch.setattr(settings, "AUDIT_WEBHOOK_SECRET", SECRET)
    raw, headers = _signed(_payload())
    bad = {**headers, "X-Sayvors-Signature": "sha256=" + "0" * 64}
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=bad).status_code == 401
    empty_sig = {**headers, "X-Sayvors-Signature": ""}
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=empty_sig).status_code == 401
    missing_sig = {k: v for k, v in headers.items() if k != "X-Sayvors-Signature"}
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=missing_sig).status_code == 401

    # Tampering with the raw body invalidates the signature (raw bytes signed).
    tampered = raw.replace(b"Syab", b"Evil")
    assert client.post("/webhooks/sayvors-audit", content=tampered, headers=headers).status_code == 401

    stale_raw, stale_headers = _signed(_payload(), timestamp=int(time.time()) - 600)
    stale = client.post(
        "/webhooks/sayvors-audit", content=stale_raw, headers=stale_headers
    )
    assert stale.status_code == 401
    assert "Stale" in stale.json()["detail"]

    missing_ts = {k: v for k, v in headers.items() if k != "X-Sayvors-Timestamp"}
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=missing_ts).status_code == 401
    assert (await db.execute(select(func.count(AuditRequest.id)))).scalar_one() == 0


async def test_audit_webhook_without_secret_fails_closed(
    client, db, monkeypatch
):
    monkeypatch.setattr(settings, "AUDIT_WEBHOOK_SECRET", "")
    raw, headers = _signed(_payload(), secret="")
    res = client.post("/webhooks/sayvors-audit", content=raw, headers=headers)
    assert res.status_code == 503, res.text
    assert "not configured" in res.json()["detail"]
    assert (await db.execute(select(func.count(AuditRequest.id)))).scalar_one() == 0


async def test_audit_webhook_validates_fields_and_escape_hatch(
    client, db, monkeypatch
):
    monkeypatch.setattr(settings, "AUDIT_WEBHOOK_SECRET", SECRET)

    bad = _payload()
    bad["contact"] = {**bad["contact"], "email": "not-an-email"}
    raw, headers = _signed(bad)
    res = client.post("/webhooks/sayvors-audit", content=raw, headers=headers)
    assert res.status_code == 422, res.text

    bad_locale = _payload()
    bad_locale["contact"] = {**bad_locale["contact"], "locale": "fr"}
    raw, headers = _signed(bad_locale)
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=headers).status_code == 422

    bad_event = _payload(event="something.else")
    raw, headers = _signed(bad_event)
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=headers).status_code == 422

    no_business = _payload(
        contact={
            "name": "Ahmed Ali",
            "email": "ahmed@example.com",
            "mobile": "+966500000001",
            "locale": "ar",
        },
        business={
            "place_id": "ChIJ-should-be-dropped",
            "no_business_yet": True,
            "gmaps_link": "https://maps.google.com/?q=test",
        },
    )
    raw, headers = _signed(no_business)
    ok = client.post("/webhooks/sayvors-audit", content=raw, headers=headers)
    assert ok.status_code == 200, ok.text
    row = (
        await db.execute(select(AuditRequest).where(AuditRequest.email == "ahmed@example.com"))
    ).scalar_one()
    assert row.no_business_yet is True
    assert row.place_id is None
    assert row.locale == "ar"
    assert row.mobile == "+966500000001"
    assert row.gmaps_link == "https://maps.google.com/?q=test"


async def test_admin_audit_requests_list_and_bell_notification(
    client, db, monkeypatch
):
    monkeypatch.setattr(settings, "AUDIT_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)

    async def _allow(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.modules.auth.rate_limit.rate_limit", _allow)
    raw, headers = _signed(_payload(), delivery="admin-list-1")
    assert client.post("/webhooks/sayvors-audit", content=raw, headers=headers).status_code == 200

    login = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers={"host": "localhost"},
    )
    assert login.status_code == 200, login.text
    admin_headers = {"host": "localhost", "X-Requested-With": "XMLHttpRequest"}

    res = client.get("/api/v1/admin/audit-requests", headers=admin_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["name"] == "Syab Ahmad"
    assert item["email"] == "syab@example.com"
    assert item["mobile"] == "+966535643335"
    assert item["status"] == "received"
    assert item["locale"] == "en"

    search = client.get(
        "/api/v1/admin/audit-requests?q=syab", headers=admin_headers
    )
    assert search.status_code == 200
    assert search.json()["total"] == 1
    none = client.get(
        "/api/v1/admin/audit-requests?q=nobody", headers=admin_headers
    )
    assert none.json()["total"] == 0

    bell = client.get("/api/v1/admin/notifications", headers=admin_headers)
    assert bell.status_code == 200, bell.text
    items = bell.json()["items"]
    assert any(
        note["kind"] == "audit_request"
        and note["href"] == "/audit-requests"
        and "Syab Ahmad" in note["title"]
        for note in items
    )
    assert bell.json()["unread_count"] >= 1
