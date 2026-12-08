"""X webhook security: CRC, signatures, ingress dedupe."""
import base64
import hashlib
import hmac
import json

import pytest
from sqlalchemy import select

from app.modules.channels.models import XWebhookEvent
from app.modules.channels.x import webhooks as wh

SECRET = "client-secret"
TOKEN = "a" * 48


def _sign(message: bytes, secret: str = SECRET) -> str:
    digest = hmac.new(secret.encode(), message, hashlib.sha256).digest()
    return "sha256=" + base64.b64encode(digest).decode()


def test_crc_rejects_a_token_that_is_not_x_shaped():
    assert wh.crc_response(SECRET, "hello", "", _sign(b"hello")) is None


def test_crc_rejects_a_bad_request_signature():
    nonce = "n1"
    assert wh.crc_response(SECRET, TOKEN, nonce, "sha256=wrong") is None


def test_crc_signs_only_the_token_after_validation():
    nonce = "n1"
    request_sig = _sign(f"crc_token={TOKEN}&nonce={nonce}".encode())
    assert wh.crc_response(SECRET, TOKEN, nonce, request_sig) == {
        "response_token": _sign(TOKEN.encode())
    }


def test_signature_verification_rejects_a_tampered_body():
    body = b'{"data": {"event_uuid": "1"}}'
    assert wh.verify_signature(SECRET, body, _sign(body)) is True
    assert wh.verify_signature(SECRET, body + b" ", _sign(body)) is False
    assert wh.verify_signature(SECRET, body, None) is False


def test_crc_endpoint(client, monkeypatch):
    from app.modules.channels.x import webhook_router

    monkeypatch.setattr(webhook_router.settings, "X_CLIENT_SECRET", SECRET)
    nonce = "n1"
    sig = _sign(f"crc_token={TOKEN}&nonce={nonce}".encode())

    res = client.get(
        f"/api/v1/channels/x/webhooks?crc_token={TOKEN}&nonce={nonce}",
        headers={"X-Twitter-Webhooks-Signature-OAuth2": sig},
    )

    assert res.status_code == 200
    assert res.json()["response_token"] == _sign(TOKEN.encode())


def test_crc_endpoint_rejects_an_unsigned_token(client, monkeypatch):
    from app.modules.channels.x import webhook_router

    monkeypatch.setattr(webhook_router.settings, "X_CLIENT_SECRET", SECRET)

    res = client.get(
        f"/api/v1/channels/x/webhooks?crc_token={TOKEN}&nonce=n1",
        headers={"X-Twitter-Webhooks-Signature-OAuth2": "sha256=wrong"},
    )

    assert res.status_code == 400


@pytest.mark.asyncio
async def test_signed_event_is_persisted_once(client, db, monkeypatch):
    from app.modules.channels.x import webhook_router

    monkeypatch.setattr(webhook_router.settings, "X_CLIENT_SECRET", SECRET)
    body = json.dumps({
        "data": {"event_uuid": "evt-1", "event_type": "dm.received", "payload": {}}
    }).encode()
    headers = {"X-Twitter-Webhooks-Signature-OAuth2": _sign(body)}

    assert client.post("/api/v1/channels/x/webhooks", content=body, headers=headers).status_code == 200
    # X retries: the same event_uuid must be acknowledged but stored once.
    assert client.post("/api/v1/channels/x/webhooks", content=body, headers=headers).status_code == 200

    rows = (
        await db.execute(
            select(XWebhookEvent).where(XWebhookEvent.event_uuid == "evt-1")
        )
    ).scalars().all()
    assert len(rows) == 1


def test_unsigned_event_is_rejected(client, monkeypatch):
    from app.modules.channels.x import webhook_router

    monkeypatch.setattr(webhook_router.settings, "X_CLIENT_SECRET", SECRET)
    body = json.dumps({"data": {"event_uuid": "evt-2"}}).encode()

    res = client.post(
        "/api/v1/channels/x/webhooks", content=body,
        headers={"X-Twitter-Webhooks-Signature-OAuth2": "sha256=wrong"},
    )

    assert res.status_code == 403
