"""Stable Kafka partition key for Meta webhook events.

Kafka only preserves ordering inside one partition. The legacy outbox relay
keys meta events by connection_id (or tenant_id), which pins every
conversation on one WhatsApp number (or worse, one tenant) to one partition.
Phase 2 keys by conversation instead:

    provider + external asset (phone number/page/IG account) + participant

so one conversation still always lands on the same partition, while many
conversations behind one number spread over all `meta-events` partitions.

The participant identifier is hashed to avoid putting raw phone numbers /
platform user ids in Kafka record keys (keys can surface in broker tooling);
the hash is deterministic across processes and restarts.
"""
from __future__ import annotations

import hashlib


def _clean(value) -> str:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    return str(value).strip()


def meta_event_partition_key(payload: dict) -> bytes | None:
    """Return the conversation partition key for a normalized Meta payload.

    ``payload`` is the ``event_outbox.payload`` envelope produced by the Meta
    webhook normalizer. Returns ``None`` when no useful identity exists so the
    relay can fall back to its historical key.
    """
    if not isinstance(payload, dict):
        return None

    provider = _clean(payload.get("provider")).lower()
    tenant = _clean(payload.get("tenant_id")) or "tenant-unknown"
    connection = _clean(payload.get("connection_id"))
    asset = _clean(payload.get("external_asset_id"))
    event_type = _clean(payload.get("event_type"))
    data = payload.get("payload")
    if not isinstance(data, dict):
        data = {}

    contact = ""
    if provider == "whatsapp":
        if event_type in ("message.received", "message.history"):
            contact = _clean(data.get("from"))
        elif event_type == "message.echo" or event_type.startswith(
            "message.status"
        ):
            contact = _clean(data.get("to"))
    elif provider in ("instagram", "facebook"):
        raw = data.get("raw")
        raw = raw if isinstance(raw, dict) else {}
        sender = raw.get("sender")
        sender = sender if isinstance(sender, dict) else {}
        author = data.get("from")
        author = author if isinstance(author, dict) else {}
        contact = _clean(sender.get("id")) or _clean(author.get("id"))

    if contact and asset and provider:
        participant_hash = hashlib.sha256(contact.encode("utf-8")).hexdigest()[:32]
        return (
            f"meta-conversation:{tenant}:{provider}:{asset}:{participant_hash}"
        ).encode("utf-8")
    if connection:
        return f"meta-connection:{tenant}:{connection}".encode("utf-8")
    if asset and provider:
        return f"meta-asset:{tenant}:{provider}:{asset}".encode("utf-8")
    return None
