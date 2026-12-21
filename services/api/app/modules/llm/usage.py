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


async def _write_usage_event(fields: dict) -> bool:
    """Persist one usage event with bounded retry. Never raises."""
    last_error: Exception | None = None
    for attempt in range(1, USAGE_WRITE_ATTEMPTS + 1):
        try:
            await _insert_usage_fields(fields)
            return True
        except Exception as e:  # noqa: BLE001 - metering must never break the reply
            last_error = e
            if attempt < USAGE_WRITE_ATTEMPTS:
                logger.warning(
                    "Usage event write failed attempt %d/%d tenant=%s model=%s "
                    "purpose=%s: %s",
                    attempt, USAGE_WRITE_ATTEMPTS,
                    fields.get("tenant_id"), fields.get("model_id"),
                    fields.get("purpose"), e,
                )
                await asyncio.sleep(
                    USAGE_WRITE_RETRY_DELAY_SECONDS * attempt
                )
    logger.error(
        "Usage event write failed permanently after %d attempts: tenant=%s "
        "provider=%s model=%s purpose=%s tokens=%s/%s cost_cents=%s "
        "ledger_id=%s error=%s",
        USAGE_WRITE_ATTEMPTS,
        fields.get("tenant_id"), fields.get("provider"),
        fields.get("model_id"), fields.get("purpose"),
        fields.get("prompt_tokens"), fields.get("completion_tokens"),
        fields.get("cost_cents"), fields.get("ledger_id"), last_error,
    )
    return False


def _llm_usage_fields(
    req,
    resp,
    latency_ms: int,
    status: str,
    error: str | None,
    cost_cents: int,
    ledger_id: str | None,
    pricing_kind: str | None,
) -> dict:
    from ..billing import pricing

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
        charge_micro = pricing.charge_micro_usd(delivery_micro)
    else:
        provider_micro = 0
        infra_micro = 0
        delivery_micro = 0
        charge_micro = 0
    recorded_cost_cents = (
        max(0, int(cost_cents or 0)) if status in ("ok", "cancelled") else 0
    )
    return {
        "id": str(uuid.uuid4()),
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
        "charge_micro_usd": charge_micro,
        "credits_micro": charge_micro * pricing.sc_per_usd(),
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
    ledger_id: str | None = None,
    pricing_kind: str | None = None,
) -> bool:
    """Persist one LLM/embedding usage event. Never raises.

    ``cost_cents`` and ``ledger_id`` link the metering row to the durable
    billing hold. The reaper uses that link to recover a charge when the
    process died after the provider returned but before ``settle`` ran.
    ``pricing_kind=EMBED_INPUT`` prices embedding tokens off the embedding
    rate card instead of chat token rates.
    """
    fields = _llm_usage_fields(
        req, resp, latency_ms, status, error,
        cost_cents, ledger_id, pricing_kind,
    )
    return await _write_usage_event(fields)


def _provider_from_model(model_id: str | None) -> str:
    if model_id and ":" in model_id:
        return model_id.split(":", 1)[0]
    return "unknown"


async def get_tenant_summary(db, tenant_id: str, days: int = 30) -> dict:
    """Totals + per-model + per-purpose + daily series for one tenant."""
    from .models import LLMUsageEvent

    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = [LLMUsageEvent.tenant_id == tenant_id, LLMUsageEvent.created_at >= since,
            _non_voice()]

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

    return {
        "days": days,
        "totals": {"calls": totals.calls,
                   "prompt_tokens": int(totals.prompt),
                   "completion_tokens": int(totals.completion),
                   "total_tokens": int(totals.total),
                   "avg_latency_ms": int(totals.avg_ms)},
        "by_model": [{"model": m.model_id or m.api_model, "api_model": m.api_model,
                      "calls": m.calls, "total_tokens": int(m.total),
                      "avg_latency_ms": int(m.avg_ms)} for m in by_model],
        "by_purpose": [{"purpose": p.purpose or "unknown", "calls": p.calls,
                        "total_tokens": int(p.total)} for p in by_purpose],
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
    ledger_id: str | None = None,
    idempotency_key: str | None = None,
    provider_cost_micro_usd: int | None = None,
    infrastructure_cost_micro_usd: int | None = None,
    delivery_cost_micro_usd: int | None = None,
    charge_micro_usd: int | None = None,
    credits_micro: int | None = None,
    margin_bp: int | None = None,
    sc_per_usd: int | None = None,
) -> bool:
    """Persist one voice event (TTS characters or ASR milliseconds).

    ``chars`` is the metered quantity: characters spoken for ``voice.tts`` or
    audio duration in milliseconds for ``voice.asr``. It lands in
    completion/total so the existing per-engine bars work, while token
    overviews exclude the ``voice.*`` purpose prefix.

    Cost fields are derived from the retail charge unless the caller passes
    the explicit voice pricing snapshot (``pricing.voice_cost_fields``).
    """
    from ..billing import pricing

    quantity = max(0, int(chars or 0))
    billable = status in ("ok", "cancelled")
    if billable and provider_cost_micro_usd is None:
        derived = pricing.voice_cost_fields(max(0, int(cost_cents or 0)))
        provider_cost_micro_usd = derived["provider_cost_micro_usd"]
        infrastructure_cost_micro_usd = derived["infrastructure_cost_micro_usd"]
        delivery_cost_micro_usd = derived["delivery_cost_micro_usd"]
        charge_micro_usd = derived["charge_micro_usd"]
        credits_micro = derived["credits_micro"]
        margin_bp = derived["margin_bp"]
        sc_per_usd = derived["sc_per_usd"]
    zero_micro = 0
    event_id = _event_id(tenant_id, idempotency_key) or str(uuid.uuid4())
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
        "cost_cents": max(0, int(cost_cents or 0)) if billable else 0,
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
    return await _write_usage_event(fields)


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
