"""Internal Alertmanager webhook: auth, admin bell fan-out, ops email."""
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.config import settings
from app.modules.admin.models import AdminNotification

pytestmark = pytest.mark.asyncio

SECRET = "test-alert-secret"

PAYLOAD = {
    "version": "4",
    "status": "firing",
    "alerts": [
        {
            "status": "firing",
            "labels": {"alertname": "SayvorsApiDown", "severity": "critical"},
            "annotations": {"summary": "API unreachable", "description": "for 2 minutes"},
            "startsAt": "2026-12-05T10:00:00Z",
            "fingerprint": "abc123",
        }
    ],
}


def _post(client, payload=None):
    return client.post(
        "/api/v1/ops/alerts",
        json=payload or PAYLOAD,
        headers={"Authorization": f"Bearer {SECRET}"},
    )


async def test_rejects_when_secret_is_unset(client, monkeypatch):
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_SECRET", "")

    resp = _post(client)

    assert resp.status_code == 503


async def test_rejects_wrong_bearer(client, monkeypatch):
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_SECRET", SECRET)

    resp = client.post(
        "/api/v1/ops/alerts",
        json=PAYLOAD,
        headers={"Authorization": "Bearer wrong"},
    )

    assert resp.status_code == 401


async def test_rejects_an_oversized_body(client, monkeypatch):
    """A webhook body is capped while streaming, never buffered in full."""
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_SECRET", SECRET)
    huge = {"alerts": [{"annotations": {"blob": "a" * 1_100_000}}]}

    resp = client.post(
        "/api/v1/ops/alerts",
        json=huge,
        headers={"Authorization": f"Bearer {SECRET}"},
    )

    assert resp.status_code == 413


async def test_rejects_invalid_json_with_the_secret(client, monkeypatch):
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_SECRET", SECRET)

    resp = client.post(
        "/api/v1/ops/alerts",
        content=b"not json",
        headers={"Authorization": f"Bearer {SECRET}", "Content-Type": "application/json"},
    )

    assert resp.status_code == 400


async def test_firing_alert_notifies_admin_and_queues_email(client, db, monkeypatch):
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(settings, "OPS_ALERT_EMAIL", "ops@sayvors.com")
    with patch(
        "app.modules.email.service.send_ops_alert_email",
        new_callable=AsyncMock,
        return_value="outbox-id",
    ) as mail:
        resp = _post(client)

    assert resp.status_code == 200, resp.text
    assert resp.json()["notified"] == 1

    rows = (
        await db.execute(
            select(AdminNotification).where(
                AdminNotification.title.contains("SayvorsApiDown")
            )
        )
    ).scalars().all()
    assert rows and rows[0].severity == "crit"
    mail.assert_awaited_once()


async def test_resolved_only_payload_is_a_noop(client, db, monkeypatch):
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_SECRET", SECRET)
    before = len((await db.execute(select(AdminNotification))).scalars().all())

    resp = _post(
        client,
        {
            "status": "resolved",
            "alerts": [{**PAYLOAD["alerts"][0], "status": "resolved"}],
        },
    )

    assert resp.status_code == 200
    assert resp.json()["notified"] == 0
    after = len((await db.execute(select(AdminNotification))).scalars().all())
    assert after == before
