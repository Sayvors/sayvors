"""Foodics webhook authentication and event identity.

Foodics does not sign webhook deliveries - their docs describe a plain JSON
POST. The only secret channel available is the URL itself: we register
``<webhook url>?token=<secret>`` with Foodics and reject anything else. A URL
token is a capability, so it is compared in constant time and never logged.

There is also no event id in the payload, so ``dedupe_key`` reconstructs one
from the entity's own identity and timestamp, falling back to a hash of the
body: an identical redelivery is the same event.
"""
from __future__ import annotations

import hashlib
import hmac
import json

from ....config import settings


def verify_webhook(token: str | None) -> bool:
    """Constant-time check of the URL capability. Fails closed when unset."""
    expected = (settings.FOODICS_WEBHOOK_SECRET or "").strip()
    if not expected:
        return False
    return bool(token) and hmac.compare_digest(str(token).strip(), expected)


def event_type(payload: dict) -> str:
    return str(payload.get("event") or "unknown")[:64]


def business_ref(payload: dict) -> str | None:
    business = payload.get("business") or {}
    ref = business.get("reference") if isinstance(business, dict) else None
    return str(ref)[:64] if ref is not None else None


def dedupe_key(payload: dict) -> str:
    """A stable id for one Foodics event (they send no event id).

    Order and customer events carry the entity id plus its timestamps; menu
    events carry an entity type/id plus the envelope timestamp; anything else
    falls back to a hash of the whole body.
    """
    event = event_type(payload)
    business = business_ref(payload) or ""
    for kind in ("order", "customer"):
        entity = payload.get(kind)
        if isinstance(entity, dict) and entity.get("id"):
            stamp = (
                entity.get("updated_at")
                or entity.get("created_at")
                or payload.get("timestamp")
            )
            return f"{event}:{business}:{kind}:{entity['id']}:{stamp}"[:200]
    entity = payload.get("entity")
    if isinstance(entity, dict) and entity.get("id"):
        return (
            f"{event}:{business}:{entity.get('type')}:{entity['id']}:"
            f"{payload.get('timestamp')}"
        )[:200]
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()[:32]
    return f"{event}:{business}:{digest}"[:200]
