"""Write-ahead send claims for WhatsApp customer-visible messages (DUR-4).

The Meta Cloud API has no idempotency key. The old flow called the provider
and only then inserted the ``channel_messages`` row; a process death in that
window left no outbound row, so the retried event sent the same reply again.

Each logical send now reserves a durable ``whatsapp_send_claims`` row before
calling the provider:

* ``sending`` is committed first. A retry that finds this state cannot tell
  whether Meta accepted the first request, so it fails closed with
  ``MetaAmbiguousError`` instead of sending a duplicate.
* Success stores ``sent`` + the provider message id before the caller writes
  its inbox row. A retry after a crash between those two commits replays the
  stored provider id, and the caller reconciles the missing inbox row without
  calling Meta again.
* Definite pre-send/transient failures move the claim to ``retryable`` so a
  later event retry can send; permanent rejections move it to ``failed``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .models import WhatsAppSendClaim


@dataclass(frozen=True)
class SendClaimDecision:
    claim_id: str
    replay: bool
    provider_message_id: str | None
    content_type: str


async def _claim_or_replay(
    db,
    *,
    tenant_id: str,
    channel_id: str,
    part_key: str,
    content_type: str,
) -> SendClaimDecision:
    from .providers.base import MetaAmbiguousError

    now = datetime.now(timezone.utc)
    claim = WhatsAppSendClaim(
        tenant_id=tenant_id,
        channel_id=channel_id,
        part_key=part_key[:220],
        content_type=content_type,
        status="sending",
    )
    try:
        async with db.begin_nested():
            db.add(claim)
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(WhatsAppSendClaim).where(
                    WhatsAppSendClaim.channel_id == channel_id,
                    WhatsAppSendClaim.part_key == part_key[:220],
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            raise
        if existing.status == "sent":
            return SendClaimDecision(
                claim_id=existing.id,
                replay=True,
                provider_message_id=existing.provider_message_id,
                content_type=existing.content_type or content_type,
            )
        if existing.status == "retryable":
            claimed = await db.execute(
                update(WhatsAppSendClaim)
                .where(
                    WhatsAppSendClaim.id == existing.id,
                    WhatsAppSendClaim.status == "retryable",
                )
                .values(
                    status="sending",
                    content_type=content_type,
                    error=None,
                    updated_at=now,
                )
            )
            await db.commit()
            if (claimed.rowcount or 0) == 1:
                return SendClaimDecision(
                    claim_id=existing.id,
                    replay=False,
                    provider_message_id=None,
                    content_type=content_type,
                )
            raise MetaAmbiguousError(
                "A previous WhatsApp send attempt for this message has an "
                "unknown outcome; not sending again."
            )
        # sending / ambiguous / failed: outcome is unknown or terminal.
        raise MetaAmbiguousError(
            "A previous WhatsApp send attempt for this message has an "
            "unknown outcome; not sending again."
        )
    else:
        # Commit the claim BEFORE the provider call. This is the write-ahead
        # record that makes a crash visible to the next attempt.
        await db.commit()
        return SendClaimDecision(
            claim_id=claim.id,
            replay=False,
            provider_message_id=None,
            content_type=content_type,
        )


async def _set_claim_state(
    db,
    *,
    claim_id: str,
    status: str,
    provider_message_id: str | None = None,
    content_type: str | None = None,
    error: str | None = None,
) -> None:
    values: dict = {"status": status, "updated_at": datetime.now(timezone.utc)}
    if provider_message_id is not None:
        values["provider_message_id"] = provider_message_id[:200]
    if content_type is not None:
        values["content_type"] = content_type
    if error is not None:
        values["error"] = error[:500]
    result = await db.execute(
        update(WhatsAppSendClaim)
        .where(
            WhatsAppSendClaim.id == claim_id,
            WhatsAppSendClaim.status == "sending",
        )
        .values(**values)
    )
    await db.commit()
    if (result.rowcount or 0) != 1:
        raise RuntimeError("WhatsApp send claim is no longer owned by this attempt.")


async def mark_claim_sent(
    db,
    *,
    claim_id: str,
    provider_message_id: str,
    content_type: str,
) -> None:
    await _set_claim_state(
        db,
        claim_id=claim_id,
        status="sent",
        provider_message_id=provider_message_id,
        content_type=content_type,
    )


async def mark_claim_retryable(db, *, claim_id: str, error: str) -> None:
    await _set_claim_state(db, claim_id=claim_id, status="retryable", error=error)


async def mark_claim_ambiguous(db, *, claim_id: str, error: str) -> None:
    await _set_claim_state(db, claim_id=claim_id, status="ambiguous", error=error)


async def mark_claim_failed(db, *, claim_id: str, error: str) -> None:
    await _set_claim_state(db, claim_id=claim_id, status="failed", error=error)


async def send_with_claim(
    db,
    *,
    tenant_id: str,
    channel_id: str,
    part_key: str,
    content_type: str,
    send: Callable[[], Awaitable[str]],
    permanent_as_retryable: bool = False,
) -> tuple[str, str, bool]:
    """Send once under a durable claim, or replay the recorded provider id.

    Returns ``(provider_message_id, content_type, replayed)``. ``send`` is
    awaited only when this attempt owns a fresh claim.
    """
    from .providers.base import (
        MetaAmbiguousError,
        MetaAPIError,
        MetaTransportError,
    )

    decision = await _claim_or_replay(
        db,
        tenant_id=tenant_id,
        channel_id=channel_id,
        part_key=part_key,
        content_type=content_type,
    )
    if decision.replay:
        return (
            decision.provider_message_id or "",
            decision.content_type,
            True,
        )
    try:
        provider_message_id = await send()
    except MetaAmbiguousError as exc:
        await mark_claim_ambiguous(db, claim_id=decision.claim_id, error=str(exc))
        raise
    except MetaTransportError as exc:
        await mark_claim_retryable(db, claim_id=decision.claim_id, error=str(exc))
        raise
    except MetaAPIError as exc:
        status_code = getattr(exc, "status_code", 0) or 0
        if (
            permanent_as_retryable
            or status_code == 429
            or status_code >= 500
        ):
            await mark_claim_retryable(
                db, claim_id=decision.claim_id, error=str(exc)
            )
        else:
            await mark_claim_failed(
                db, claim_id=decision.claim_id, error=str(exc)
            )
        raise
    except ValueError as exc:
        # Payload validation (e.g. interactive buttons) failed before a
        # network send; allow the caller's text fallback or event retry.
        await mark_claim_retryable(db, claim_id=decision.claim_id, error=str(exc))
        raise
    except Exception as exc:  # noqa: BLE001 - unknown send outcome
        await mark_claim_ambiguous(db, claim_id=decision.claim_id, error=str(exc))
        raise MetaAmbiguousError(
            f"WhatsApp send outcome unknown: {type(exc).__name__}: {str(exc)[:200]}"
        ) from exc
    await mark_claim_sent(
        db,
        claim_id=decision.claim_id,
        provider_message_id=provider_message_id or "",
        content_type=content_type,
    )
    return provider_message_id or "", content_type, False
