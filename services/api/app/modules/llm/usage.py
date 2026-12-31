"""LLM / embedding / voice metering: per-call usage events + aggregations.

Recording is awaited by the provider paths (with bounded retries) so a
committed generation does not silently lose its accounting row. A metering
failure never turns a successful reply into an error: it is logged with the
full call context after the retry budget is exhausted.

Voice rows share the same table (purpose ``voice.tts`` / ``voice.asr``) but
are excluded from token overviews by the ``voice.*`` prefix.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, or_, select

logger = logging.getLogger(__name__)

# Voice rows live in the same events table (dotted purpose) but their
# quantity is characters (TTS) or audio milliseconds (ASR), not LLM tokens —
# the token overviews below exclude anything under this prefix.
VOICE_PURPOSE_PREFIX = "voice."

# Bounded retries for the metering insert. Transient lock timeouts / dropped
# connections are common under load; three quick attempts absorb them without
# holding up the reply path for long.
USAGE_WRITE_ATTEMPTS = 3
USAGE_WRITE_RETRY_DELAY_SECONDS = 0.05
# Pending rows older than this are treated as abandoned by a dead process.
USAGE_PENDING_STALE_SECONDS = 20 * 60

_PRICING_VERSION = "v1.0"
_VOICE_TTS_PURPOSE = "voice.tts"
_VOICE_ASR_PURPOSE = "voice.asr"


def _non_voice():
    """Filter keeping legacy NULL-purpose rows while dropping voice events."""
    from .models import LLMUsageEvent

    return or_(LLMUsageEvent.purpose.is_(None),
               ~LLMUsageEvent.purpose.like(VOICE_PURPOSE_PREFIX + "%"))


# Overridable in tests (defaults to the production session factory).
_session_factory = None

# Retained as an empty compatibility attribute: recording is awaited now, not
# scheduled fire-and-forget. Existing test helpers drain this set harmlessly.
_pending: set = set()


def _get_session_factory():
    if _session_factory is not None:
        return _session_factory
    from ...database import async_session

    return async_session


async def await_maybe(value):
    """Await ``value`` when it is awaitable; tolerate sync test doubles.

    Call sites accept either the real async recorder or a sync monkeypatched
    capture in existing tests. Production always returns an awaitable.
    """
    if inspect.isawaitable(value):
        return await value
    return value


def _event_id(tenant_id: str | None, idempotency_key: str | None) -> str | None:
    if not idempotency_key:
        return None
    scope = tenant_id or "system"
    return str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"sayvors:usage:{scope}:{idempotency_key}",
    ))


@dataclass(frozen=True)
class UsageHandle:
    """Handle to a pre-created usage event.

    ``active=True`` means finish should update the row (newly started or
    reusing a crashed pending attempt). ``active=False`` means the idempotent
    deterministic event already reached a terminal state and must not be
    rewritten or duplicated; ``event_id=None`` means the pre-write failed and
    finish should fall back to a final insert.
    """

    event_id: str | None = None
    active: bool = True


async def _update_usage_fields(fields: dict) -> None:
    """Update a pre-created pending row in its own transaction.

    If the row disappeared (retention/test reset), insert it under the same id
    so the final event is still durable.
    """
    from .models import LLMUsageEvent

    async with _get_session_factory()() as db:
        row = await db.get(LLMUsageEvent, fields["id"])
        if row is None:
            db.add(LLMUsageEvent(**fields))
            await db.commit()
            return
        for key, value in fields.items():
            if key in ("id", "created_at"):
                continue
            if hasattr(row, key):
                setattr(row, key, value)
        await db.commit()


async def _insert_usage_fields(fields: dict) -> None:
    """Insert one event in its own session/transaction.

    A duplicate deterministic id (a replayed voice call with the same
    idempotency key) is a success, not an error: the first writer already
    recorded the event.
    """
    from sqlalchemy.exc import IntegrityError

    from .models import LLMUsageEvent

    async with _get_session_factory()() as db:
        event_id = fields.get("id")
        if event_id and await db.get(LLMUsageEvent, event_id) is not None:
            return
        db.add(LLMUsageEvent(**fields))
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            if event_id:
                async with _get_session_factory()() as check_db:
                    if await check_db.get(LLMUsageEvent, event_id) is not None:
                        return
            raise


async def _write_usage_event(
    fields: dict, *, existing_id: str | None = None
) -> bool:
    """Persist (insert or finalize) one usage event with bounded retry."""
    from ..billing.units import micro_to_cents_ceil

    last_error: Exception | None = None
    for attempt in range(1, USAGE_WRITE_ATTEMPTS + 1):
        try:
            if existing_id:
                fields = {**fields, "id": existing_id}
                await _update_usage_fields(fields)
            else:
                await _insert_usage_fields(fields)
            return True
        except Exception as e:  # noqa: BLE001 - metering must never break the reply
            last_error = e
            if attempt < USAGE_WRITE_ATTEMPTS:
                logger.warning(
                    "Usage event write failed attempt %d/%d tenant=%s model=%s "
                    "purpose=%s existing=%s: %s",
                    attempt, USAGE_WRITE_ATTEMPTS,
                    fields.get("tenant_id"), fields.get("model_id"),
                    fields.get("purpose"), bool(existing_id), e,
                )
                await asyncio.sleep(
                    USAGE_WRITE_RETRY_DELAY_SECONDS * attempt
                )
    logger.error(
        "Usage event write failed permanently after %d attempts: tenant=%s "
        "provider=%s model=%s purpose=%s tokens=%s/%s cost_cents=%s "
        "charge_micro_usd=%s ledger_id=%s error=%s",
        USAGE_WRITE_ATTEMPTS,
        fields.get("tenant_id"), fields.get("provider"),
        fields.get("model_id"), fields.get("purpose"),
        fields.get("prompt_tokens"), fields.get("completion_tokens"),
        fields.get("cost_cents"), fields.get("charge_micro_usd"),
        fields.get("ledger_id"), last_error,
    )
    return False


async def _start_usage_fields(
    fields: dict, *, deterministic: bool
) -> UsageHandle:
    """Pre-insert a pending event before the provider call; never raises."""
    from sqlalchemy.exc import IntegrityError

    from .models import LLMUsageEvent

    last_error: Exception | None = None
    for attempt in range(1, USAGE_WRITE_ATTEMPTS + 1):
        try:
            async with _get_session_factory()() as db:
                event_id = fields["id"]
                existing = (
                    await db.get(LLMUsageEvent, event_id)
                    if deterministic
                    else None
                )
                if existing is not None:
                    return UsageHandle(
                        event_id=event_id,
                        active=existing.status == "pending",
                    )
                db.add(LLMUsageEvent(**fields))
                try:
                    await db.commit()
                except IntegrityError:
                    await db.rollback()
                    if deterministic:
                        async with _get_session_factory()() as check_db:
                            existing = await check_db.get(LLMUsageEvent, event_id)
                        if existing is not None:
                            return UsageHandle(
                                event_id=event_id,
                                active=existing.status == "pending",
                            )
                    raise
                return UsageHandle(event_id=event_id, active=True)
        except Exception as e:  # noqa: BLE001 - metering never breaks a reply
            last_error = e
            if attempt < USAGE_WRITE_ATTEMPTS:
                logger.warning(
                    "Usage event pre-write failed attempt %d/%d tenant=%s "
                    "model=%s purpose=%s: %s",
                    attempt, USAGE_WRITE_ATTEMPTS,
                    fields.get("tenant_id"), fields.get("model_id"),
                    fields.get("purpose"), e,
                )
                await asyncio.sleep(
                    USAGE_WRITE_RETRY_DELAY_SECONDS * attempt
                )
    logger.error(
        "Usage event pre-write failed after %d attempts (final write will be "
        "attempted): tenant=%s provider=%s model=%s purpose=%s error=%s",
        USAGE_WRITE_ATTEMPTS,
        fields.get("tenant_id"), fields.get("provider"),
        fields.get("model_id"), fields.get("purpose"), last_error,
    )
    return UsageHandle(event_id=None, active=True)


async def start_usage_event(
    *,
    tenant_id: str | None,
    provider: str | None,
    model_id: str | None,
    api_model: str | None,
    purpose: str | None,
    channel_id: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    ledger_id: str | None = None,
    idempotency_key: str | None = None,
) -> UsageHandle:
    """Durably pre-create a pending usage row before calling a provider.

    This closes the crash-loss window: if the process dies after the provider
    replies but before final usage is committed, the pending row still exists
    and the reaper marks it abandoned instead of losing the call entirely.
    """
    from ..billing import pricing

    deterministic_id = _event_id(tenant_id, idempotency_key)
    event_id = deterministic_id or str(uuid.uuid4())
    fields = {
        "id": event_id,
        "tenant_id": tenant_id,
        "provider": provider or "unknown",
        "model_id": model_id,
        "api_model": api_model or "",
        "purpose": purpose,
        "channel_id": channel_id,
        "prompt_tokens": max(0, int(prompt_tokens or 0)),
        "completion_tokens": max(0, int(completion_tokens or 0)),
        "total_tokens": max(0, int(total_tokens or 0)),
        "latency_ms": 0,
        "status": "pending",
        "error": None,
        "cost_cents": 0,
        "provider_cost_micro_usd": 0,
        "infrastructure_cost_micro_usd": 0,
        "delivery_cost_micro_usd": 0,
        "charge_micro_usd": 0,
        "credits_micro": 0,
        "margin_bp": pricing.margin_bp(),
        "sc_per_usd": pricing.sc_per_usd(),
        "pricing_version": _PRICING_VERSION,
        "ledger_id": ledger_id,
    }
    return await _start_usage_fields(
        fields, deterministic=bool(deterministic_id)
    )


def _llm_usage_fields(
    req,
    resp,
    latency_ms: int,
    status: str,
    error: str | None,
    cost_cents: int,
    ledger_id: str | None,
    pricing_kind: str | None,
    *,
    cost_micro_usd: int | None = None,
    event_id: str | None = None,
) -> dict:
    from ..billing import pricing
    from ..billing.units import cents_to_micro, micro_to_cents_ceil

    usage = resp.usage if resp is not None else None
    prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
    completion_tokens = getattr(usage, "completion_tokens", 0) or 0
    model_id = getattr(req, "model_id", None) or getattr(req, "model", "") or ""
    billable = (
        status in ("ok", "cancelled")
        and (prompt_tokens > 0 or completion_tokens > 0)
    )
    if billable:
        if pricing_kind == pricing.EMBED_INPUT:
            provider_micro = pricing.embedding_provider_cost_micro_usd(
                model_id, prompt_tokens
            )
        else:
            provider_micro = pricing.llm_provider_cost_micro_usd(
                model_id, prompt_tokens, completion_tokens
            )
        infra_micro = pricing.infra_cost_micro_usd()
        delivery_micro = provider_micro + infra_micro
        computed_charge_micro = pricing.charge_micro_usd(delivery_micro)
    else:
        provider_micro = 0
        infra_micro = 0
        delivery_micro = 0
        computed_charge_micro = 0
    success_status = status in ("ok", "cancelled")
    if not success_status:
        recorded_charge_micro = 0
        recorded_cost_cents = 0
    elif cost_micro_usd is not None:
        recorded_charge_micro = max(0, int(cost_micro_usd))
        recorded_cost_cents = micro_to_cents_ceil(recorded_charge_micro)
    elif cost_cents:
        # Legacy callers pass whole cents (old rounded display value).
        recorded_cost_cents = max(0, int(cost_cents))
        recorded_charge_micro = cents_to_micro(recorded_cost_cents)
    else:
        recorded_charge_micro = computed_charge_micro
        recorded_cost_cents = (
            micro_to_cents_ceil(recorded_charge_micro)
            if recorded_charge_micro > 0 else 0
        )
    return {
        "id": event_id or str(uuid.uuid4()),
        "tenant_id": getattr(req, "tenant_id", None),
        "provider": (
            (resp.provider if resp is not None else None)
            or _provider_from_model(getattr(req, "model_id", None))
        ),
        "model_id": getattr(req, "model_id", None),
        "api_model": getattr(req, "model", "") or "",
        "purpose": getattr(req, "purpose", None),
        "channel_id": getattr(req, "channel_id", None),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": getattr(usage, "total_tokens", 0) or 0,
        "latency_ms": latency_ms,
        "status": status,
        "error": error,
        "cost_cents": recorded_cost_cents,
        "provider_cost_micro_usd": provider_micro,
        "infrastructure_cost_micro_usd": infra_micro,
        "delivery_cost_micro_usd": delivery_micro,
        "charge_micro_usd": recorded_charge_micro,
        "credits_micro": recorded_charge_micro * pricing.sc_per_usd(),
        "margin_bp": pricing.margin_bp(),
        "sc_per_usd": pricing.sc_per_usd(),
        "pricing_version": _PRICING_VERSION,
        "ledger_id": ledger_id,
    }


async def record_usage_event(
    req,
    resp,
    latency_ms: int,
    status: str = "ok",
    error: str | None = None,
    *,
    cost_cents: int = 0,
    cost_micro_usd: int | None = None,
    ledger_id: str | None = None,
    pricing_kind: str | None = None,
    existing_id: str | None = None,
    event_id: str | None = None,
) -> bool:
    """Persist/finalize one LLM/embedding usage event. Never raises.

    ``cost_micro_usd`` is the authoritative exact charge and ``ledger_id``
    links the metering row to the durable hold. ``existing_id`` updates a row
    pre-created by :func:`start_usage_event`; without it a new row is inserted
    (legacy/tests/recovery fallback). ``pricing_kind=EMBED_INPUT`` prices the
    computed provider fields from the embedding rate card.
    """
    fields = _llm_usage_fields(
        req, resp, latency_ms, status, error,
        cost_cents, ledger_id, pricing_kind,
        cost_micro_usd=cost_micro_usd,
        event_id=existing_id or event_id,
    )
    return await _write_usage_event(
        fields, existing_id=existing_id
    )


async def finish_usage_event(
    handle: UsageHandle | None,
    req,
    resp,
    latency_ms: int,
    status: str = "ok",
    error: str | None = None,
    *,
    cost_cents: int = 0,
    cost_micro_usd: int | None = None,
    ledger_id: str | None = None,
    pricing_kind: str | None = None,
) -> bool:
    """Finalize a pre-created usage row, or insert if pre-write failed."""
    if handle is not None and not handle.active:
        return True
    return await await_maybe(record_usage_event(
        req,
        resp,
        latency_ms,
        status=status,
        error=error,
        cost_cents=cost_cents,
        cost_micro_usd=cost_micro_usd,
        ledger_id=ledger_id,
        pricing_kind=pricing_kind,
        existing_id=handle.event_id if handle is not None else None,
    ))


async def abandon_stale_usage_events(
    *, limit: int = 100, max_age_seconds: int = USAGE_PENDING_STALE_SECONDS
) -> int:
    """Mark pending rows abandoned by a process that died mid-provider-call.

    The row itself is already durable (the metering-loss fix); this sweep
    closes it with an honest error marker so it is not left in-flight forever
    and is excluded from active holds/status checks. Cost stays zero because
    the provider's final usage was never committed.
    """
    from sqlalchemy import update

    from .models import LLMUsageEvent

    cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=max(1, int(max_age_seconds))
    )
    try:
        async with _get_session_factory()() as db:
            ids = (
                await db.execute(
                    select(LLMUsageEvent.id)
                    .where(
                        LLMUsageEvent.status == "pending",
                        LLMUsageEvent.created_at <= cutoff,
                    )
                    .order_by(LLMUsageEvent.created_at.asc())
                    .limit(max(1, int(limit)))
                )
            ).scalars().all()
            if not ids:
                return 0
            await db.execute(
                update(LLMUsageEvent)
                .where(
                    LLMUsageEvent.id.in_(ids),
                    LLMUsageEvent.status == "pending",
                )
                .values(
                    status="error",
                    error="process exited before usage was finalized (abandoned)",
                    latency_ms=0,
                )
            )
            await db.commit()
        logger.warning(
            "Usage reaper abandoned %d stale pending event(s) older than %ss",
            len(ids), max_age_seconds,
        )
        return len(ids)
    except Exception as e:  # noqa: BLE001 - reaper must keep running
        logger.error("Usage stale-event sweep failed: %s", e)
        return 0


def _provider_from_model(model_id: str | None) -> str:
    if model_id and ":" in model_id:
        return model_id.split(":", 1)[0]
    return "unknown"


async def get_tenant_summary(
    db, tenant_id: str, days: int = 30, *, include_engineering: bool = False
) -> dict:
    """Owner-friendly AI counters, plus engineering breakdown for Sayvors staff.

    Only successful (`ok`) LLM events count as AI calls: failed/error retries
    add rows with zero tokens and previously made the call counter climb while
    tokens stayed flat. Credit used comes from the settled billing ledger, so
    it agrees with the Billing page.
    """
    from ..billing.models import BillingEvent
    from ..channels.models import Channel, ReviewReply
    from ..analytics.models import ReviewInsight
    from .models import LLMUsageEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    ok_status = or_(LLMUsageEvent.status == "ok", LLMUsageEvent.status.is_(None))
    base = [
        LLMUsageEvent.tenant_id == tenant_id,
        LLMUsageEvent.created_at >= since,
        LLMUsageEvent.created_at <= datetime.now(timezone.utc),
        ok_status,
        _non_voice(),
    ]

    totals = (await db.execute(
        select(func.count().label("calls"),
               func.coalesce(func.sum(LLMUsageEvent.prompt_tokens), 0).label("prompt"),
               func.coalesce(func.sum(LLMUsageEvent.completion_tokens), 0).label("completion"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"))
        .select_from(LLMUsageEvent).where(*base)
    )).one()

    by_model = (await db.execute(
        select(LLMUsageEvent.model_id, LLMUsageEvent.api_model,
               func.count().label("calls"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(LLMUsageEvent.model_id, LLMUsageEvent.api_model)
        .order_by(func.sum(LLMUsageEvent.total_tokens).desc())
    )).all()

    by_purpose = (await db.execute(
        select(LLMUsageEvent.purpose,
               func.count().label("calls"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(LLMUsageEvent.purpose)
        .order_by(func.sum(LLMUsageEvent.total_tokens).desc())
    )).all()

    daily = (await db.execute(
        select(func.date(LLMUsageEvent.created_at).label("day"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"),
               func.coalesce(func.sum(LLMUsageEvent.prompt_tokens), 0).label("prompt"),
               func.coalesce(func.sum(LLMUsageEvent.completion_tokens), 0).label("completion"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"),
               func.count().label("calls"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(func.date(LLMUsageEvent.created_at))
        .order_by("day")
    )).all()

    channel_ids = (
        await db.execute(select(Channel.id).where(Channel.user_id == tenant_id))
    ).scalars().all()
    replies_drafted = (
        await db.execute(
            select(func.count(ReviewReply.id)).where(
                ReviewReply.channel_id.in_(channel_ids),
                ReviewReply.created_at >= since,
                ReviewReply.status != "rejected",
            )
        )
    ).scalar() if channel_ids else 0
    reviews_analysed = (
        await db.execute(
            select(func.count(ReviewInsight.id)).where(
                ReviewInsight.user_id == tenant_id,
                ReviewInsight.enrichment_status == "done",
                ReviewInsight.created_at >= since,
            )
        )
    ).scalar() or 0
    used_micro = (
        await db.execute(
            select(func.coalesce(func.sum(BillingEvent.amount_micro_usd), 0)).where(
                BillingEvent.tenant_id == tenant_id,
                BillingEvent.kind == "ai_usage",
                BillingEvent.status == "settled",
                BillingEvent.created_at >= since,
            )
        )
    ).scalar() or 0
    engineering = None
    if include_engineering:
        engineering = {
            "by_model": [
                {"model": m.model_id or m.api_model, "api_model": m.api_model,
                 "calls": m.calls, "total_tokens": int(m.total),
                 "avg_latency_ms": int(m.avg_ms)}
                for m in by_model
            ],
            "by_purpose": [
                {"purpose": p.purpose or "unknown", "calls": p.calls,
                 "total_tokens": int(p.total)}
                for p in by_purpose
            ],
        }
    return {
        "days": days,
        "totals": {"calls": totals.calls,
                   "prompt_tokens": int(totals.prompt),
                   "completion_tokens": int(totals.completion),
                   "total_tokens": int(totals.total),
                   "avg_latency_ms": int(totals.avg_ms)},
        "owner": {
            "replies_drafted": int(replies_drafted or 0),
            "reviews_analysed": int(reviews_analysed or 0),
            "credit_used_cents": int(-int(used_micro) // 10000),
        },
        "engineering": engineering,
        "daily": [{"day": str(d.day), "total_tokens": int(d.total),
                   "prompt_tokens": int(d.prompt), "completion_tokens": int(d.completion),
                   "avg_latency_ms": int(d.avg_ms), "calls": d.calls}
                  for d in daily],
    }


async def get_admin_overview(db, days: int = 30, limit: int = 50) -> dict:
    """Global totals + per-tenant + per-model tables for the admin dashboard."""
    from ..users.models import User
    from .models import LLMUsageEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = [LLMUsageEvent.created_at >= since, _non_voice()]

    totals = (await db.execute(
        select(func.count().label("calls"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"),
               func.count(func.distinct(LLMUsageEvent.tenant_id)).label("tenants"))
        .select_from(LLMUsageEvent).where(*base)
    )).one()

    per_tenant = (await db.execute(
        select(LLMUsageEvent.tenant_id,
               func.count().label("calls"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"),
               func.max(LLMUsageEvent.created_at).label("last_seen"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(LLMUsageEvent.tenant_id)
        .order_by(func.sum(LLMUsageEvent.total_tokens).desc())
        .limit(limit)
    )).all()

    emails: dict[str, str] = {}
    tenant_ids = [t.tenant_id for t in per_tenant if t.tenant_id]
    if tenant_ids:
        rows = (await db.execute(
            select(User.id, User.email).where(User.id.in_(tenant_ids))
        )).all()
        emails = {str(uid): email for uid, email in rows}

    per_model = (await db.execute(
        select(LLMUsageEvent.model_id, LLMUsageEvent.api_model,
               func.count().label("calls"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(LLMUsageEvent.model_id, LLMUsageEvent.api_model)
        .order_by(func.sum(LLMUsageEvent.total_tokens).desc())
        .limit(50)
    )).all()

    daily = (await db.execute(
        select(func.date(LLMUsageEvent.created_at).label("day"),
               func.coalesce(func.sum(LLMUsageEvent.total_tokens), 0).label("total"),
               func.count().label("calls"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(func.date(LLMUsageEvent.created_at))
        .order_by("day")
    )).all()

    return {
        "days": days,
        "totals": {"calls": totals.calls, "total_tokens": int(totals.total),
                   "active_tenants": totals.tenants},
        "per_tenant": [{"tenant_id": t.tenant_id,
                        "email": emails.get(t.tenant_id or "", "—"),
                        "calls": t.calls, "total_tokens": int(t.total),
                        "avg_latency_ms": int(t.avg_ms),
                        "last_seen": t.last_seen.isoformat() if t.last_seen else None}
                       for t in per_tenant],
        "per_model": [{"model": m.model_id or m.api_model, "api_model": m.api_model,
                       "calls": m.calls, "total_tokens": int(m.total)} for m in per_model],
        "daily": [{"day": str(d.day), "total_tokens": int(d.total), "calls": d.calls}
                  for d in daily],
    }


async def record_voice_event(
    tenant_id: str | None,
    provider: str,
    model_id: str,
    api_model: str,
    chars: int = 0,
    latency_ms: int = 0,
    status: str = "ok",
    error: str | None = None,
    *,
    purpose: str = _VOICE_TTS_PURPOSE,
    cost_cents: int = 0,
    cost_micro_usd: int | None = None,
    ledger_id: str | None = None,
    idempotency_key: str | None = None,
    existing_id: str | None = None,
    provider_cost_micro_usd: int | None = None,
    infrastructure_cost_micro_usd: int | None = None,
    delivery_cost_micro_usd: int | None = None,
    charge_micro_usd: int | None = None,
    credits_micro: int | None = None,
    margin_bp: int | None = None,
    sc_per_usd: int | None = None,
) -> bool:
    """Persist/update one voice event (TTS characters or ASR milliseconds).

    ``chars`` is the metered quantity: characters spoken for ``voice.tts`` or
    audio duration in milliseconds for ``voice.asr``. It lands in
    completion/total so the existing per-engine bars work, while token
    overviews exclude the ``voice.*`` purpose prefix.

    Production TTS/ASR passes the explicit pricing snapshot from
    ``pricing.voice_cost_fields`` plus the exact micro-USD charge; ``existing_id``
    finalizes a row pre-created by :func:`start_usage_event` (crash-safe).
    """
    from ..billing import pricing
    from ..billing.units import cents_to_micro, micro_to_cents_ceil

    quantity = max(0, int(chars or 0))
    billable = status in ("ok", "cancelled")
    if billable and provider_cost_micro_usd is None:
        retail_micro = (
            int(cost_micro_usd)
            if cost_micro_usd is not None
            else cents_to_micro(cost_cents)
        )
        derived = pricing.voice_cost_fields(
            retail_charge_micro_usd=retail_micro,
            provider_cost_micro_usd=0,
        )
        provider_cost_micro_usd = derived["provider_cost_micro_usd"]
        infrastructure_cost_micro_usd = derived["infrastructure_cost_micro_usd"]
        delivery_cost_micro_usd = derived["delivery_cost_micro_usd"]
        charge_micro_usd = derived["charge_micro_usd"]
        credits_micro = derived["credits_micro"]
        margin_bp = derived["margin_bp"]
        sc_per_usd = derived["sc_per_usd"]
    zero_micro = 0
    event_id = (
        existing_id
        or _event_id(tenant_id, idempotency_key)
        or str(uuid.uuid4())
    )
    if billable:
        if cost_micro_usd is not None:
            recorded_cost_cents = micro_to_cents_ceil(max(0, int(cost_micro_usd)))
        elif cost_cents:
            recorded_cost_cents = max(0, int(cost_cents))
        elif charge_micro_usd:
            recorded_cost_cents = micro_to_cents_ceil(max(0, int(charge_micro_usd)))
        else:
            recorded_cost_cents = 0
    else:
        recorded_cost_cents = 0
    fields = {
        "id": event_id,
        "tenant_id": tenant_id,
        "provider": provider or "unknown",
        "model_id": model_id,
        "api_model": api_model or "",
        "purpose": purpose,
        "channel_id": None,
        "prompt_tokens": 0,
        "completion_tokens": quantity,
        "total_tokens": quantity,
        "latency_ms": max(0, int(latency_ms or 0)),
        "status": status,
        "error": (error or "")[:300] or None,
        "cost_cents": recorded_cost_cents if billable else 0,
        "provider_cost_micro_usd": (
            max(0, int(provider_cost_micro_usd or 0)) if billable else zero_micro
        ),
        "infrastructure_cost_micro_usd": (
            max(0, int(infrastructure_cost_micro_usd or 0))
            if billable else zero_micro
        ),
        "delivery_cost_micro_usd": (
            max(0, int(delivery_cost_micro_usd or 0)) if billable else zero_micro
        ),
        "charge_micro_usd": (
            max(0, int(charge_micro_usd or 0)) if billable else zero_micro
        ),
        "credits_micro": max(0, int(credits_micro or 0)) if billable else zero_micro,
        "margin_bp": pricing.margin_bp() if margin_bp is None else int(margin_bp),
        "sc_per_usd": pricing.sc_per_usd() if sc_per_usd is None else int(sc_per_usd),
        "pricing_version": _PRICING_VERSION,
        "ledger_id": ledger_id,
    }
    return await _write_usage_event(fields, existing_id=existing_id)


async def get_voice_overview(db, days: int = 30) -> dict:
    """Voice metering for the admin dashboard.

    ``totals`` / ``per_engine`` / ``daily`` describe TTS syntheses
    (``voice.tts``); the ``asr`` block describes hosted/local transcription
    (``voice.asr``) with duration in milliseconds so the two unit systems are
    never mixed in one sum.
    """
    from .models import LLMUsageEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = [LLMUsageEvent.created_at >= since,
            LLMUsageEvent.purpose == _VOICE_TTS_PURPOSE]
    ok = LLMUsageEvent.status == "ok"

    totals = (await db.execute(
        select(func.count().label("calls"),
               func.coalesce(func.sum(case((ok, 1), else_=0)), 0).label("notes"),
               func.coalesce(func.sum(case((ok, LLMUsageEvent.total_tokens), else_=0)), 0).label("chars"),
               func.coalesce(func.sum(case((~ok, 1), else_=0)), 0).label("failed"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"),
               func.count(func.distinct(LLMUsageEvent.model_id)).label("engines"))
        .select_from(LLMUsageEvent).where(*base)
    )).one()

    per_engine = (await db.execute(
        select(LLMUsageEvent.model_id, LLMUsageEvent.api_model, LLMUsageEvent.provider,
               func.count().label("calls"),
               func.coalesce(func.sum(case((ok, 1), else_=0)), 0).label("notes"),
               func.coalesce(func.sum(case((ok, LLMUsageEvent.total_tokens), else_=0)), 0).label("chars"),
               func.coalesce(func.sum(case((~ok, 1), else_=0)), 0).label("failures"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(LLMUsageEvent.model_id, LLMUsageEvent.api_model, LLMUsageEvent.provider)
        .order_by(func.sum(case((ok, 1), else_=0)).desc())
    )).all()

    daily = (await db.execute(
        select(func.date(LLMUsageEvent.created_at).label("day"),
               func.coalesce(func.sum(case((ok, 1), else_=0)), 0).label("notes"),
               func.coalesce(func.sum(case((ok, LLMUsageEvent.total_tokens), else_=0)), 0).label("chars"))
        .select_from(LLMUsageEvent).where(*base)
        .group_by(func.date(LLMUsageEvent.created_at))
        .order_by("day")
    )).all()

    asr_base = [LLMUsageEvent.created_at >= since,
                LLMUsageEvent.purpose == _VOICE_ASR_PURPOSE]
    asr_ok = LLMUsageEvent.status == "ok"
    asr_totals = (await db.execute(
        select(func.count().label("calls"),
               func.coalesce(func.sum(case((asr_ok, 1), else_=0)), 0).label("transcriptions"),
               func.coalesce(func.sum(case((asr_ok, LLMUsageEvent.total_tokens), else_=0)), 0).label("duration_ms"),
               func.coalesce(func.sum(case((~asr_ok, 1), else_=0)), 0).label("failed"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"))
        .select_from(LLMUsageEvent).where(*asr_base)
    )).one()
    asr_per_engine = (await db.execute(
        select(LLMUsageEvent.model_id, LLMUsageEvent.api_model, LLMUsageEvent.provider,
               func.count().label("calls"),
               func.coalesce(func.sum(case((asr_ok, LLMUsageEvent.total_tokens), else_=0)), 0).label("duration_ms"),
               func.coalesce(func.sum(case((~asr_ok, 1), else_=0)), 0).label("failures"),
               func.coalesce(func.avg(LLMUsageEvent.latency_ms), 0).label("avg_ms"))
        .select_from(LLMUsageEvent).where(*asr_base)
        .group_by(LLMUsageEvent.model_id, LLMUsageEvent.api_model, LLMUsageEvent.provider)
        .order_by(func.count().desc())
    )).all()

    return {
        "days": days,
        "totals": {"notes": int(totals.notes), "calls": totals.calls,
                   "failed": int(totals.failed), "chars": int(totals.chars),
                   "avg_latency_ms": int(totals.avg_ms),
                   "active_engines": int(totals.engines)},
        "per_engine": [{"engine": e.model_id or "voice:unknown",
                        "provider": e.provider or "",
                        "api_model": e.api_model or "",
                        "notes": int(e.notes), "calls": e.calls,
                        "chars": int(e.chars), "failures": int(e.failures),
                        "avg_latency_ms": int(e.avg_ms)} for e in per_engine],
        "daily": [{"day": str(d.day), "notes": int(d.notes), "chars": int(d.chars)}
                  for d in daily],
        "asr": {
            "totals": {
                "calls": asr_totals.calls,
                "transcriptions": int(asr_totals.transcriptions),
                "duration_ms": int(asr_totals.duration_ms),
                "failed": int(asr_totals.failed),
                "avg_latency_ms": int(asr_totals.avg_ms),
            },
            "per_engine": [
                {"engine": e.model_id or "asr:unknown",
                 "provider": e.provider or "",
                 "api_model": e.api_model or "",
                 "calls": e.calls,
                 "duration_ms": int(e.duration_ms),
                 "failures": int(e.failures),
                 "avg_latency_ms": int(e.avg_ms)}
                for e in asr_per_engine
            ],
        },
    }
