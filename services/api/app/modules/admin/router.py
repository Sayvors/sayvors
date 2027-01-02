"""Platform admin API — separate password, no user record.

POST   /api/v1/admin/login   exchange the admin password for a short token
GET    /api/v1/admin/me      session check (also proves the gate works)
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db, require_admin, require_superadmin
from ...core.upstream_errors import upstream_http_error
from ...security import create_admin_token, hash_password, verify_password
from ..auth.rate_limit import rate_limit
from ..auth.router import get_client_ip
from ..benchmark import scraper as benchmark_scraper
from ..benchmark import service as benchmark_service
# SubscriptionOut is needed at import time by the `/tenants/special` decorator,
# which must be declared before `/tenants/{user_id}` or FastAPI shadows it.
from ..billing.schemas import SubscriptionOut, TenantFeaturesIn
from ..email.schemas import CampaignCreateIn, CampaignPreviewIn
from . import service as admin_service
from . import stats as admin_service_stats
from .schemas import (
    AdminHealth,
    AdminOverview,
    AdminOverviewStats,
    AdminTenantDetail,
    AdminTenantList,
    AdminUsageOverview,
    AdminVoiceUsageOverview,
    EmailRequeueRequest,
    LiveStats,
    LlmModelCreate,
    LlmModelStatus,
    LlmModelTestResult,
    LlmModelUpdate,
    LlmProviderStatus,
    LlmProviderUpdate,
    LlmTestResult,
    MetaReplayRequest,
    OverviewLast24h,
    OverviewTotals,
    OverviewWindowDelta,
    PlatformStats,
    RemoteModel,
    SavedModel,
)

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _stored_key_works(row) -> bool:
    """True only when the stored ciphertext decrypts with the current key.

    The admin views mirror the database, not the boot-time overlay: a process
    that failed to load its overlay must still show the keys an operator
    saved.
    """
    if row is None or not row.key_encrypted:
        return False
    try:
        from ...core.crypto import decrypt_secret

        return bool(decrypt_secret(row.key_encrypted))
    except Exception:
        return False


def _secret_ok(value: str) -> bool:
    """True when a value is present and is not an obvious placeholder."""
    v = (value or "").strip()
    if not v:
        return False
    low = v.lower()
    return not any(tok in low for tok in (
        "change-me", "changeme", "your-", "replace", "xxx", "<", "placeholder"
    ))


# A verification older than this that is still waiting is an ops signal: the
# merchant may have abandoned the flow or Google may be stuck. The reminder
# worker already nudges weekly, so this threshold matches its cadence.
STALE_VERIFICATION_DAYS = 7

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class AdminLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class AdminLoginResponse(BaseModel):
    """No token in the body: the session lives in an httpOnly cookie so
    XSS cannot read it. The frontend only needs the TTL for its countdown."""

    expires_in_minutes: int


_ADMIN_FAIL_PREFIX = "admin-login:failures:"


async def _register_admin_failure(ip: str) -> int:
    """Increment the failure counter for THIS source; returns the new count.

    Keyed per source IP, not globally: a global counter meant anyone could
    lock every operator out of the admin plane by failing logins a few times
    (2026-12-08 audit). A distributed attacker rotating addresses is bounded
    by the per-IP rate limit above instead of by a self-harm switch.
    Window: 15 minutes.
    """
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        key = f"{_ADMIN_FAIL_PREFIX}{ip}"
        count = await redis.incr(key)
        await redis.expire(key, 900)
        return int(count)
    except Exception:
        return 0


async def _admin_locked_out(ip: str) -> bool:
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        count = int(await redis.get(f"{_ADMIN_FAIL_PREFIX}{ip}") or 0)
        return count >= settings.ADMIN_MAX_CONSECUTIVE_FAILURES
    except Exception:
        return False


async def _has_any_operator(db: AsyncSession | None = None) -> bool:
    """Whether any operator account exists.

    Uses the request session when one is available, so the admin endpoints
    honour the app's dependency injection (and the test overrides) instead of
    opening a second, unrelated connection.
    """
    try:
        from sqlalchemy import func, select

        from .models import PlatformOperator

        if db is None:
            from ...database import async_session

            async with async_session() as session:
                count = (
                    await session.execute(select(func.count()).select_from(PlatformOperator))
                ).scalar() or 0
                return count > 0
        count = (
            await db.execute(select(func.count()).select_from(PlatformOperator))
        ).scalar() or 0
        return count > 0
    except Exception:
        return False


@router.post("/login", response_model=AdminLoginResponse)
async def admin_login(
    body: AdminLoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from .models import PlatformOperator, AdminAuditLog

    ip = get_client_ip(request)
    # If no operators exist and no legacy password is configured, admin is
    # not set up at all.
    if not (await _has_any_operator(db)) and not settings.ADMIN_PASSWORD_HASH:
        raise HTTPException(status_code=503, detail="Admin access is not configured.")
    if not settings.TESTING:
        if not await rate_limit(f"admin-login:{ip}", 5, 300):
            raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    if await _admin_locked_out(ip):
        logger.error("Admin login locked out for this source (repeated failures), ip=%s", ip)
        raise HTTPException(status_code=429, detail="Admin access temporarily locked. Try again later.")

    row = (
        await db.execute(
            select(PlatformOperator).where(PlatformOperator.username == body.username)
        )
    ).scalar_one_or_none()

    # Backward-compat bootstrap: if no operators exist yet, fall back to the
    # legacy shared password (username "admin").
    if row is None and not (await _has_any_operator(db)) and settings.ADMIN_PASSWORD_HASH and body.username == "admin":
        if verify_password(body.password, settings.ADMIN_PASSWORD_HASH):
            import uuid as _uuid

            row = PlatformOperator(
                id=str(_uuid.uuid4()),
                username="admin",
                password_hash=settings.ADMIN_PASSWORD_HASH,
                role="superadmin",
                is_active=True,
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            logger.warning("Bootstrapped legacy 'admin' operator from ADMIN_PASSWORD_HASH.")

    if row is None or not row.is_active:
        failures = await _register_admin_failure(ip)
        logger.warning("Failed admin login (unknown/inactive operator) from %s (source failures=%d)", ip, failures)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong credentials.")
    now = datetime.now(timezone.utc)
    locked_until = row.locked_until
    if locked_until is not None:
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        if locked_until > now:
            raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Account is locked. Try again later.")
    if not verify_password(body.password, row.password_hash):
        r = await db.get(PlatformOperator, row.id)
        if r is not None:
            r.failed_login_count = (r.failed_login_count or 0) + 1
            if r.failed_login_count >= settings.ADMIN_MAX_CONSECUTIVE_FAILURES:
                r.locked_until = now + timedelta(minutes=15)
            await db.commit()
        failures = await _register_admin_failure(ip)
        logger.warning("Failed admin login for operator %s from %s (source failures=%d)", body.username, ip, failures)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong credentials.")

    r = await db.get(PlatformOperator, row.id)
    if r is not None:
        r.failed_login_count = 0
        r.locked_until = None
        r.last_login_at = now
        await db.commit()

    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        await redis.delete(_ADMIN_FAIL_KEY)
    except Exception:
        pass
    token = create_admin_token(subject=row.id)
    secure = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "") == "https"
    )
    response.set_cookie(
        settings.ADMIN_COOKIE_NAME,
        token,
        max_age=settings.ADMIN_SESSION_MINUTES * 60,
        httponly=True,
        samesite="strict",
        secure=secure,
        path="/api/v1/admin",
    )
    try:
        db.add(AdminAuditLog(
            operator_id=row.id,
            operator_username=row.username,
            action="login",
            method="POST",
            path="/api/v1/admin/login",
            status_code=200,
            ip=ip,
            user_agent=request.headers.get("user-agent"),
        ))
        await db.commit()
    except Exception as e:
        logger.warning("Audit log write failed: %s", e)
        await db.rollback()
    return AdminLoginResponse(expires_in_minutes=settings.ADMIN_SESSION_MINUTES)


@router.post("/logout")
async def admin_logout(
    request: Request,
    response: Response,
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
):
    """Revoke the admin session: blacklist the token (Bearer or cookie) and
    clear the cookie. Fails open on decode errors — cookie is cleared anyway."""
    import time

    token = credentials.credentials if credentials else request.cookies.get(settings.ADMIN_COOKIE_NAME, "")
    if token:
        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
            jti = payload.get("jti", "")
            if jti:
                from ..auth.rate_limit import blacklist_token

                ttl = int(payload.get("exp", 0) - time.time()) or settings.ADMIN_SESSION_MINUTES * 60
                await blacklist_token(jti, max(ttl, 60))
        except Exception:
            pass
    response.delete_cookie(settings.ADMIN_COOKIE_NAME, path="/api/v1/admin")
    return {"ok": True}


async def admin_rate_limit(request: Request):
    if settings.TESTING:
        return
    ip = get_client_ip(request)
    if not await rate_limit(f"admin:{ip}:{request.url.path}", 10000, 60):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")


@router.get("/me")
async def admin_me(_admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit)):
    return {"admin": True}


class BenchmarkConfigIn(BaseModel):
    """Partial update of the scheduled benchmark scrape.

    Every field is optional so the admin UI can save one control without
    re-sending the rest. Bounds live in `benchmark.service.update_config`, which
    also rejects unknown keys.
    """

    refresh_hours: int | None = Field(default=None, ge=1, le=168)
    retention_days: int | None = Field(default=None, ge=7, le=3650)
    max_saved_places: int | None = Field(default=None, ge=1, le=500)
    place_cache_enabled: bool | None = None
    # The comparison window. The tenant page has no range selector: one admin
    # value decides the period for every column, on both sides.
    review_window_days: Literal[30, 60, 90, 365] | None = None
    # Retired full-history controls: still accepted so older admin clients do
    # not break, but they no longer widen the window.
    review_history_mode: Literal["recent", "full"] | None = None
    max_reviews_per_place: int | None = Field(default=None, ge=10, le=20000)
    full_history_batch: int | None = Field(default=None, ge=1, le=10)
    # Shared provider cache: one fetch per place for every tenant that saved it.
    shared_place_cache_enabled: bool | None = None
    manual_refresh_guard_seconds: int | None = Field(default=None, ge=15, le=3600)


class PlatformConfigIn(BaseModel):
    """Admin-set platform AI config. The model id is never exposed to tenants."""

    banner_vision_model: str | None = Field(default=None, max_length=160)
    banner_decision_model: str | None = Field(default=None, max_length=160)


@router.get("/config/ai")
async def admin_ai_config(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """The admin-configured AI/vision settings (banner photo check)."""
    row = await admin_service.get_platform_config(db)
    return {
        "banner_vision_model": row.banner_vision_model,
        "banner_decision_model": row.banner_decision_model,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.put("/config/ai")
async def admin_update_ai_config(
    body: PlatformConfigIn,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Set the models used by the banner/promotion photo check."""
    row = await admin_service.update_platform_config(
        db,
        banner_vision_model=body.banner_vision_model,
        banner_decision_model=body.banner_decision_model,
    )
    return {
        "banner_vision_model": row.banner_vision_model,
        "banner_decision_model": row.banner_decision_model,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class SubscriptionConfigIn(BaseModel):
    subscription_grace_days: int = Field(..., ge=0, le=90)


@router.get("/config/subscription")
async def admin_subscription_config(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Admin-owned subscription policy (grace days after a term ends)."""
    row = await admin_service.get_platform_config(db)
    return {
        "subscription_grace_days": int(row.subscription_grace_days),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.put("/config/subscription")
async def admin_update_subscription_config(
    body: SubscriptionConfigIn,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    row = await admin_service.update_platform_config(
        db, subscription_grace_days=body.subscription_grace_days
    )
    return {
        "subscription_grace_days": int(row.subscription_grace_days),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/benchmark/config")
async def admin_benchmark_config(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Current scrape cadence, history retention and scraper switch."""
    row = await benchmark_service.get_config(db)
    return {
        **benchmark_service.serialize_config(row),
        "capacity_warning": benchmark_scraper.capacity_warning(row),
    }


@router.put("/benchmark/config")
async def admin_update_benchmark_config(
    body: BenchmarkConfigIn,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Change the scrape cadence or retention. Applies on the next worker tick."""
    try:
        row = await benchmark_service.update_config(
            db, **body.model_dump(exclude_unset=True)
        )
    except benchmark_service.BenchError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        **benchmark_service.serialize_config(row),
        "capacity_warning": benchmark_scraper.capacity_warning(row),
    }


@router.get("/overview", response_model=AdminOverview)
async def admin_overview(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    return AdminOverview(**await admin_service.get_overview(db))


@router.get("/overview/stats", response_model=AdminOverviewStats)
async def admin_overview_stats(
    window: str = Query("30d", pattern="^(24h|7d|30d|90d|1y)$"),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    return AdminOverviewStats(**await admin_service_stats.get_stats(db, window))


@router.get("/overview/stats/live", response_model=LiveStats)
async def admin_overview_stats_live(
    minutes: int = Query(30, ge=15, le=120),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    return LiveStats(**await admin_service_stats.get_live_stats(db, minutes))


@router.get("/tenants", response_model=AdminTenantList)
async def admin_tenants(
    search: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    items, total = await admin_service.list_tenants(db, search, limit, offset)
    return AdminTenantList(items=items, total=total)


class BillingRequestDecision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class FinancePatchIn(BaseModel):
    status: str | None = Field(default=None, pattern="^(unpaid|paid|partial)$")
    collected_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    adjustments: dict | None = None
    note: str | None = Field(default=None, max_length=1000)


@router.get("/requests")
async def admin_billing_requests(
    status: str | None = Query(None, pattern="^(pending|approved|rejected)$"),
    limit: int = Query(100, ge=1, le=500),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Top-up / plan requests waiting for an operator decision."""
    from ..billing.requests import list_all, serialize

    rows = await list_all(db, status, limit)
    return {"items": [serialize(request, email) for request, email in rows]}


@router.post("/requests/{request_id}/approve")
async def admin_approve_billing_request(
    request_id: str,
    body: BillingRequestDecision,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Apply the purchase and record the decision."""
    from ..billing.requests import RequestError, decide_request, serialize

    try:
        request = await decide_request(
            db,
            request_id,
            approve=True,
            operator=_admin.get("username") if isinstance(_admin, dict) else None,
            note=body.note,
        )
    except RequestError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return serialize(request)


@router.post("/requests/{request_id}/reject")
async def admin_reject_billing_request(
    request_id: str,
    body: BillingRequestDecision,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from ..billing.requests import RequestError, decide_request, serialize

    try:
        request = await decide_request(
            db,
            request_id,
            approve=False,
            operator=_admin.get("username") if isinstance(_admin, dict) else None,
            note=body.note,
        )
    except RequestError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return serialize(request)


# ---------------------------------------------------------------------------
# Enterprise request notification recipients
# ---------------------------------------------------------------------------

class EnterpriseRecipientIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class EnterpriseRecipientOut(BaseModel):
    id: str
    email: str
    created_by: str | None = None
    created_at: datetime | None = None


class EnterpriseRecipientListOut(BaseModel):
    items: list[EnterpriseRecipientOut]
    max_recipients: int


@router.get("/billing/enterprise-recipients", response_model=EnterpriseRecipientListOut)
async def admin_enterprise_recipients(
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Who is emailed when a tenant requests the Enterprise plan."""
    from .enterprise_recipients import (
        MAX_RECIPIENTS,
        list_recipients,
        serialize_recipient,
    )

    rows = await list_recipients(db)
    return {
        "items": [serialize_recipient(row) for row in rows],
        "max_recipients": MAX_RECIPIENTS,
    }


@router.post(
    "/billing/enterprise-recipients",
    response_model=EnterpriseRecipientOut,
    status_code=201,
)
async def admin_add_enterprise_recipient(
    body: EnterpriseRecipientIn,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Add one address to the sales notification list."""
    from .enterprise_recipients import (
        RecipientError,
        add_recipient,
        serialize_recipient,
    )

    try:
        row = await add_recipient(
            db, email=body.email, operator=_admin.get("username")
        )
    except RecipientError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return serialize_recipient(row)


@router.delete("/billing/enterprise-recipients/{recipient_id}", status_code=204)
async def admin_remove_enterprise_recipient(
    recipient_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Remove one address from the sales notification list."""
    from .enterprise_recipients import remove_recipient

    if not await remove_recipient(db, recipient_id):
        raise HTTPException(status_code=404, detail="Recipient not found.")
    return Response(status_code=204)


@router.get("/tenants/special", response_model=list[SubscriptionOut])
async def list_special_tenants(_admin=Depends(require_admin)):
    """Tenants with per-feature overrides — the admin "Special list".

    A tenant lands here the moment any key differs from its plan, and leaves
    when the override is cleared back to {}. Email is joined in because this
    is the screen an operator uses to recognise *who* was customised.
    """
    from ...database import async_session
    from ..users.models import User

    async with async_session() as db:
        rows = (
            await db.execute(
                _select(TenantSubscription, User.email, Plan.slug, Plan.name)
                .join(User, User.id == TenantSubscription.tenant_id)
                .join(Plan, Plan.id == TenantSubscription.plan_id)
                .where(TenantSubscription.features_override != {})
                .order_by(User.email)
            )
        ).all()
        return [
            SubscriptionOut(
                id=sub.id, tenant_id=sub.tenant_id, plan_id=sub.plan_id,
                email=email, plan_slug=slug, plan_name=plan_name,
                status=sub.status, period_start=sub.period_start,
                period_end=sub.period_end,
                granted_by=sub.granted_by, granted_until=sub.granted_until,
                features_override=dict(sub.features_override or {}),
            )
            for sub, email, slug, plan_name in rows
        ]


@router.get("/mcp/usage")
async def admin_mcp_usage(
    days: int = Query(30, ge=1, le=90),
    tenant_limit: int = Query(50, ge=1, le=200),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Platform-wide MCP tool-call activity for operators."""
    from ..mcp_server.usage import platform_usage

    return await platform_usage(db, days=days, tenant_limit=tenant_limit)


@router.get("/tenants/{user_id}/usage")
async def admin_tenant_usage(
    user_id: str,
    days: int = Query(30, ge=1, le=365),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Tenant-scoped LLM usage: totals + by_model + daily — for the tenant detail page."""
    from ..llm.usage import get_tenant_summary
    from ..users.models import User

    # ensure tenant exists so we return 404 not empty shape for unknown ids
    if await db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return await get_tenant_summary(db, user_id, days)


@router.get("/tenants/{user_id}/delivery")
async def admin_tenant_delivery(
    user_id: str,
    days: int = Query(30, ge=1, le=365),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """What Meta confirmed vs what our database holds, per channel and day.

    Meta exposes no message-count API; the only provider-side data is the
    webhook events we ingested. This endpoint reports both sides so the admin
    can see delivery gaps instead of assuming the counts must match.
    """
    from ..users.models import User
    from .delivery import get_delivery_reconciliation

    if await db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return await get_delivery_reconciliation(db, user_id, days)


@router.get("/tenants/{user_id}", response_model=AdminTenantDetail)
async def admin_tenant_detail(
    user_id: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    detail = await admin_service.get_tenant(db, user_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return AdminTenantDetail(**detail)


class SuspendTenantRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


@router.post("/tenants/{user_id}/suspend", response_model=AdminTenantDetail)
async def admin_suspend_tenant(
    user_id: str,
    body: SuspendTenantRequest,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Block every member of the workspace without deleting anything.

    Suspension bumps the owner's token_version and revokes refresh tokens for
    the owner and every employee, so already-issued sessions die immediately.
    Per-request auth also checks the owner row, which covers tokens that were
    not revocable (Redis down).
    """
    from sqlalchemy import update as _update

    from ..auth.models import RefreshToken
    from ..users.models import User
    from ..users.status import DEFAULT_SUSPENSION_MESSAGE

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    if user.suspended_at is None:
        user.suspended_at = datetime.now(timezone.utc)
        user.suspension_reason = (body.reason or DEFAULT_SUSPENSION_MESSAGE)[:300]
        user.token_version = (user.token_version or 0) + 1
        member_ids = (
            await db.execute(select(User.id).where(User.tenant_id == user_id))
        ).scalars().all()
        await db.execute(
            _update(RefreshToken)
            .where(RefreshToken.user_id.in_([user_id, *member_ids]))
            .values(revoked=True)
        )
        await db.commit()
        try:
            from ..auth.rate_limit import delete_all_sessions

            await delete_all_sessions(user_id)
        except Exception as e:  # pragma: no cover - Redis is best effort here
            logger.warning("Suspend could not clear sessions for %s: %s", user_id[:8], e)
        logger.warning("Admin suspended tenant %s reason=%s", user_id, user.suspension_reason)

    detail = await admin_service.get_tenant(db, user_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return AdminTenantDetail(**detail)


@router.post("/tenants/{user_id}/reactivate", response_model=AdminTenantDetail)
async def admin_reactivate_tenant(
    user_id: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from ..users.models import User

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    if user.suspended_at is not None:
        user.suspended_at = None
        user.suspension_reason = None
        await db.commit()
        logger.warning("Admin reactivated tenant %s", user_id)
    detail = await admin_service.get_tenant(db, user_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return AdminTenantDetail(**detail)


@router.get("/tenants/{user_id}/export")
async def admin_export_tenant(
    user_id: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Download every tenant-scoped row as JSON, before a suspend/purge.

    Reads are not written to the audit log by the middleware, so the operator
    action is logged here explicitly: who exported which tenant and how many
    rows left the building.
    """
    from .tenant_ops import export_tenant

    try:
        bundle = await export_tenant(db, user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Tenant not found.") from None
    logger.warning(
        "Admin exported tenant %s rows=%s",
        user_id,
        sum(bundle.get("counts", {}).values()),
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return JSONResponse(
        content=bundle,
        headers={
            "Content-Disposition": f'attachment; filename="sayvors-tenant-{user_id}-{stamp}.json"'
        },
    )


class PurgeTenantRequest(BaseModel):
    # Typing the tenant's email makes an accidental click impossible.
    confirm: str = Field(..., min_length=1, max_length=255)


@router.post("/tenants/{user_id}/purge")
async def admin_purge_tenant(
    user_id: str,
    body: PurgeTenantRequest,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Permanently delete a workspace and all of its data.

    Requires the tenant email as confirmation. Export first — this has no
    undo.
    """
    from ..users.models import User
    from ..users.unverified_purge import (
        archive_account,
        mark_purge_failure,
        mark_purge_success,
    )
    from .tenant_ops import purge_tenant

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    if body.confirm.strip().lower() != (user.email or "").strip().lower():
        raise HTTPException(
            status_code=400,
            detail="Confirmation does not match the tenant email.",
        )
    # Leave the same admin-visible trace as the automatic unverified purge;
    # a manual purge must not be an untracked disappearance.
    await archive_account(
        db, user, reason="admin", actor=_admin.get("username")
    )
    try:
        result = await purge_tenant(db, user_id)
    except ValueError:
        await mark_purge_failure(db, user_id, "Tenant not found")
        raise HTTPException(status_code=404, detail="Tenant not found.") from None
    except Exception as e:
        await db.rollback()
        await mark_purge_failure(db, user_id, str(e))
        raise
    await mark_purge_success(db, user_id)
    logger.warning("Admin purged tenant %s rows=%s", user_id, result.get("total_rows"))
    return {"tenant_id": user_id, **result}


class PlanGrantRequest(BaseModel):
    plan: str = Field(..., pattern=r"^(free|pro)$")
    add_credit_cents: int = Field(default=0, ge=0, le=1_000_000)
    note: str | None = Field(default=None, max_length=500)


class PlanGrantResponse(BaseModel):
    plan: str
    balance_cents: int
    balance_dollars: float
    currency: str = "usd"


class CreditGrantRequest(BaseModel):
    amount_cents: int = Field(..., gt=0, le=1_000_000)
    note: str | None = Field(default=None, max_length=500)
    # Client-generated so a double click or retry cannot grant twice.
    idempotency_key: str | None = Field(default=None, max_length=64)


class CreditGrantResponse(BaseModel):
    plan: str
    balance_cents: int
    balance_dollars: float
    currency: str = "usd"
    granted_cents: int = 0
    duplicate: bool = False


class WalletResyncRequest(BaseModel):
    """Preview by default; applying a repair requires dry_run=false."""

    dry_run: bool = True
    note: str | None = Field(default=None, max_length=500)


class WalletResyncResponse(BaseModel):
    tenant_id: str
    applied: bool
    balance_cents: int
    db_balance_cents: int
    redis_balance_cents: int | None = None
    previous_balance_cents: int | None = None
    delta_cents: int | None = None
    redis_synced: bool | None = None
    reliable: bool = True
    warning: str | None = None


@router.post("/tenants/{user_id}/plan", response_model=PlanGrantResponse)
async def admin_grant_plan(
    user_id: str,
    body: PlanGrantRequest,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Record a plan purchase: set plan, add AI credits, ledger + sync.

    A first-time Pro grant bundles $20 of AI credits automatically. This is
    the endpoint behind "when people buy a plan, the admin sees it and the
    DB updates the user to pro with $20 of AI tokens".
    """
    from ..billing import service as billing_service

    try:
        return await billing_service.grant_plan(
            user_id, body.plan, body.add_credit_cents, body.note, "admin", db
        )
    except ValueError as e:
        raise HTTPException(status_code=404 if "not found" in str(e) else 400, detail=str(e))


@router.post("/tenants/{user_id}/credit", response_model=CreditGrantResponse)
async def admin_grant_credit(
    user_id: str,
    body: CreditGrantRequest,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Add AI credit to a tenant without changing their plan.

    Works for free-trial and enterprise tenants, which the legacy plan-grant
    endpoint cannot do. Every top-up is a durable ``credit_topup`` ledger row;
    the optional idempotency key is the duplicate boundary.
    """
    from ..billing import service as billing_service

    try:
        return await billing_service.grant_credit(
            user_id,
            body.amount_cents,
            body.note,
            "admin",
            db,
            idempotency_key=body.idempotency_key,
        )
    except ValueError as e:
        raise HTTPException(status_code=404 if "not found" in str(e) else 400, detail=str(e))


@router.post("/tenants/{user_id}/resync-balance", response_model=WalletResyncResponse)
async def admin_resync_balance(
    user_id: str,
    body: WalletResyncRequest | None = None,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Preview or repair Redis drift against the durable DB wallet.

    The DB is the source of truth: this endpoint never accepts a balance and
    never recomputes one from usage. Dry-run is the default. Applying writes a
    zero-amount ``balance_reconcile`` audit row only when the cache is missing
    or differs, then overwrites the cache with the DB value. Re-running with no
    drift is a no-op.
    """
    from ..billing.ledger import reconcile_wallet

    request = body or WalletResyncRequest()
    try:
        return await reconcile_wallet(
            user_id,
            db,
            dry_run=request.dry_run,
            note=request.note,
            created_by="admin",
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/billing/overview")
async def admin_billing_overview(
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from .service import get_billing_overview

    return await get_billing_overview(db)


@router.get("/billing/budget-alarms")
async def admin_budget_alarms(
    status: str | None = Query(None, pattern="^(low|empty|debt)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Tenants with low/empty/debt AI-credit balances (worst first)."""
    from .service import list_budget_alarms

    return await list_budget_alarms(db, status=status, limit=limit, offset=offset)


@router.get("/tenants/{user_id}/billing")
async def admin_tenant_billing(
    user_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from .service import get_tenant_billing

    result = await get_tenant_billing(db, user_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return result


@router.get("/email/stats")
async def admin_email_stats(
    days: int = Query(7, ge=1, le=90),
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Email outbox health: queued/sent/dead, provider events, suppressions."""
    from ..email.outbox import email_stats

    return await email_stats(db, days)


@router.get("/email/dead")
async def admin_email_dead(
    limit: int = Query(50, ge=1, le=200),
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Permanently failed emails, newest first, for the admin retry tool."""
    from ..email.outbox import list_dead_emails

    return {"emails": await list_dead_emails(db, limit=limit)}


@router.post("/email/requeue")
async def admin_email_requeue(
    body: EmailRequeueRequest,
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Return dead emails to the queue with a fresh retry budget."""
    from ..email.outbox import requeue_emails

    requeued = await requeue_emails(db, body.ids, limit=body.limit)
    return {"requeued": requeued}


@router.get("/meta/events")
async def admin_meta_events(
    status: str | None = Query(None, pattern="^(dead|ambiguous)$"),
    limit: int = Query(50, ge=1, le=100),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Dead/ambiguous Meta message.received events, newest first (bounded)."""
    from ..channels.meta.admin_replay import list_failed_message_events

    try:
        events = await list_failed_message_events(
            db, status=status, limit=limit
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"events": events}


@router.post("/meta/events/replay")
async def admin_meta_events_replay(
    body: MetaReplayRequest,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Replay dead/ambiguous message.received events from stored payloads.

    Bounded (max 100 per call) and idempotent: a retired event never yields a
    second pending row, and the consumer path itself dedupes by message id.
    """
    from ..channels.meta.admin_replay import replay_failed_message_events

    return await replay_failed_message_events(
        db, ids=body.ids, limit=body.limit
    )


@router.get("/email/campaigns/audience")
async def admin_email_campaign_audience(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """The newsletter audience with addresses, before a campaign starts."""
    from ..email.campaigns import count_audience, list_audience

    return {
        "eligible": await count_audience(db),
        "max_recipients": settings.EMAIL_CAMPAIGN_MAX_RECIPIENTS,
        "items": await list_audience(db, limit=limit, offset=offset),
    }


@router.get("/email/campaigns/variables")
async def admin_email_campaign_variables(
    _admin: dict = Depends(require_admin),
):
    """The variable palette for the newsletter composer."""
    from ..email.campaigns import CAMPAIGN_VARIABLES

    return {"items": CAMPAIGN_VARIABLES}


@router.get("/email/campaigns/templates")
async def admin_email_campaign_templates(
    _admin: dict = Depends(require_admin),
):
    """Ready-made campaign bodies for the composer."""
    from ..email.campaigns import CAMPAIGN_PRESETS

    return {"items": CAMPAIGN_PRESETS}


@router.post("/email/campaigns/preview")
async def admin_email_campaign_preview(
    body: CampaignPreviewIn,
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Render the composer against a real eligible tenant."""
    from ..email.campaigns import preview_campaign

    try:
        return await preview_campaign(db, body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("/email/campaigns")
async def admin_email_campaigns(
    limit: int = Query(50, ge=1, le=200),
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import select

    from ..email.campaigns import campaign_out
    from ..email.models import EmailCampaign

    rows = (
        await db.execute(
            select(EmailCampaign)
            .order_by(EmailCampaign.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return {"items": [await campaign_out(db, campaign) for campaign in rows]}


@router.post("/email/campaigns", status_code=201)
async def admin_email_campaign_create(
    body: CampaignCreateIn,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from ..email.campaigns import campaign_out, create_campaign

    campaign = await create_campaign(
        db, created_by=_admin.get("username"), body=body
    )
    return await campaign_out(db, campaign)


@router.get("/email/campaigns/{campaign_id}")
async def admin_email_campaign_detail(
    campaign_id: str,
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    from ..email.campaigns import campaign_out
    from ..email.models import EmailCampaign

    campaign = await db.get(EmailCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    return await campaign_out(db, campaign)


@router.get("/email/campaigns/{campaign_id}/recipients")
async def admin_email_campaign_recipients(
    campaign_id: str,
    status: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Per-recipient outbox rows, including the address and delivery error."""
    from ..email.campaigns import list_campaign_recipients
    from ..email.models import EmailCampaign

    allowed = {"queued", "sending", "sent", "failed", "dead", "cancelled", "suppressed"}
    if status and status not in allowed:
        raise HTTPException(status_code=400, detail="Unknown recipient status.")
    if await db.get(EmailCampaign, campaign_id) is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    return await list_campaign_recipients(
        db, campaign_id, status=status, limit=limit, offset=offset
    )


@router.post("/email/campaigns/{campaign_id}/start")
async def admin_email_campaign_start(
    campaign_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from ..email.campaigns import campaign_out, count_audience, start_campaign
    from ..email.models import EmailCampaign

    campaign = await db.get(EmailCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if campaign.status != "draft":
        raise HTTPException(status_code=409, detail="Only draft campaigns can start.")
    total = await count_audience(db)
    if total > settings.EMAIL_CAMPAIGN_MAX_RECIPIENTS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Audience is {total:,}; the limit is "
                f"{settings.EMAIL_CAMPAIGN_MAX_RECIPIENTS:,}."
            ),
        )
    await start_campaign(db, campaign)
    return await campaign_out(db, campaign)


@router.post("/email/campaigns/{campaign_id}/cancel")
async def admin_email_campaign_cancel(
    campaign_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from ..email.campaigns import campaign_out, cancel_campaign
    from ..email.models import EmailCampaign

    campaign = await db.get(EmailCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if campaign.status not in ("draft", "running"):
        raise HTTPException(
            status_code=409, detail="Only draft or running campaigns can be cancelled."
        )
    await cancel_campaign(db, campaign)
    await db.refresh(campaign)
    return await campaign_out(db, campaign)


@router.get("/purged-accounts")
async def admin_purged_accounts(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None, max_length=320),
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Trace of accounts removed by the platform (never-verified signups)."""
    from sqlalchemy import func, select

    from .models import PurgedAccount

    stmt = select(PurgedAccount)
    count_stmt = select(func.count()).select_from(PurgedAccount)
    if q and q.strip():
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(func.lower(PurgedAccount.email).like(pattern))
        count_stmt = count_stmt.where(func.lower(PurgedAccount.email).like(pattern))
    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(
            stmt.order_by(PurgedAccount.purged_at.desc()).limit(limit).offset(offset)
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": row.id,
                "email": row.email,
                "first_name": row.first_name,
                "last_name": row.last_name,
                "reason": row.reason,
                "status": row.status,
                "error": row.error,
                "signed_up_at": row.signed_up_at.isoformat() if row.signed_up_at else None,
                "purged_at": row.purged_at.isoformat() if row.purged_at else None,
                "metadata": row.metadata_json or {},
            }
            for row in rows
        ],
        "total": total,
    }


@router.post("/purged-accounts/run")
async def admin_run_unverified_purge(
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Run one bounded purge batch immediately instead of waiting for the worker."""
    from ..users.unverified_purge import purge_unverified_accounts

    return {"purged": await purge_unverified_accounts(db)}


@router.get("/health", response_model=AdminHealth)
async def admin_health(
    probe: bool = Query(False),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Per-service status + recent failures.

    Fast metadata checks by default; probe=true also hits each configured
    AI provider live (free list-models calls, no tokens).
    """
    return AdminHealth(**await admin_service.get_health(db, probe))


@router.get("/usage/overview", response_model=AdminUsageOverview)
async def admin_usage_overview(
    days: int = Query(30, ge=1, le=365),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Global token metering: totals + per-tenant + per-model tables."""
    from ..llm.usage import get_admin_overview

    return AdminUsageOverview(**await get_admin_overview(db, days))


@router.get("/usage/voice", response_model=AdminVoiceUsageOverview)
async def admin_usage_voice(
    days: int = Query(30, ge=1, le=365),
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Voice-model (TTS) metering: totals + per-engine bars + daily series."""
    from ..llm.usage import get_voice_overview

    return AdminVoiceUsageOverview(**await get_voice_overview(db, days))


class PersonaIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    gender: str = Field("female", pattern="^(female|male|neutral)$")
    description: str | None = Field(None, max_length=255)
    instructions: str | None = Field(None, max_length=4000)
    sort_order: int = Field(0, ge=0, le=1000)


class PersonaUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    gender: str | None = Field(None, pattern="^(female|male|neutral)$")
    description: str | None = Field(None, max_length=255)
    instructions: str | None = Field(None, max_length=4000)
    sort_order: int | None = Field(None, ge=0, le=1000)


def _persona_out(row) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "gender": row.gender,
        "description": row.description,
        "instructions": row.instructions,
        "is_active": bool(row.is_active),
        "sort_order": row.sort_order,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/personas")
async def admin_personas(
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Every customer-facing AI persona; exactly one should be active."""
    from sqlalchemy import select

    from ..assistant.personas import AIPersona

    rows = (
        await db.execute(
            select(AIPersona).order_by(AIPersona.sort_order, AIPersona.name)
        )
    ).scalars().all()
    return {"personas": [_persona_out(row) for row in rows]}


@router.post("/personas", status_code=status.HTTP_201_CREATED)
async def admin_persona_create(
    body: PersonaIn,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Add a persona. It stays inactive until explicitly activated."""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from ..assistant.personas import AIPersona, invalidate_persona_cache

    exists = (
        await db.execute(select(AIPersona).where(AIPersona.name == body.name.strip()))
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="A persona with that name already exists")
    row = AIPersona(
        name=body.name.strip(),
        gender=body.gender,
        description=(body.description or "").strip() or None,
        instructions=(body.instructions or "").strip() or None,
        sort_order=body.sort_order,
        is_active=False,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A persona with that name already exists")
    await db.refresh(row)
    invalidate_persona_cache()
    return _persona_out(row)


@router.patch("/personas/{persona_id}")
async def admin_persona_update(
    persona_id: str,
    body: PersonaUpdate,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Edit a persona's name, gender, description or tone notes."""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from ..assistant.personas import AIPersona, invalidate_persona_cache

    row = (
        await db.execute(select(AIPersona).where(AIPersona.id == persona_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Persona not found")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        data["name"] = data["name"].strip()
    if "description" in data:
        data["description"] = (data["description"] or "").strip() or None
    if "instructions" in data:
        data["instructions"] = (data["instructions"] or "").strip() or None
    for key, value in data.items():
        setattr(row, key, value)
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A persona with that name already exists")
    await db.refresh(row)
    invalidate_persona_cache()
    return _persona_out(row)


@router.post("/personas/{persona_id}/activate")
async def admin_persona_activate(
    persona_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Make one persona the active voice for every tenant."""
    from sqlalchemy import select, update

    from ..assistant.personas import AIPersona, invalidate_persona_cache

    row = (
        await db.execute(select(AIPersona).where(AIPersona.id == persona_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Persona not found")
    await db.execute(update(AIPersona).values(is_active=False))
    row.is_active = True
    db.add(row)
    await db.commit()
    await db.refresh(row)
    invalidate_persona_cache()
    return _persona_out(row)


@router.delete("/personas/{persona_id}")
async def admin_persona_delete(
    persona_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Delete an inactive persona. The active one must be switched first."""
    from sqlalchemy import select

    from ..assistant.personas import AIPersona, invalidate_persona_cache

    row = (
        await db.execute(select(AIPersona).where(AIPersona.id == persona_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Persona not found")
    if row.is_active:
        raise HTTPException(
            status_code=409,
            detail="Activate another persona before deleting the active one.",
        )
    await db.delete(row)
    await db.commit()
    invalidate_persona_cache()
    return {"deleted": True, "id": persona_id}


@router.get("/llm", response_model=list[LlmProviderStatus])
async def admin_llm_list(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Provider key status. Key VALUES are never returned."""
    from ..llm.models import ModelConfig, ProviderConfig
    from ..llm.providers.catalog import MODELS, PROVIDERS

    model_rows: dict[str, ModelConfig] = {}
    for row in (await db.execute(select(ModelConfig))).scalars().all():
        model_rows[row.model_id] = row

    provider_rows: dict[str, ProviderConfig] = {
        row.provider: row
        for row in (await db.execute(select(ProviderConfig))).scalars().all()
    }

    out = []
    for name in PROVIDERS:
        row = provider_rows.get(name)
        enabled = row.enabled if row is not None else True
        has_key = _stored_key_works(row)
        source = "disabled" if row is not None and not row.enabled else (
            "database" if has_key else "none"
        )
        models = []
        for m in MODELS:
            if m.provider != name:
                continue
            model_row = model_rows.get(m.id)
            models.append(LlmModelStatus(
                id=m.id, name=m.name,
                enabled=model_row.enabled if model_row else True,
                tested_ok=model_row.tested_ok if model_row else None,
                tested_at=(
                    model_row.tested_at.isoformat()
                    if model_row and model_row.tested_at
                    else None
                ),
                custom=False,
                supports_vision=(
                    model_row.supports_vision
                    if model_row is not None and model_row.supports_vision is not None
                    else m.supports_vision
                ),
            ))
        for model_id, model_row in sorted(model_rows.items()):
            if not (model_row.provider and model_row.api_model) or model_row.provider != name:
                continue
            models.append(LlmModelStatus(
                id=model_id, name=model_row.display_name or model_id,
                enabled=model_row.enabled,
                tested_ok=model_row.tested_ok,
                tested_at=model_row.tested_at.isoformat() if model_row.tested_at else None,
                custom=True,
                supports_vision=model_row.supports_vision,
            ))
        out.append(LlmProviderStatus(
            provider=name,
            key_source=source,
            enabled=enabled,
            has_key=has_key,
            models=models,
        ))
    return out


@router.put("/llm/{provider}", response_model=LlmProviderStatus)
async def admin_llm_update(
    provider: str,
    body: LlmProviderUpdate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Store/clear a provider key (Fernet-encrypted) or toggle enabled."""
    from ..llm.models import ProviderConfig
    from ..llm.providers import registry
    from ..llm.providers.catalog import PROVIDERS

    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    result = await db.execute(
        select(ProviderConfig).where(ProviderConfig.provider == provider)
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = ProviderConfig(provider=provider, enabled=True)
        db.add(row)
    if body.api_key is not None:
        key = body.api_key.strip()
        if key:
            from ..channels.service import encrypt_token

            row.key_encrypted = encrypt_token(key)
        else:
            row.key_encrypted = None  # clear -> no key
    if body.enabled is not None:
        row.enabled = body.enabled
    await db.commit()

    # Reload this worker's overlays from the committed row so the response
    # and the next generation see the key without a restart. Other workers
    # converge through the registry's TTL refresh.
    await registry.refresh_provider_keys_from_session(db)
    logger.info("Admin updated LLM provider %s (enabled=%s)", provider, row.enabled)

    _key, source = registry.resolve_provider_key(provider)
    return LlmProviderStatus(
        provider=provider, key_source=source, enabled=row.enabled,
        has_key=_stored_key_works(row),
    )


@router.post("/llm/{provider}/test", response_model=LlmTestResult)
async def admin_llm_test(
    provider: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Free liveness probe (model list, no tokens spent)."""
    import time as _time

    from ..llm.providers import registry
    from ..llm.providers.catalog import PROVIDERS

    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    from .service import _PROBE_URLS, _probe_ai_provider

    # Read the key from the request's database, not this worker's boot
    # overlay: a key saved by another worker must be testable here.
    await registry.refresh_provider_keys_from_session(db)
    urls = _PROBE_URLS
    if registry.resolve_provider_key(provider)[0] is None and provider != "ollama":
        return LlmTestResult(provider=provider, ok=False, detail="no API key configured")
    start = _time.monotonic()
    try:
        detail = await _probe_ai_provider(provider, urls[provider])
        ms = round((_time.monotonic() - start) * 1000)
        return LlmTestResult(provider=provider, ok=True, latency_ms=ms, detail=detail)
    except Exception as e:
        ms = round((_time.monotonic() - start) * 1000)
        return LlmTestResult(provider=provider, ok=False, latency_ms=ms, detail=f"{type(e).__name__}: {str(e)[:160]}")


class EmbeddingProviderStatus(BaseModel):
    provider: str
    model: str | None = None
    has_key: bool = False
    enabled: bool = True
    active: bool = False
    base_url: str | None = None


class EmbeddingConfigOverview(BaseModel):
    providers: list[EmbeddingProviderStatus]
    active_provider: str | None = None
    canonical_dimensions: int
    chunks_total: int
    chunks_with_vector: int
    # "admin" when a provider is configured separately, "fallback" when the
    # embedding backend is still borrowing the text-generation keys.
    source: str


class EmbeddingProviderUpdate(BaseModel):
    model: str | None = None
    # None keeps the stored key, an empty string clears it.
    api_key: str | None = None
    base_url: str | None = None
    enabled: bool | None = None
    activate: bool = False


class EmbeddingTestRequest(BaseModel):
    provider: str | None = None


class EmbeddingTestResult(BaseModel):
    ok: bool
    provider: str | None = None
    model: str | None = None
    dimensions: int = 0
    latency_ms: int = 0
    detail: str = ""


@router.get("/embeddings", response_model=EmbeddingConfigOverview)
async def admin_embedding_config(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """The embedding providers, configured apart from the text-generation ones."""
    from ..rag.embeddings import (
        CANONICAL_DIMENSIONS,
        EMBEDDING_PROVIDERS,
        corpus_stats,
        get_active_embedding_config,
        list_embedding_configs,
    )

    configs = {c["provider"]: c for c in await list_embedding_configs(db)}
    providers = []
    for name in EMBEDDING_PROVIDERS:
        config = configs.get(name, {})
        providers.append(
            EmbeddingProviderStatus(
                provider=name,
                model=config.get("model"),
                has_key=bool(config.get("has_key")),
                enabled=bool(config.get("enabled", True)),
                active=bool(config.get("active")),
                base_url=config.get("base_url"),
            )
        )

    active = await get_active_embedding_config(db)
    stats = await corpus_stats(db)
    return EmbeddingConfigOverview(
        providers=providers,
        active_provider=active["provider"] if active else None,
        canonical_dimensions=CANONICAL_DIMENSIONS,
        chunks_total=stats["chunks_total"],
        chunks_with_vector=stats["chunks_with_vector"],
        source="admin" if active else "fallback",
    )


@router.put("/embeddings/{provider}", response_model=EmbeddingProviderStatus)
async def admin_embedding_update(
    provider: str,
    body: EmbeddingProviderUpdate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Store/clear the embedding key, pick the model, activate the provider."""
    from ..rag.embeddings import EMBEDDING_PROVIDERS, save_embedding_config

    if provider not in EMBEDDING_PROVIDERS:
        raise HTTPException(
            status_code=404, detail=f"Unknown embedding provider: {provider}"
        )
    try:
        result = await save_embedding_config(
            provider,
            model=body.model,
            api_key=body.api_key.strip() if body.api_key is not None else None,
            base_url=body.base_url,
            enabled=body.enabled,
            activate=body.activate,
            db=db,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    logger.info(
        "Admin updated embedding provider %s (model=%s active=%s)",
        provider,
        result["model"],
        result["active"],
    )
    return EmbeddingProviderStatus(
        provider=result["provider"],
        model=result["model"],
        has_key=result["has_key"],
        enabled=result["enabled"],
        active=result["active"],
        base_url=result["base_url"],
    )


@router.get("/embeddings/models")
async def admin_embedding_models(
    provider: str,
    api_key: str | None = None,
    base_url: str | None = None,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """List the live model list from a provider's API.

    There is no built-in fallback: if the provider cannot answer, the admin
    sees the reason instead of a dropdown that looks legitimately empty.
    """
    from ..rag.embeddings import get_embedding_config, list_available_models

    # A refresh must work with the key already stored — asking the admin to
    # paste it again just to browse models is how the dropdown stayed empty.
    saved = await get_embedding_config(provider, db=db)
    effective_key = api_key or (saved or {}).get("key")
    effective_base = base_url or (saved or {}).get("base_url")

    try:
        models = await list_available_models(
            provider, api_key=effective_key, base_url=effective_base
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(
            e,
            context="Admin model-list provider failed",
            detail="Provider list is temporarily unavailable. Try again shortly.",
        ) from None
    return {"provider": provider, "models": models}


@router.post("/embeddings/test", response_model=EmbeddingTestResult)
async def admin_embedding_test(
    body: EmbeddingTestRequest | None = None,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Embed one sample string and report the width that came back."""
    from ..rag.embeddings import EMBEDDING_PROVIDERS, test_embedding_provider

    request = body or EmbeddingTestRequest()
    if request.provider and request.provider not in EMBEDDING_PROVIDERS:
        raise HTTPException(
            status_code=404, detail=f"Unknown embedding provider: {request.provider}"
        )
    result = await test_embedding_provider(request.provider, db=db)
    return EmbeddingTestResult(**result)


@router.put("/llm/{provider}/models/{model_id:path}", response_model=LlmModelStatus)
async def admin_llm_model_update(
    provider: str,
    model_id: str,
    body: LlmModelUpdate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Enable/disable one model for tenants. Creates the row on first touch."""
    from datetime import datetime, timezone

    from ..llm.models import ModelConfig
    from ..llm.providers import registry
    from ..llm.providers.registry import get_effective_model

    # A custom model may have been created by another worker since this
    # process booted; load the current rows before deciding it is unknown.
    await registry.refresh_provider_keys_from_session(db)
    info = get_effective_model(model_id)
    if info is None or info.provider != provider:
        raise HTTPException(status_code=404, detail=f"Unknown model: {model_id}")
    result = await db.execute(
        select(ModelConfig).where(ModelConfig.model_id == model_id)
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = ModelConfig(model_id=model_id, enabled=body.enabled)
        db.add(row)
    else:
        row.enabled = body.enabled
    if body.supports_vision is not None:
        row.supports_vision = body.supports_vision
    row.updated_at = datetime.now(timezone.utc)
    await db.commit()

    if registry._model_overlay is None:
        registry._model_overlay = {}
    registry._model_overlay[model_id] = bool(body.enabled)
    logger.info("Admin set model %s enabled=%s", model_id, body.enabled)
    await db.refresh(row)
    return LlmModelStatus(
        id=row.model_id, name=row.display_name or info.name, enabled=row.enabled,
        tested_ok=row.tested_ok,
        tested_at=row.tested_at.isoformat() if row.tested_at else None,
        custom=bool(row.provider and row.api_model),
        supports_vision=(
            row.supports_vision if row.supports_vision is not None else info.supports_vision
        ),
    )


@router.post("/llm/{provider}/models/{model_id:path}/test", response_model=LlmModelTestResult)
async def admin_llm_model_test(
    provider: str,
    model_id: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Live-test one exact model (tiny completion, ~20 tokens) and record it."""
    import time as _time2
    from datetime import datetime, timezone

    from ..llm.gateway import LLMMessage, complete
    from ..llm.models import ModelConfig
    from ..llm.providers import registry
    from ..llm.providers.registry import get_effective_model

    await registry.refresh_provider_keys_from_session(db)
    info = get_effective_model(model_id)
    if info is None or info.provider != provider:
        raise HTTPException(status_code=404, detail=f"Unknown model: {model_id}")
    if registry.resolve_provider_key(provider)[0] is None:
        return LlmModelTestResult(model_id=model_id, ok=False, detail="no API key configured")

    start = _time2.monotonic()
    ok, detail, reply = False, "", ""
    try:
        resp = await complete(
            model=model_id,
            messages=[LLMMessage(role="user", content="Reply with exactly: OK")],
            system_prompt="You are a connectivity probe. Reply with exactly: OK",
            temperature=0.1,
            max_tokens=20,
            tenant_id=None,
            purpose="admin.test",
        )
        reply = (resp.content or "").strip()[:200]
        ok, detail = True, "model generated a reply"
    except Exception as e:
        detail = f"{type(e).__name__}: {str(e)[:160]}"
    ms = round((_time2.monotonic() - start) * 1000)

    result = await db.execute(
        select(ModelConfig).where(ModelConfig.model_id == model_id)
    )
    row = result.scalar_one_or_none()
    if row is None:
        row = ModelConfig(model_id=model_id, enabled=True)
        db.add(row)
    row.tested_ok = ok
    row.tested_at = datetime.now(timezone.utc)
    await db.commit()
    return LlmModelTestResult(model_id=model_id, ok=ok, latency_ms=ms, detail=detail, reply=reply)


@router.post("/llm/models", response_model=LlmModelStatus, status_code=201)
async def admin_llm_model_create(
    body: LlmModelCreate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Add a model. Id must be unique in the database (not a duplicate row)."""
    from datetime import datetime, timezone

    from ..llm.models import ModelConfig
    from ..llm.providers import registry
    from ..llm.providers.catalog import PROVIDERS

    if body.provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {body.provider}")
    if ":" not in body.id:
        raise HTTPException(status_code=422, detail="Model id must look like 'provider:name'.")
    result = await db.execute(
        select(ModelConfig).where(ModelConfig.model_id == body.id)
    )
    if result.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Model id already exists in the database.")
    row = ModelConfig(
        model_id=body.id,
        enabled=body.enabled,
        display_name=body.name,
        provider=body.provider,
        api_model=body.api_model,
        api_url=body.api_url,
        context_window=body.context_window,
        max_output=body.max_output,
        supports_stream=body.supports_stream,
        supports_vision=body.supports_vision,
    )
    db.add(row)
    await db.commit()

    await registry.refresh_provider_keys_from_session(db)
    logger.info("Admin added custom model %s", body.id)
    await db.refresh(row)
    return LlmModelStatus(
        id=row.model_id, name=body.name, enabled=row.enabled,
        tested_ok=None, tested_at=None, custom=True,
        supports_vision=row.supports_vision,
    )


@router.delete("/llm/{provider}/models/{model_id:path}", status_code=204)
async def admin_llm_model_delete(
    provider: str,
    model_id: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Delete an admin-saved model row (custom or catalog override).

    Pure catalog ids with no saved row can't be deleted — disable them instead.
    """
    from ..llm.models import ModelConfig
    from ..llm.providers import registry
    from ..llm.providers.catalog import get_model_by_id

    result = await db.execute(
        select(ModelConfig).where(ModelConfig.model_id == model_id)
    )
    row = result.scalar_one_or_none()
    if row is None:
        if get_model_by_id(model_id) is not None:
            raise HTTPException(
                status_code=400,
                detail="Catalog models can't be deleted — disable them instead.",
            )
        raise HTTPException(status_code=404, detail=f"Unknown custom model: {model_id}")
    if row.provider != provider:
        raise HTTPException(status_code=404, detail=f"Unknown custom model: {model_id}")
    await db.delete(row)
    await db.commit()
    await registry.refresh_provider_keys_from_session(db)
    logger.info("Admin deleted custom model %s", model_id)


class DialectCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=30, pattern="^[A-Za-z0-9-]+$")
    dialect_en: str = Field(..., min_length=2, max_length=120)
    dialect_ar: str = Field(..., min_length=2, max_length=120)
    examples: list[str] = Field(default_factory=list, max_length=10)


class DialectOut(BaseModel):
    code: str
    dialect_en: str
    dialect_ar: str
    examples: list[str]


@router.post("/dialects", response_model=DialectOut, status_code=201)
async def admin_dialect_create(
    body: DialectCreate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Add a dialect to the catalog. Code must be unique ('auto' is reserved)."""
    from ..review_engine.models import Dialect

    code = body.code.strip().lower()
    if code == "auto":
        raise HTTPException(status_code=422, detail="'auto' is reserved.")
    existing = await db.execute(select(Dialect).where(Dialect.code == code))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"Dialect '{code}' already exists.")
    row = Dialect(
        code=code,
        dialect_en=body.dialect_en.strip(),
        dialect_ar=body.dialect_ar.strip(),
        examples=[e.strip() for e in body.examples if e and e.strip()][:10],
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    logger.info("Admin added dialect %s", code)
    return DialectOut(
        code=row.code, dialect_en=row.dialect_en,
        dialect_ar=row.dialect_ar, examples=list(row.examples or []),
    )


@router.delete("/dialects/{code}", status_code=204)
async def admin_dialect_delete(
    code: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Delete a dialect row. Channels still referencing the code fall back
    to 'auto' behavior — nothing breaks, generation just loses the dialect
    flavor until reconfigured."""
    from ..review_engine.models import Dialect

    row = await db.get(Dialect, code.strip().lower())
    if row is None:
        raise HTTPException(status_code=404, detail=f"Unknown dialect: {code}")
    await db.delete(row)
    await db.commit()
    logger.info("Admin deleted dialect %s", code)


@router.get("/dialects")
async def admin_dialects_list(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Dialect catalog (admin view; 'auto' pseudo-row included)."""
    from ..review_engine.dialects import list_dialects as _list_dialects

    rows = await _list_dialects(db)
    return [
        {"code": "auto", "dialect_en": "Auto (match the review)", "dialect_ar": "تلقائي", "examples": []}
    ] + [
        {"code": r.code, "dialect_en": r.dialect_en, "dialect_ar": r.dialect_ar, "examples": list(r.examples or [])}
        for r in rows
    ]


@router.get("/tones")
async def admin_tones_list(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Tone catalog (admin view)."""
    from ..review_engine.models import Tone

    rows = (
        await db.execute(select(Tone).order_by(Tone.code))
    ).scalars().all()
    return [
        {"code": r.code, "label": r.label, "description": r.description or ""}
        for r in rows
    ]


class ToneCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=30, pattern="^[A-Za-z0-9-]+$")
    label: str = Field(..., min_length=2, max_length=120)
    description: str = Field(default="", max_length=255)


class ToneOut(BaseModel):
    code: str
    label: str
    description: str


@router.post("/tones", response_model=ToneOut, status_code=201)
async def admin_tone_create(
    body: ToneCreate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Add a response tone to the catalog. Code must be unique."""
    from ..review_engine.models import Tone

    code = body.code.strip().lower()
    existing = await db.execute(select(Tone).where(Tone.code == code))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"Tone '{code}' already exists.")
    row = Tone(code=code, label=body.label.strip(), description=body.description.strip())
    db.add(row)
    await db.commit()
    await db.refresh(row)
    logger.info("Admin added tone %s", code)
    return ToneOut(code=row.code, label=row.label, description=row.description or "")


class ToneUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=255)


@router.put("/tones/{code}", response_model=ToneOut)
async def admin_tone_update(
    code: str,
    body: ToneUpdate,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Edit a tone's label/description. The code itself is immutable —
    channels reference it, so renaming would orphan them; delete + recreate
    instead (channels on a deleted code keep working untouched)."""
    from ..review_engine.models import Tone

    row = await db.get(Tone, code.strip().lower())
    if row is None:
        raise HTTPException(status_code=404, detail=f"Unknown tone: {code}")
    if body.label is not None:
        row.label = body.label.strip()
    if body.description is not None:
        row.description = body.description.strip()
    await db.commit()
    await db.refresh(row)
    logger.info("Admin updated tone %s", row.code)
    return ToneOut(code=row.code, label=row.label, description=row.description or "")


@router.delete("/tones/{code}", status_code=204)
async def admin_tone_delete(
    code: str,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Delete a tone row. Channels still referencing the code keep their
    stored string — generation reads it as-is."""
    from ..review_engine.models import Tone

    row = await db.get(Tone, code.strip().lower())
    if row is None:
        raise HTTPException(status_code=404, detail=f"Unknown tone: {code}")
    await db.delete(row)
    await db.commit()
    logger.info("Admin deleted tone %s", code)


async def _openrouter_expiration_map() -> dict[str, str | int | None]:
    """Best-effort OpenRouter model expiration map keyed by model id (e.g. openai/gpt-4o)."""
    from ..redis.service import cache_get, cache_set
    import json as _json
    import httpx

    cache_key = "openrouter:models:expirations:v1"
    try:
        cached = await cache_get(cache_key)
        if cached:
            data = _json.loads(cached)
            if isinstance(data, dict):
                return data
    except Exception:
        pass

    headers: dict[str, str] = {}
    try:
        from ..llm.providers import registry

        key, _source = registry.resolve_provider_key("openrouter")
        if key:
            headers["Authorization"] = f"Bearer {key}"
    except Exception:
        pass

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get("https://openrouter.ai/api/v1/models", headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        items = payload.get("data", []) if isinstance(payload, dict) else []
        out: dict[str, str | int | None] = {}
        for m in items:
            if not isinstance(m, dict):
                continue
            mid = m.get("id")
            if isinstance(mid, str) and mid:
                out[mid] = m.get("expiration_date")
        try:
            await cache_set(cache_key, _json.dumps(out), ttl=600)
        except Exception:
            pass
        return out
    except Exception:
        return {}


@router.get("/models", response_model=list[SavedModel])
async def admin_models_list(
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Every explicitly saved model (toggles + customs) in one flat list."""
    from ..llm.models import ModelConfig
    from ..llm.providers.catalog import get_model_by_id

    rows = (await db.execute(select(ModelConfig))).scalars().all()
    needs_openrouter = any(
        (r.provider or (get_model_by_id(r.model_id).provider if get_model_by_id(r.model_id) else "")) == "openrouter"
        or r.model_id.startswith("openrouter:")
        for r in rows
    )
    openrouter_exp = await _openrouter_expiration_map() if needs_openrouter else {}

    out = []
    for row in sorted(rows, key=lambda r: r.model_id):
        info = get_model_by_id(row.model_id)
        custom = bool(row.provider and row.api_model)
        provider = row.provider or (info.provider if info else "")
        api_model = row.api_model or (info.api_model if info else "")
        expiration_date = None
        if provider == "openrouter":
            expiration_date = openrouter_exp.get(api_model) or openrouter_exp.get(row.model_id.removeprefix("openrouter:"))
        out.append(SavedModel(
            id=row.model_id,
            name=row.display_name or (info.name if info else row.model_id),
            provider=provider,
            api_model=api_model,
            enabled=row.enabled,
            custom=custom,
            tested_ok=row.tested_ok,
            tested_at=row.tested_at.isoformat() if row.tested_at else None,
            supports_vision=(
                row.supports_vision
                if row.supports_vision is not None
                else (info.supports_vision if info is not None else None)
            ),
            expiration_date=expiration_date,
        ))
    return out


@router.get("/llm/{provider}/remote-models", response_model=list[RemoteModel])
async def admin_remote_models(
    provider: str,
    api_key: str | None = None,
    _admin: dict = Depends(require_admin), _rate_limit: None = Depends(admin_rate_limit),
):
    """Live model list straight from the provider's API.

    Uses the saved key by default. Pass ?api_key=... to use a key the admin
    typed inline (it gets saved to DB on model-add if provided).
    """
    import httpx

    from .service import _PROBE_URLS
    from ..llm.providers import registry
    from ..llm.providers.catalog import PROVIDERS

    if provider not in PROVIDERS:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    key = api_key
    if not key:
        key, _source = registry.resolve_provider_key(provider)
    if not key:
        raise HTTPException(
            status_code=400,
            detail=f"No key available for {provider}.",
        )
    try:
        if provider == "gemini":
            resp = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": key},
                timeout=20,
            )
            resp.raise_for_status()
            data = resp.json()
            items = data.get("models", []) if isinstance(data, dict) else []
            return [
                RemoteModel(
                    id=f"gemini:{str(m.get('name', '')).split('/')[-1]}",
                    name=str(m.get("displayName", m.get("name", ""))),
                )
                for m in items
                if isinstance(m, dict) and m.get("name")
            ]
        if provider == "ollama":
            resp = httpx.get("http://localhost:11434/api/tags", timeout=20)
            resp.raise_for_status()
            data = resp.json()
            items = data.get("models", []) if isinstance(data, dict) else []
            return [
                RemoteModel(id=f"ollama:{m.get('name', '')}", name=str(m.get("name", "")))
                for m in items
                if isinstance(m, dict) and m.get("name")
            ]
        base = _PROBE_URLS[provider].rstrip("/")
        # _PROBE_URLS entries for OpenAI-compatibles already end in /models.
        url = base if base.endswith("/models") else f"{base}/models"
        resp = httpx.get(
            url, headers={"Authorization": f"Bearer {key}"}, timeout=20
        )
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data", []) if isinstance(data, dict) else []
        return [
            RemoteModel(
                id=f"{provider}:{m.get('id', '')}",
                name=str(m.get("id", "")),
                expiration_date=m.get("expiration_date"),
            )
            for m in items
            if isinstance(m, dict) and m.get("id")
        ]
    except HTTPException:
        raise
    except Exception as e:
        raise upstream_http_error(
            e,
            context="Admin provider list failed",
            detail="Provider list is temporarily unavailable. Try again shortly.",
        ) from None

# Voice-engine admin is part of the TTS capability. Mount it here so it
# shares this router's auth and rate limit without TTS importing admin.
from ..tts.admin_router import router as tts_admin_router

router.include_router(
    tts_admin_router,
    dependencies=[Depends(require_admin), Depends(admin_rate_limit)],
)

# ASR-engine admin follows the same ownership rule: the STT capability owns
# its config, the admin router only mounts it.
from ..stt.admin_router import router as stt_admin_router

router.include_router(
    stt_admin_router,
    dependencies=[Depends(require_admin), Depends(admin_rate_limit)],
)


# ---------------------------------------------------------------------------
# Operator management + audit log
# ---------------------------------------------------------------------------

class OperatorOut(BaseModel):
    id: str
    username: str
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None


class OperatorCreate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=8, max_length=256)
    role: str = Field(default="operator", pattern="^(operator|superadmin)$")


class OperatorUpdate(BaseModel):
    is_active: bool | None = None
    role: str | None = Field(default=None, pattern="^(operator|superadmin)$")
    password: str | None = Field(default=None, min_length=8, max_length=256)


class AuditLogOut(BaseModel):
    id: str
    operator_id: str | None = None
    operator_username: str | None = None
    action: str
    method: str
    path: str
    status_code: int
    ip: str | None = None
    created_at: datetime


@router.get("/operators", response_model=list[OperatorOut])
async def list_operators(_admin=Depends(require_admin)):
    from sqlalchemy import select

    from ...database import async_session
    from .models import PlatformOperator

    async with async_session() as db:
        rows = (await db.execute(select(PlatformOperator).order_by(PlatformOperator.created_at))).scalars().all()
        return [
            OperatorOut(
                id=r.id, username=r.username, role=r.role, is_active=r.is_active,
                created_at=r.created_at, last_login_at=r.last_login_at,
            )
            for r in rows
        ]


@router.post("/operators", response_model=OperatorOut, status_code=status.HTTP_201_CREATED)
async def create_operator(body: OperatorCreate, _admin=Depends(require_superadmin)):
    from sqlalchemy import select

    from ...database import async_session
    from .models import AdminAuditLog, PlatformOperator

    async with async_session() as db:
        existing = (await db.execute(
            select(PlatformOperator).where(PlatformOperator.username == body.username)
        )).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="Username already exists.")
        op_row = PlatformOperator(
            username=body.username,
            password_hash=hash_password(body.password),
            role=body.role,
            is_active=True,
        )
        db.add(op_row)
        await db.commit()
        await db.refresh(op_row)
        try:
            db.add(AdminAuditLog(
                operator_id=_admin.get("operator_id"),
                operator_username=_admin.get("username"),
                action="operator.create",
                method="POST",
                path="/api/v1/admin/operators",
                status_code=201,
                detail=f"created operator {body.username} role={body.role}",
            ))
            await db.commit()
        except Exception as e:
            logger.warning("Audit log write failed: %s", e)
        return OperatorOut(
            id=op_row.id, username=op_row.username, role=op_row.role,
            is_active=op_row.is_active, created_at=op_row.created_at,
            last_login_at=op_row.last_login_at,
        )


@router.patch("/operators/{operator_id}", response_model=OperatorOut)
async def update_operator(operator_id: str, body: OperatorUpdate, _admin=Depends(require_superadmin)):
    from sqlalchemy import func, select

    from ...database import async_session
    from .models import AdminAuditLog, PlatformOperator

    async with async_session() as db:
        row = await db.get(PlatformOperator, operator_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Operator not found.")
        # Nobody - not even a superadmin - may remove the last active one:
        # that would lock every human out of the admin plane permanently.
        losing_rank = row.role == "superadmin" and row.is_active and (
            (body.role is not None and body.role != "superadmin")
            or body.is_active is False
        )
        if losing_rank:
            remaining = (
                await db.execute(
                    select(func.count())
                    .select_from(PlatformOperator)
                    .where(
                        PlatformOperator.role == "superadmin",
                        PlatformOperator.is_active.is_(True),
                        PlatformOperator.id != row.id,
                    )
                )
            ).scalar_one()
            if remaining == 0:
                raise HTTPException(
                    status_code=409,
                    detail="At least one active superadmin must remain.",
                )
        if body.is_active is not None:
            row.is_active = body.is_active
        if body.role is not None:
            row.role = body.role
        if body.password is not None:
            row.password_hash = hash_password(body.password)
        await db.commit()
        await db.refresh(row)
        try:
            db.add(AdminAuditLog(
                operator_id=_admin.get("operator_id"),
                operator_username=_admin.get("username"),
                action="operator.update",
                method="PATCH",
                path=f"/api/v1/admin/operators/{operator_id}",
                status_code=200,
                detail=f"updated operator {row.username}",
            ))
            await db.commit()
        except Exception as e:
            logger.warning("Audit log write failed: %s", e)
        return OperatorOut(
            id=row.id, username=row.username, role=row.role,
            is_active=row.is_active, created_at=row.created_at,
            last_login_at=row.last_login_at,
        )


@router.get("/audit-log", response_model=list[AuditLogOut])
async def list_audit_log(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, description="Search action/path/operator/ip"),
    method: str | None = Query(default=None, description="Filter by HTTP method"),
    status: int | None = Query(default=None, description="Filter by exact status code"),
    _admin=Depends(require_admin),
):
    from sqlalchemy import or_, select

    from ...database import async_session
    from .models import AdminAuditLog

    async with async_session() as db:
        stmt = select(AdminAuditLog)
        if q:
            like = f"%{q}%"
            stmt = stmt.where(or_(
                AdminAuditLog.action.ilike(like),
                AdminAuditLog.path.ilike(like),
                AdminAuditLog.operator_username.ilike(like),
                AdminAuditLog.ip.ilike(like),
            ))
        if method:
            stmt = stmt.where(AdminAuditLog.method == method.upper())
        if status is not None:
            stmt = stmt.where(AdminAuditLog.status_code == status)
        stmt = stmt.order_by(AdminAuditLog.created_at.desc()).offset(offset).limit(limit)
        rows = (await db.execute(stmt)).scalars().all()
        return [
            AuditLogOut(
                id=r.id, operator_id=r.operator_id, operator_username=r.operator_username,
                action=r.action, method=r.method, path=r.path, status_code=r.status_code,
                ip=r.ip, created_at=r.created_at,
            )
            for r in rows
        ]
# -- Plan management (billing) --
from sqlalchemy import select as _select

from ..billing.features import sanitize_features
from ..billing.models import Plan, TenantSubscription
from ..billing.schemas import (
    GrantPlanIn,
    PlanCreate,
    PlanOut,
    PlanUpdate,
    SubscriptionAllowanceIn,
    SubscriptionDetailOut,
    SubscriptionStatusIn,
    SubscriptionTermIn,
    SubscriptionTermOut,
)


@router.get("/plan-features")
async def list_plan_features(_admin=Depends(require_admin)):
    from ..billing.features import feature_catalog_as_dicts

    return feature_catalog_as_dicts()


@router.get("/whatsapp-spend")
async def admin_whatsapp_spend(
    days: int = Query(30, ge=1, le=365),
    tenant_id: str | None = Query(None, max_length=36),
    waba_id: str | None = Query(None, max_length=100),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only tenant/WABA spend; client-direct cost is excluded from COGS."""
    from ..channels.meta.spend_api import admin_spend

    try:
        return await admin_spend(
            db, days=days, tenant_id=tenant_id, waba_id=waba_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/pricing/official")
async def admin_official_pricing(
    refresh: bool = Query(False),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
):
    """OpenRouter's published model prices, for comparison with our rates.

    Reference only: read-only, cached a day, and an outage returns an empty
    list instead of failing the page.
    """
    from ..billing.official_prices import openrouter_prices

    return await openrouter_prices(refresh=refresh)


@router.get("/financials")
async def admin_financials(
    month: str = Query(..., pattern="^\\d{4}-\\d{2}$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Per-tenant monthly finance rows + rollups (revenue, collected, infra)."""
    from .service import list_financials

    return await list_financials(db, month, limit=limit, offset=offset)


@router.patch("/financials/{tenant_id}")
async def admin_patch_finance(
    tenant_id: str,
    month: str = Query(..., pattern="^\\d{4}-\\d{2}$"),
    body: FinancePatchIn | None = None,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from .service import patch_finance

    body = body or FinancePatchIn()
    try:
        return await patch_finance(
            db, tenant_id, month,
            status=body.status,
            collected_cents=body.collected_cents,
            adjustments=body.adjustments,
            note=body.note,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/financials/recompute")
async def admin_recompute_financials(
    month: str = Query(..., pattern="^\\d{4}-\\d{2}$"),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Upsert month rows (keep admin edits) and return how many tenants were
    included."""
    from .service import ensure_finance_rows

    rows = await ensure_finance_rows(db, month)
    return {"month": month, "tenants": rows}


@router.get("/audit-requests")
async def admin_audit_requests(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100000),
    q: str | None = Query(None, max_length=200),
    status: str | None = Query(None, max_length=24),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Leads received from the public audit form webhook."""
    from ..audit.service import list_audit_requests

    return await list_audit_requests(
        db, limit=limit, offset=offset, q=q, status=status
    )


@router.post("/audit-requests/{lead_id}/run")
async def admin_run_audit_request(
    lead_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Queue a lead for a fresh audit run by the audit worker."""
    from ..audit.service import reset_audit_request, serialize_audit_request

    row = await reset_audit_request(db, lead_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit request not found")
    return serialize_audit_request(row)


@router.post("/audit-requests/{lead_id}/resend")
async def admin_resend_audit_report(
    lead_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Re-queue the existing PDF report email for this lead."""
    from ..audit.service import resend_audit_report, serialize_audit_request

    try:
        row, queued = await resend_audit_report(db, lead_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Audit request not found")
    return {**serialize_audit_request(row), "email_queued": queued}


@router.get("/audit-requests/{lead_id}/report")
async def admin_download_audit_report(
    lead_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Download the stored PDF audit report."""
    from ..audit.service import get_audit_report_pdf

    try:
        result = await get_audit_report_pdf(db, lead_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if result is None:
        raise HTTPException(status_code=404, detail="Audit request not found")
    data, filename = result
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/notifications")
async def admin_notifications(
    unread: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from .models import PlatformOperator
    from .service import list_admin_notifications

    op = (
        await db.execute(
            _select(PlatformOperator).where(PlatformOperator.username == _admin.get("username"))
        )
    ).scalar_one_or_none()
    return await list_admin_notifications(db, op.id if op else "", unread_only=unread, limit=limit)


@router.post("/notifications/read-all")
async def admin_notifications_read_all(
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from .models import PlatformOperator
    from .service import mark_admin_notifications_read

    op = (
        await db.execute(
            _select(PlatformOperator).where(PlatformOperator.username == _admin.get("username"))
        )
    ).scalar_one_or_none()
    marked = await mark_admin_notifications_read(db, op.id if op else "")
    return {"marked": marked}


@router.post("/notifications/cleanup")
async def admin_notifications_cleanup(
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Remove older copies of identical notifications, keeping the newest."""
    from .models import PlatformOperator
    from .service import deduplicate_admin_notifications

    op = (
        await db.execute(
            _select(PlatformOperator).where(PlatformOperator.username == _admin.get("username"))
        )
    ).scalar_one_or_none()
    removed = await deduplicate_admin_notifications(db, op.id if op else "")
    return {"removed": removed}


@router.post("/notifications/{notification_id}/read")
async def admin_notification_read(
    notification_id: str,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from .models import PlatformOperator
    from .service import mark_admin_notifications_read

    op = (
        await db.execute(
            _select(PlatformOperator).where(PlatformOperator.username == _admin.get("username"))
        )
    ).scalar_one_or_none()
    marked = await mark_admin_notifications_read(db, op.id if op else "", notification_ids=[notification_id])
    if marked == 0:
        raise HTTPException(status_code=404, detail="Notification not found or already read")
    return {"marked": marked}


@router.get("/search")
async def admin_global_search(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(8, ge=1, le=25),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Metadata-only global search (tenants, operators, models, plans, jobs,
    audit log). Read-only; never searches bodies or secrets."""
    from .service import admin_search

    return await admin_search(db, q, limit=limit)


@router.get("/config-health")
async def admin_config_health(_admin=Depends(require_admin)):
    """Ops-facing configuration health: which API keys/env flags are present.

    Read-only and value-free: only presence/quality status (missing,
    placeholder, or set with length) — never the secret itself. Grouped so
    an operator can spot a missing integration at a glance.
    """
    from ...database import async_session
    from sqlalchemy import func, text as _text

    def secret_status(value: str) -> tuple[bool, str]:
        v = (value or "").strip()
        if not v:
            return False, "missing"
        if not _secret_ok(v):
            return False, "placeholder"
        return True, f"set(len={len(v)})"

    def item(key: str, value: str) -> dict:
        ok, hint = secret_status(value)
        return {"key": key, "ok": ok, "hint": hint}

    env_groups = [
        {"group": "Security", "items": [
            item("JWT_SECRET", settings.JWT_SECRET),
            item("CHANNEL_ENCRYPTION_KEY", settings.CHANNEL_ENCRYPTION_KEY),
            item("EMAIL_UNSUBSCRIBE_SECRET", settings.EMAIL_UNSUBSCRIBE_SECRET),
        ]},
        {"group": "Email", "items": [
            item("RESEND_API_KEY", settings.RESEND_API_KEY),
            item("RESEND_FROM", settings.RESEND_FROM),
            item("RESEND_WEBHOOK_SECRET", settings.RESEND_WEBHOOK_SECRET),
        ]},
        {"group": "Google", "items": [
            item("GOOGLE_CLIENT_ID", settings.GOOGLE_CLIENT_ID),
            item("GOOGLE_CLIENT_SECRET", settings.GOOGLE_CLIENT_SECRET),
            item("GOOGLE_PLACES_API_KEY", settings.GOOGLE_PLACES_API_KEY),
            item("GOOGLE_REVIEWS_REDIRECT_URI", settings.GOOGLE_REVIEWS_REDIRECT_URI),
        ]},
        {"group": "Meta / WhatsApp", "items": [
            item("META_APP_ID", settings.META_APP_ID),
            item("META_APP_SECRET", settings.META_APP_SECRET),
            item("META_WEBHOOK_VERIFY_TOKEN", settings.META_WEBHOOK_VERIFY_TOKEN),
            item("META_WHATSAPP_CONFIG_ID", settings.META_WHATSAPP_CONFIG_ID),
            item("META_SOLUTION_ID", settings.META_SOLUTION_ID),
            item("META_FACEBOOK_CONNECT_ENABLED", "true" if settings.META_FACEBOOK_CONNECT_ENABLED else ""),
            item("META_INSTAGRAM_CONNECT_ENABLED", "true" if settings.META_INSTAGRAM_CONNECT_ENABLED else ""),
            item("META_WHATSAPP_CONNECT_ENABLED", "true" if settings.META_WHATSAPP_CONNECT_ENABLED else ""),
        ]},
        {"group": "X (Twitter)", "items": [
            item("X_CONNECT_ENABLED", "true" if settings.X_CONNECT_ENABLED else ""),
        ]},
        {"group": "Storage (GCS / ADC)", "items": [
            item("GCS_PUBLIC_BUCKET", settings.GCS_PUBLIC_BUCKET),
            item("GCS_PRIVATE_BUCKET", settings.GCS_PRIVATE_BUCKET),
            item("GCS_ARCHIVE_BUCKET", settings.GCS_ARCHIVE_BUCKET),
            item("GCS_BACKUP_BUCKET", settings.GCS_BACKUP_BUCKET),
        ]},
    ]

    # DB-backed checks (best-effort; never fail the endpoint).
    db_checks: list[dict] = []
    async with async_session() as db:
        try:
            llm_count = (await db.execute(_select(func.count()).select_from(_text("llm_provider_configs")))).scalar() or 0
            db_checks.append({
                "key": "llm_provider_configs (rows)",
                "ok": int(llm_count) > 0,
                "hint": f"{int(llm_count)} provider row(s) configured",
            })
        except Exception:
            db_checks.append({"key": "llm_provider_configs (rows)", "ok": False, "hint": "query failed"})

        try:
            dead_7d = (
                await db.execute(
                    _select(func.count())
                    .select_from(_text("email_outbox"))
                    .where(
                        _text("status = 'dead'"),
                        _text("created_at >= now() - interval '7 days'"),
                    )
                )
            ).scalar() or 0
            db_checks.append({
                "key": "email_outbox dead (7d)",
                "ok": int(dead_7d) == 0,
                "hint": f"{int(dead_7d)} permanently failed row(s) in the last 7 days",
            })
        except Exception:
            db_checks.append({"key": "email_outbox dead (7d)", "ok": False, "hint": "query failed"})

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "groups": env_groups + [{"group": "Database", "items": db_checks}],
    }


@router.get("/google-readiness")
async def admin_google_readiness(
    _admin=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Aggregate Google Business Profile readiness for operators.

    Carries counts only: no tenant ids, names, tokens, or secret values. Each
    query returns a fixed-size aggregate, so the screen stays cheap as the
    fleet grows. The join is coverage-only — how many locations have a
    verification record — not a per-tenant listing.
    """
    from sqlalchemy import func, or_

    from ..channels.models import Channel, VerificationRecord

    google = Channel.platform == "google_reviews"
    has_token = or_(
        Channel.access_token.is_not(None),
        Channel.refresh_token.is_not(None),
    ).label("has_token")

    channel_status: dict[str, int] = {}
    with_tokens = active_with_tokens = 0
    for row_status, token_present, count in (
        await db.execute(
            select(Channel.status, has_token, func.count())
            .where(google)
            .group_by(Channel.status, has_token)
        )
    ).all():
        name = str(row_status)
        channel_status[name] = channel_status.get(name, 0) + int(count)
        if token_present:
            with_tokens += int(count)
            if name == "active":
                active_with_tokens += int(count)
    total_channels = sum(channel_status.values())
    active_channels = channel_status.get("active", 0)
    active_without_tokens = active_channels - active_with_tokens

    accounts = int(
        (
            await db.execute(
                select(func.count(func.distinct(Channel.platform_user_id)))
                .where(google)
            )
        ).scalar()
        or 0
    )
    missing_verification = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Channel)
                .outerjoin(
                    VerificationRecord,
                    VerificationRecord.channel_id == Channel.id,
                )
                .where(google, VerificationRecord.id.is_(None))
            )
        ).scalar()
        or 0
    )

    verification_status = {
        str(row_status or "unstarted"): int(count)
        for row_status, count in (
            await db.execute(
                select(VerificationRecord.status, func.count())
                .join(Channel, Channel.id == VerificationRecord.channel_id)
                .where(google)
                .group_by(VerificationRecord.status)
            )
        ).all()
    }
    awaiting = sum(
        count
        for row_status, count in verification_status.items()
        if row_status in {
            "unstarted", "pending", "requested", "required",
            "under_review", "guidelines", "ownership_conflict",
        }
    )

    stale_cutoff = datetime.now(timezone.utc) - timedelta(
        days=STALE_VERIFICATION_DAYS
    )
    stale_pending = int(
        (
            await db.execute(
                select(func.count())
                .select_from(VerificationRecord)
                .join(Channel, Channel.id == VerificationRecord.channel_id)
                .where(
                    google,
                    VerificationRecord.status.in_(("pending", "requested")),
                    VerificationRecord.updated_at < stale_cutoff,
                )
            )
        ).scalar()
        or 0
    )

    config = {
        "oauth_configured": (
            _secret_ok(settings.GOOGLE_CLIENT_ID)
            and _secret_ok(settings.GOOGLE_CLIENT_SECRET)
        ),
        "redirect_configured": _secret_ok(settings.GOOGLE_REVIEWS_REDIRECT_URI),
        "places_key_configured": _secret_ok(settings.GOOGLE_PLACES_API_KEY),
    }

    alerts: list[dict] = []
    if not config["oauth_configured"]:
        alerts.append({
            "level": "critical",
            "key": "google_oauth",
            "message": (
                "Google OAuth client is not configured; connect, create, and "
                "sync are unavailable."
            ),
        })
    if not config["redirect_configured"]:
        alerts.append({
            "level": "warning",
            "key": "google_redirect",
            "message": (
                "GOOGLE_REVIEWS_REDIRECT_URI is missing; the OAuth callback "
                "cannot complete."
            ),
        })
    if not config["places_key_configured"]:
        alerts.append({
            "level": "info",
            "key": "places_key",
            "message": (
                "Places API key is missing; service-area lookup and map "
                "enrichment are skipped. Location creation is unaffected."
            ),
        })
    if total_channels == 0:
        alerts.append({
            "level": "info",
            "key": "no_locations",
            "message": "No Google Business Profile locations are connected yet.",
        })
    if active_without_tokens > 0:
        alerts.append({
            "level": "warning",
            "key": "missing_tokens",
            "message": (
                f"{active_without_tokens} active Google location(s) have no "
                "stored OAuth token and cannot call Google."
            ),
        })
    if missing_verification > 0:
        alerts.append({
            "level": "warning",
            "key": "verification_coverage",
            "message": (
                f"{missing_verification} Google location(s) have no "
                "verification record; reminders will not reach them."
            ),
        })
    if stale_pending > 0:
        alerts.append({
            "level": "warning",
            "key": "stale_verification",
            "message": (
                f"{stale_pending} verification request(s) have been pending "
                f"for more than {STALE_VERIFICATION_DAYS} days."
            ),
        })

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "config": config,
        "channels": {
            "total": total_channels,
            "active": active_channels,
            "inactive": total_channels - active_channels,
            "with_tokens": with_tokens,
            "active_without_tokens": active_without_tokens,
            "accounts": accounts,
            "missing_verification_record": missing_verification,
            "by_status": channel_status,
        },
        "verifications": {
            "by_status": verification_status,
            "awaiting": awaiting,
            "verified": int(verification_status.get("verified", 0)),
            "failed": int(verification_status.get("failed", 0)),
            "stale_pending": stale_pending,
        },
        "alerts": alerts,
    }


@router.get("/plans", response_model=list[PlanOut])
async def list_plans(_admin=Depends(require_admin)):
    from ...database import async_session

    async with async_session() as db:
        rows = (
            await db.execute(_select(Plan).order_by(Plan.sort_order, Plan.name))
        ).scalars().all()
        return [
            PlanOut(
                id=r.id, slug=r.slug, name=r.name, description=r.description,
                price_cents=r.price_cents, included_credit_cents=r.included_credit_cents,
                max_channels=r.max_channels, max_messages_per_month=r.max_messages_per_month,
                max_locations=r.max_locations,
                max_team_members=r.max_team_members,
                max_regenerations_day=r.max_regenerations_day,
                max_quick_research_month=r.max_quick_research_month,
                max_deep_research_month=r.max_deep_research_month,
                x_limits=r.x_limits or {},
                features=r.features or {}, is_active=r.is_active,
                is_public=bool(r.is_public), sort_order=r.sort_order,
            )
            for r in rows
        ]


@router.post("/plans", response_model=PlanOut, status_code=status.HTTP_201_CREATED)
async def create_plan(body: PlanCreate, _admin=Depends(require_admin)):
    from ...database import async_session

    async with async_session() as db:
        existing = (
            await db.execute(_select(Plan).where(Plan.slug == body.slug))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="Plan slug already exists.")
        try:
            from ..channels.x.budget import sanitize_x_limits

            clean_x_limits = sanitize_x_limits(body.x_limits)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        plan = Plan(
            slug=body.slug, name=body.name, description=body.description,
            price_cents=body.price_cents, included_credit_cents=body.included_credit_cents,
            max_channels=body.max_channels, max_messages_per_month=body.max_messages_per_month,
            max_locations=body.max_locations,
            max_team_members=body.max_team_members,
            max_regenerations_day=body.max_regenerations_day,
            max_quick_research_month=body.max_quick_research_month,
            max_deep_research_month=body.max_deep_research_month,
            x_limits=clean_x_limits,
            features=sanitize_features(body.features), is_active=body.is_active,
            is_public=body.is_public, sort_order=body.sort_order,
        )
        db.add(plan)
        await db.commit()
        await db.refresh(plan)
        return PlanOut(
            id=plan.id, slug=plan.slug, name=plan.name, description=plan.description,
            price_cents=plan.price_cents, included_credit_cents=plan.included_credit_cents,
            max_channels=plan.max_channels, max_messages_per_month=plan.max_messages_per_month,
            max_quick_research_month=plan.max_quick_research_month,
            max_deep_research_month=plan.max_deep_research_month,
            x_limits=plan.x_limits or {},
            features=plan.features or {}, is_active=plan.is_active,
            is_public=bool(plan.is_public), sort_order=plan.sort_order,
        )


@router.patch("/plans/{plan_id}", response_model=PlanOut)
async def update_plan(plan_id: str, body: PlanUpdate, _admin=Depends(require_admin)):
    from ...database import async_session

    async with async_session() as db:
        plan = await db.get(Plan, plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Plan not found.")
        if body.name is not None:
            plan.name = body.name
        if body.description is not None:
            plan.description = body.description
        if body.price_cents is not None:
            plan.price_cents = body.price_cents
        if body.included_credit_cents is not None:
            plan.included_credit_cents = body.included_credit_cents
        if "max_channels" in body.model_fields_set:
            plan.max_channels = body.max_channels
        if "max_messages_per_month" in body.model_fields_set:
            plan.max_messages_per_month = body.max_messages_per_month
        if "max_locations" in body.model_fields_set:
            plan.max_locations = body.max_locations
        if "max_team_members" in body.model_fields_set:
            plan.max_team_members = body.max_team_members
        if "max_regenerations_day" in body.model_fields_set:
            plan.max_regenerations_day = body.max_regenerations_day
        if "max_quick_research_month" in body.model_fields_set:
            plan.max_quick_research_month = body.max_quick_research_month
        if "max_deep_research_month" in body.model_fields_set:
            plan.max_deep_research_month = body.max_deep_research_month
        if body.x_limits is not None:
            from ..channels.x.budget import sanitize_x_limits

            try:
                plan.x_limits = sanitize_x_limits(body.x_limits)
            except ValueError as exc:
                await db.rollback()
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if body.features is not None:
            plan.features = sanitize_features(body.features)
        if body.is_active is not None:
            plan.is_active = body.is_active
        if body.is_public is not None:
            plan.is_public = body.is_public
        if body.sort_order is not None:
            plan.sort_order = body.sort_order
        await db.commit()
        await db.refresh(plan)
        return PlanOut(
            id=plan.id, slug=plan.slug, name=plan.name, description=plan.description,
            price_cents=plan.price_cents, included_credit_cents=plan.included_credit_cents,
            max_channels=plan.max_channels, max_messages_per_month=plan.max_messages_per_month,
            max_locations=plan.max_locations,
            max_team_members=plan.max_team_members,
            max_regenerations_day=plan.max_regenerations_day,
            max_quick_research_month=plan.max_quick_research_month,
            max_deep_research_month=plan.max_deep_research_month,
            x_limits=plan.x_limits or {},
            features=plan.features or {}, is_active=plan.is_active,
            is_public=bool(plan.is_public), sort_order=plan.sort_order,
        )


@router.get("/tenants/{tenant_id}/ai-facts")
async def admin_get_ai_facts(tenant_id: str, _admin=Depends(require_admin)):
    """Exactly what the assistant's fact tool can answer, for support."""
    from ...database import async_session
    from ..profile.facts_store import get_facts

    async with async_session() as db:
        return await get_facts(db, tenant_id)


@router.post("/tenants/{tenant_id}/ai-facts/rebuild")
async def admin_rebuild_ai_facts(tenant_id: str, _admin=Depends(require_admin)):
    """Rebuild the facts row now (hours/services/profile changed)."""
    from ...database import async_session
    from ..profile.facts_store import rebuild_facts

    async with async_session() as db:
        facts = await rebuild_facts(db, tenant_id)
        return {
            "tenant_id": tenant_id,
            "updated_at": facts.get("generated_at"),
            "locations": len(facts.get("locations") or []),
            "services_offered": len((facts.get("services") or {}).get("offered") or []),
            "team": len(facts.get("team") or []),
        }


@router.get("/pricing")
async def admin_list_pricing(db: AsyncSession = Depends(get_db), _admin=Depends(require_admin)):
    """The billable rate card: every editable unit with its effective price."""
    from ..billing.pricing import list_rates

    return await list_rates(db)


class PricingRateIn(BaseModel):
    kind: str = Field(min_length=1, max_length=24)
    # A provider family or a ``provider:model`` exact override key.
    key: str = Field(default="default", max_length=120)
    unit_price_cents: float = Field(ge=0, le=1_000_000)


@router.post("/pricing/official/sync")
async def admin_sync_official_pricing(
    refresh: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
):
    """Apply official OpenRouter prices to configured OpenRouter models.

    Exact per-model overrides are saved in one transaction; unconfigured
    models are not created. Models missing from the official list are
    returned so the operator can price them manually.
    """
    from ..billing.official_prices import sync_configured_openrouter_rates

    result = await sync_configured_openrouter_rates(db, refresh=refresh)
    if result.get("updated"):
        try:
            from .models import AdminAuditLog

            db.add(AdminAuditLog(
                operator_id=_admin.get("operator_id"),
                operator_username=_admin.get("username"),
                action="pricing.official_sync",
                method="POST",
                path="/api/v1/admin/pricing/official/sync",
                status_code=200,
                detail=(
                    f"Synced {result['updated']} OpenRouter model(s) from "
                    f"official prices; missing={len(result.get('missing') or [])}"
                )[:500],
            ))
            await db.commit()
        except Exception as e:  # noqa: BLE001 - audit failure must not undo sync
            logger.warning("Official pricing sync audit failed: %s", e)
    return result


@router.put("/pricing")
async def admin_save_pricing(
    body: PricingRateIn,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_admin),
):
    """Set one rate. Applies to the next metered call, no restart.

    The unit is fixed by ``kind``: cents per 1M tokens for LLM/embedding
    input and output, cents per audio minute for ASR, cents per 1k characters
    for TTS. A ``provider:model`` key sets an exact per-model override; a
    family key sets the fallback for every model in the family.
    """
    from ..billing.pricing import (
        ASR_MINUTE_COST,
        EMBED_INPUT,
        LLM_INPUT,
        LLM_OUTPUT,
        TTS_KCHAR_COST,
        model_rate,
        rate,
        save_rate,
    )

    previous = (
        model_rate(body.kind, body.key)
        if (
            body.kind in (
                LLM_INPUT, LLM_OUTPUT, EMBED_INPUT,
                ASR_MINUTE_COST, TTS_KCHAR_COST,
            )
        ) and ":" in body.key
        else rate(body.kind, body.key)
    )
    try:
        saved = await save_rate(db, body.kind, body.key, body.unit_price_cents)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Every rate change is recorded: the price decides what tenants are billed,
    # so "who changed it, from what to what" must be answerable later.
    try:
        from .models import AdminAuditLog

        db.add(
            AdminAuditLog(
                operator_id=_admin.get("operator_id"),
                operator_username=_admin.get("username"),
                action="pricing.update",
                method="PUT",
                path="/api/v1/admin/pricing",
                status_code=200,
                detail=(
                    f"{body.kind}/{body.key}: {previous} -> {body.unit_price_cents} cents"
                )[:500],
            )
        )
        await db.commit()
    except Exception as e:  # noqa: BLE001 - an audit failure must not undo the rate
        logger.warning("Audit log write failed: %s", e)
    return saved


@router.get("/tenants/{tenant_id}/subscription", response_model=SubscriptionOut)
async def get_tenant_subscription(tenant_id: str, _admin=Depends(require_admin)):
    from ...database import async_session

    async with async_session() as db:
        sub = (
            await db.execute(
                _select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if sub is None:
            raise HTTPException(status_code=404, detail="No subscription for this tenant.")
        plan = await db.get(Plan, sub.plan_id)
        return SubscriptionOut(
            id=sub.id, tenant_id=sub.tenant_id, plan_id=sub.plan_id,
            plan_slug=plan.slug if plan else None,
            plan_name=plan.name if plan else None,
            status=sub.status, period_start=sub.period_start, period_end=sub.period_end,
            granted_by=sub.granted_by, granted_until=sub.granted_until,
            features_override=dict(sub.features_override or {}),
        )


@router.post("/tenants/{tenant_id}/grant-plan", response_model=SubscriptionOut)
async def grant_plan(
    tenant_id: str,
    body: GrantPlanIn,
    _admin=Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    from ..billing import service as billing_service
    from ..billing.budget import sync_balance

    try:
        result = await billing_service.apply_plan_change(
            tenant_id,
            body.plan_slug,
            granted_until=body.granted_until,
            note=body.note,
            created_by=_admin.get("username") or "admin",
            idempotency_key=body.idempotency_key,
            db=db,
        )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=404 if "not found" in str(exc).lower() else 400,
            detail=str(exc),
        ) from exc

    if result["granted_credit_cents"] > 0:
        synced = await sync_balance(tenant_id, result["balance_cents"])
        if not synced:
            logger.warning(
                "Plan grant committed; Redis mirror sync failed: tenant=%s balance=%s¢",
                tenant_id,
                result["balance_cents"],
            )
    sub = (
        await db.execute(
            _select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).scalar_one()
    return SubscriptionOut(
        id=sub.id,
        tenant_id=sub.tenant_id,
        plan_id=sub.plan_id,
        plan_slug=result["plan_slug"],
        plan_name=result["plan_name"],
        status=sub.status,
        period_start=sub.period_start,
        period_end=sub.period_end,
        granted_by=sub.granted_by,
        granted_until=sub.granted_until,
        features_override=dict(sub.features_override or {}),
        granted_credit_cents=result["granted_credit_cents"],
        balance_cents=result["balance_cents"],
        duplicate=result["duplicate"],
    )


def _subscription_out(sub, plan=None, *, email: str | None = None, **extra) -> SubscriptionOut:
    """One serializer for every admin endpoint that returns a subscription."""
    return SubscriptionOut(
        id=sub.id,
        tenant_id=sub.tenant_id,
        plan_id=sub.plan_id,
        email=email,
        plan_slug=getattr(plan, "slug", None),
        plan_name=getattr(plan, "name", None),
        status=sub.status,
        period_start=sub.period_start,
        period_end=sub.period_end,
        interval_months=sub.interval_months,
        paid_amount_cents=int(sub.paid_amount_cents or 0),
        auto_renew=bool(sub.auto_renew),
        cancel_at_period_end=bool(sub.cancel_at_period_end),
        payment_method=sub.payment_method,
        last_payment_reference=sub.last_payment_reference,
        granted_by=sub.granted_by,
        granted_until=sub.granted_until,
        features_override=dict(sub.features_override or {}),
        credit_allowance_cents=int(sub.credit_allowance_cents or 0),
        **extra,
    )


def _term_out(term) -> SubscriptionTermOut:
    return SubscriptionTermOut(
        id=term.id,
        tenant_id=term.tenant_id,
        plan_slug=term.plan_slug,
        plan_name=term.plan_name,
        months=term.months,
        amount_cents=term.amount_cents,
        monthly_amount_cents=term.monthly_amount_cents,
        credit_allowance_cents=int(term.credit_allowance_cents or 0),
        period_start=term.period_start,
        period_end=term.period_end,
        payment_method=term.payment_method,
        payment_reference=term.payment_reference,
        note=term.note,
        created_by=term.created_by,
        created_at=term.created_at,
    )


@router.post("/tenants/{tenant_id}/subscription-term", response_model=SubscriptionTermOut)
async def admin_assign_subscription_term(
    tenant_id: str,
    body: SubscriptionTermIn,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Record a wire-transfer payment and give the tenant that paid term.

    The term extends the current period_end when it has not lapsed. The amount
    is stored once and split across the covered months in the term history.
    """
    from ..billing import service as billing_service
    from ..billing.budget import sync_balance

    try:
        result = await billing_service.assign_subscription_term(
            db,
            tenant_id,
            plan_slug=body.plan_slug,
            months=body.months,
            amount_cents=body.amount_cents,
            credit_allowance_cents=body.credit_allowance_cents,
            payment_method=body.payment_method,
            payment_reference=body.payment_reference,
            note=body.note,
            created_by=_admin.get("username") or "admin",
            idempotency_key=body.idempotency_key,
            start_at=body.start_at,
        )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if result["granted_credit_cents"] > 0:
        synced = await sync_balance(tenant_id, result["balance_cents"])
        if not synced:
            logger.warning(
                "Term committed; Redis mirror sync failed: tenant=%s balance=%s¢",
                tenant_id,
                result["balance_cents"],
            )
    return _term_out(result["term"])


@router.get(
    "/tenants/{tenant_id}/subscription-terms",
    response_model=list[SubscriptionTermOut],
)
async def admin_subscription_terms(
    tenant_id: str,
    limit: int = Query(50, ge=1, le=200),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Term history, newest first: what was paid, when, and for how long."""
    from ..billing.models import TenantSubscriptionTerm

    rows = (
        await db.execute(
            _select(TenantSubscriptionTerm)
            .where(TenantSubscriptionTerm.tenant_id == tenant_id)
            .order_by(TenantSubscriptionTerm.period_start.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [_term_out(row) for row in rows]


@router.get(
    "/tenants/{tenant_id}/subscription-detail",
    response_model=SubscriptionDetailOut,
)
async def admin_subscription_detail(
    tenant_id: str,
    snapshot_limit: int = Query(120, ge=1, le=2000),
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Everything the subscription page needs in one read-only call.

    ``snapshot_limit`` bounds the month-by-month credit log (one row per
    month of every term); the page asks for more when the admin expands it.
    """
    from ..billing.entitlements import get_entitlements
    from ..billing.models import TenantSubscriptionSnapshot, TenantSubscriptionTerm
    from ..users.models import User

    user = await db.get(User, tenant_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")

    ent = await get_entitlements(tenant_id, db)
    sub = (
        await db.execute(
            _select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    rows = (
        await db.execute(
            _select(TenantSubscriptionTerm)
            .where(TenantSubscriptionTerm.tenant_id == tenant_id)
            .order_by(TenantSubscriptionTerm.period_start.desc())
        )
    ).scalars().all()

    active_term = None
    if sub is not None and sub.period_end is not None:
        for row in rows:
            if row.period_start <= sub.period_end:
                active_term = row
                break

    snapshots = (
        await db.execute(
            _select(TenantSubscriptionSnapshot)
            .where(TenantSubscriptionSnapshot.tenant_id == tenant_id)
            .order_by(TenantSubscriptionSnapshot.month_start.desc())
            .limit(snapshot_limit)
        )
    ).scalars().all()

    return SubscriptionDetailOut(
        tenant_id=tenant_id,
        email=user.email,
        plan_slug=ent.plan_slug,
        plan_name=ent.plan_name,
        plan_price_cents=0,
        plan_included_credit_cents=ent.included_credit_cents,
        features=ent.features,
        subscription=(
            _subscription_out(sub, await db.get(Plan, sub.plan_id), email=user.email)
            if sub is not None
            else None
        ),
        terms=[_term_out(row) for row in rows],
        active_term=(_term_out(active_term) if active_term is not None else None),
        grace_days=(
            int((await admin_service.get_platform_config(db)).subscription_grace_days)
        ),
        snapshots=[
            {
                "id": s.id,
                "term_id": s.term_id,
                "month_start": s.month_start.isoformat() if s.month_start else None,
                "month_end": s.month_end.isoformat() if s.month_end else None,
                "allowance_cents": int(s.allowance_cents or 0),
                "spent_cents": int(s.spent_cents or 0),
                "leftover_cents": int(s.leftover_cents or 0),
                "balance_after_cents": int(s.balance_after_cents or 0),
            }
            for s in snapshots
        ],
    )


@router.post("/tenants/{tenant_id}/subscription-status", response_model=SubscriptionOut)
async def admin_set_subscription_status(
    tenant_id: str,
    body: SubscriptionStatusIn,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Cancel (runs to period_end), expire now, or reactivate a subscription."""
    from ..billing import service as billing_service

    try:
        sub = await billing_service.set_subscription_status(
            db,
            tenant_id,
            status=body.status,
            cancel_at_period_end=body.cancel_at_period_end,
        )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    plan = await db.get(Plan, sub.plan_id)
    return _subscription_out(sub, plan)


@router.post("/tenants/{tenant_id}/subscription-allowance", response_model=SubscriptionOut)
async def admin_update_subscription_allowance(
    tenant_id: str,
    body: SubscriptionAllowanceIn,
    _admin: dict = Depends(require_admin),
    _rate_limit: None = Depends(admin_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """Change the monthly AI-credit allowance (applies from the next month)."""
    from ..billing import service as billing_service

    try:
        sub, granted = await billing_service.update_subscription_allowance(
            db,
            tenant_id,
            allowance_cents=body.allowance_cents,
            note=body.note,
            created_by=_admin.get("username") or "admin",
            apply_now=body.apply_now,
        )
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    plan = await db.get(Plan, sub.plan_id)
    if granted:
        # The Redis mirror is a cache of the wallet; refresh it after the commit
        # so a budget check cannot read the pre-grant balance.
        from ..billing.budget import sync_balance
        from ..billing.units import cents_to_micro, micro_to_cents_floor, wallet_micro_usd
        from ..users.models import User

        user = await db.get(User, tenant_id)
        balance_micro = wallet_micro_usd(user) if user else cents_to_micro(granted)
        await sync_balance(tenant_id, micro_to_cents_floor(balance_micro))
    return _subscription_out(sub, plan, granted_credit_cents=granted)


@router.put("/tenants/{tenant_id}/features", response_model=SubscriptionOut)
async def set_tenant_features(
    tenant_id: str, body: TenantFeaturesIn, _admin=Depends(require_admin)
):
    """Replace a tenant's per-feature overrides.

    Each key: true forces the feature on, false forces it off, null removes
    the key so the plan value applies again. Unknown keys are dropped.
    Sending {} clears the tenant back to pure plan inheritance (and off the
    Special list).
    """
    from ...database import async_session
    from ..billing.entitlements import get_effective_plan
    from ..billing.features import FEATURE_KEYS

    async with async_session() as db:
        sub = (
            await db.execute(
                _select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if sub is None:
            from ..users.models import User

            if await db.get(User, tenant_id) is None:
                raise HTTPException(status_code=404, detail="Tenant not found.")
            plan, _, _, _, _ = await get_effective_plan(tenant_id, db)
            if plan is None:
                raise HTTPException(status_code=404, detail="Tenant not found.")
            sub = TenantSubscription(
                tenant_id=tenant_id,
                plan_id=plan.id,
                status="active",
                granted_by=_admin.get("username") or "admin",
            )
            db.add(sub)
        cleaned: dict[str, bool] = {}
        for key, value in (body.features or {}).items():
            if key not in FEATURE_KEYS:
                continue
            if value is None:
                continue
            cleaned[key] = bool(value)
        sub.features_override = cleaned
        await db.commit()
        await db.refresh(sub)
        plan = await db.get(Plan, sub.plan_id)
        return SubscriptionOut(
            id=sub.id, tenant_id=sub.tenant_id, plan_id=sub.plan_id,
            plan_slug=plan.slug if plan else None,
            plan_name=plan.name if plan else None,
            status=sub.status, period_start=sub.period_start,
            period_end=sub.period_end,
            granted_by=sub.granted_by, granted_until=sub.granted_until,
            features_override=dict(sub.features_override or {}),
        )


@router.get("/tenants/{tenant_id}/entitlements")
async def get_tenant_entitlements(tenant_id: str, _admin=Depends(require_admin)):
    from ..billing.entitlements import get_entitlements
    from ..billing.models import TenantSubscription
    from ...database import async_session

    async with async_session() as db:
        ent = await get_entitlements(tenant_id, db)
        sub = (
            await db.execute(
                _select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        return {
            "plan_slug": ent.plan_slug,
            "plan_name": ent.plan_name,
            "status": ent.status,
            "max_channels": ent.max_channels,
            "max_messages_per_month": ent.max_messages_per_month,
            "included_credit_cents": ent.included_credit_cents,
            "features": ent.features,
            "plan_features": ent.plan_features,
            "features_override": ent.features_override,
            "promo_active": ent.promo_active,
            "granted_by": ent.granted_by,
            "granted_until": ent.granted_until.isoformat() if ent.granted_until else None,
            "subscription": None if sub is None else {
                "status": sub.status,
                "period_start": sub.period_start.isoformat() if sub.period_start else None,
                "period_end": sub.period_end.isoformat() if sub.period_end else None,
                "interval_months": sub.interval_months,
                "paid_amount_cents": int(sub.paid_amount_cents or 0),
                "auto_renew": bool(sub.auto_renew),
                "cancel_at_period_end": bool(sub.cancel_at_period_end),
                "payment_method": sub.payment_method,
                "last_payment_reference": sub.last_payment_reference,
            },
        }


# ---------------------------------------------------------------------------
# Per-tenant X (Twitter) usage metering + limits
# ---------------------------------------------------------------------------


class TenantXLimitsIn(BaseModel):
    """Admin-set X caps for one tenant.

    ``limits`` values are absolute monthly caps (null = unlimited for that
    action); ``bonuses`` are additive top-ups ("give them 20 more DMs this
    month" — bonuses persist across plan changes like message_bonus);
    ``clear_limits`` removes override keys so the plan value applies again.
    Only actions named here change; everything else inherits untouched.
    """

    limits: dict[str, int | None] = {}
    bonuses: dict[str, int] = {}
    clear_limits: list[str] = []


@router.get("/tenants/{tenant_id}/x-usage")
async def get_tenant_x_usage(tenant_id: str, _admin=Depends(require_admin)):
    """This tenant's X usage vs effective limits, with limit provenance."""
    from ...database import async_session
    from ..channels.x.budget import usage_summary
    from ..users.models import User

    async with async_session() as db:
        if await db.get(User, tenant_id) is None:
            raise HTTPException(status_code=404, detail="Tenant not found.")
        return await usage_summary(db, tenant_id)


@router.put("/tenants/{tenant_id}/x-usage/limits")
async def set_tenant_x_limits(
    tenant_id: str, body: TenantXLimitsIn, _admin=Depends(require_admin)
):
    """Set/clear one tenant's absolute X caps and/or bonus actions.

    Mirrors the features-override endpoint: a tenant with no subscription row
    gets one on the effective plan so the override has somewhere to live.
    """
    from ...database import async_session
    from ..billing.entitlements import get_effective_plan
    from ..channels.x.budget import (
        ACTION_SPECS,
        sanitize_x_bonus,
        sanitize_x_limits,
        usage_summary,
    )
    from ..users.models import User

    try:
        clean_limits = sanitize_x_limits(body.limits)
        clean_bonuses = sanitize_x_bonus(body.bonuses)
        for key in body.clear_limits:
            if key not in ACTION_SPECS:
                raise ValueError(f"Unknown X action: {key}")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async with async_session() as db:
        if await db.get(User, tenant_id) is None:
            raise HTTPException(status_code=404, detail="Tenant not found.")
        sub = (
            await db.execute(
                _select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if sub is None:
            plan, _s, _b, _u, _o = await get_effective_plan(tenant_id, db)
            sub = TenantSubscription(
                tenant_id=tenant_id,
                plan_id=plan.id,
                status="active",
                granted_by=_admin.get("username") or "admin",
            )
            db.add(sub)
            await db.flush()
        overrides = dict(sub.x_limits_override or {})
        for key in body.clear_limits:
            overrides.pop(key, None)
        overrides.update(clean_limits)
        sub.x_limits_override = overrides

        bonuses = dict(sub.x_action_bonus or {})
        for key, value in (body.bonuses or {}).items():
            if value and clean_bonuses.get(key):
                bonuses[key] = clean_bonuses[key]
            elif key in clean_bonuses:
                bonuses[key] = clean_bonuses[key]
            else:
                bonuses.pop(key, None)
        sub.x_action_bonus = bonuses
        await db.commit()
        logger.info(
            "admin set X limits tenant=%s admin=%s limits=%s bonuses=%s clear=%s",
            tenant_id, _admin.get("username"), clean_limits,
            clean_bonuses, body.clear_limits,
        )
        return await usage_summary(db, tenant_id)


# ---------------------------------------------------------------------------
# Database backups (config, run, list, delete, download)
# ---------------------------------------------------------------------------

class BackupConfigIn(BaseModel):
    enabled: bool = False
    interval_hours: int = Field(default=24, ge=1, le=24 * 30)
    bucket: str | None = Field(default=None, max_length=255)
    region: str | None = Field(default=None, max_length=32)


class BackupConfigOut(BaseModel):
    enabled: bool
    interval_hours: int
    bucket: str
    region: str
    last_run_at: str | None = None
    next_run_at: str | None = None


class BackupRunOut(BaseModel):
    id: str
    status: str
    backup_key: str | None = None
    size_bytes: int | None = None
    error: str | None = None


class BackupObjectVersionOut(BaseModel):
    version_id: str
    is_latest: bool
    size_bytes: int
    last_modified: datetime | None = None


class BackupObjectOut(BaseModel):
    key: str
    versions: list[BackupObjectVersionOut] = []
    latest_size_bytes: int | None = None
    latest_modified: datetime | None = None
    run_id: str | None = None
    status: str | None = None
    trigger: str | None = None
    run_started_at: str | None = None
    error: str | None = None


class BackupListOut(BaseModel):
    config: BackupConfigOut
    objects: list[BackupObjectOut]


@router.get("/backups/config", response_model=BackupConfigOut)
async def get_backup_config(_admin=Depends(require_admin)):
    from .backup import get_config, get_session_factory

    async with get_session_factory()() as db:
        return await get_config(db)


@router.put("/backups/config", response_model=BackupConfigOut)
async def set_backup_config(body: BackupConfigIn, _admin=Depends(require_admin)):
    from .backup import get_session_factory, update_config

    async with get_session_factory()() as db:
        try:
            return await update_config(
                db, enabled=body.enabled, interval_hours=body.interval_hours,
                bucket=body.bucket, region=body.region,
            )
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))


@router.post("/backups/run", response_model=BackupRunOut)
async def run_backup_now(background: BackgroundTasks, _admin=Depends(require_admin)):
    """Start a manual backup in the background; poll GET /backups for result."""
    from .backup import run_backup_standalone

    background.add_task(run_backup_standalone, "manual")
    return BackupRunOut(id="pending", status="running", backup_key=None)


@router.get("/backups", response_model=BackupListOut)
async def list_backups(_admin=Depends(require_admin)):
    from .backup import get_session_factory, list_backups

    async with get_session_factory()() as db:
        return await list_backups(db)


@router.delete("/backups")
async def delete_backup(
    key: str = Query(..., min_length=1, max_length=500),
    version_id: str | None = Query(default=None, max_length=64),
    _admin=Depends(require_admin),
):
    from .backup import delete_backup as _delete_backup
    from .backup import get_session_factory

    async with get_session_factory()() as db:
        try:
            return await _delete_backup(db, key, version_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))


@router.get("/backups/download")
async def download_backup(
    key: str = Query(..., min_length=1, max_length=500),
    version_id: str | None = Query(default=None, max_length=64),
    _admin=Depends(require_admin),
):
    """Return the admin-authenticated proxy URL for the backup object."""
    from .backup import download_url, get_session_factory

    async with get_session_factory()() as db:
        try:
            url = await download_url(db, key, version_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"url": url}


@router.get("/backups/content")
async def backup_content(
    key: str = Query(..., min_length=1, max_length=500),
    version_id: str | None = Query(default=None, max_length=64),
    _admin=Depends(require_admin),
):
    """Stream a GCS backup object through the admin-auth proxy (ADC, no keys)."""
    from fastapi.responses import Response
    from .backup import download_backup_bytes, get_session_factory

    async with get_session_factory()() as db:
        try:
            data, filename = await download_backup_bytes(db, key, version_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return Response(
            content=data,
            media_type="application/gzip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


# ---------------------------------------------------------------------------
# Retention policy + archive runs
# ---------------------------------------------------------------------------

class RetentionPolicyIn(BaseModel):
    review_log_days: int = Field(default=90, ge=1, le=3650)
    connect_event_days: int = Field(default=30, ge=1, le=3650)
    backup_lead_days: int = Field(default=2, ge=0, le=365)
    archive_enabled: bool = False


class RetentionPolicyOut(BaseModel):
    review_log_days: int
    connect_event_days: int
    backup_lead_days: int
    archive_enabled: bool
    last_run_at: str | None = None


class RetentionRunOut(BaseModel):
    id: str
    kind: str
    action: str
    status: str
    s3_key: str | None = None
    rows: int
    size_bytes: int | None = None
    error: str | None = None
    trigger_type: str
    started_at: str
    finished_at: str | None = None


@router.get("/retention/config", response_model=RetentionPolicyOut)
async def get_retention_policy(
    db: AsyncSession = Depends(get_db), _admin=Depends(require_admin)
):
    from ..retention import get_policy

    policy = await get_policy(db)
    return RetentionPolicyOut(
        review_log_days=policy.review_log_days,
        connect_event_days=policy.connect_event_days,
        backup_lead_days=policy.backup_lead_days,
        archive_enabled=policy.archive_enabled,
    )


@router.put("/retention/config", response_model=RetentionPolicyOut)
async def set_retention_policy(
    body: RetentionPolicyIn,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_admin),
):
    from ..retention import update_policy

    await update_policy(
        db,
        review_log_days=body.review_log_days,
        connect_event_days=body.connect_event_days,
        backup_lead_days=body.backup_lead_days,
        archive_enabled=body.archive_enabled,
    )
    return RetentionPolicyOut(**body.model_dump())


@router.post("/retention/backup-now")
async def retention_backup_now(
    kind: str = Query(..., pattern="^(review_generation|connect_progress)$"),
    _admin=Depends(require_admin),
):
    """Archive the lead window once. Never deletes anything."""
    from ..retention import backup_now

    try:
        await backup_now(kind)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {"kind": kind, "status": "completed"}


@router.post("/retention/clean-now")
async def retention_clean_now(
    kind: str = Query(..., pattern="^(review_generation|connect_progress)$"),
    _admin=Depends(require_admin),
):
    """Run one sweep for a kind. Archive failure means nothing is deleted."""
    from ..retention import cleanup_connect_import_events, cleanup_review_response_logs

    deleted = (
        await cleanup_review_response_logs(trigger="manual")
        if kind == "review_generation"
        else await cleanup_connect_import_events(trigger="manual")
    )
    if deleted < 0:
        raise HTTPException(
            status_code=502,
            detail="Archive upload failed; nothing was deleted. Check the run history.",
        )
    return {"kind": kind, "deleted": deleted}


@router.get("/retention/runs")
async def list_retention_runs(
    limit: int = Query(50, ge=1, le=200),
    _admin=Depends(require_admin),
):
    from sqlalchemy import select as _select

    from .backup import get_session_factory
    from .models import RetentionRun

    async with get_session_factory()() as db:
        rows = (
            await db.execute(
                _select(RetentionRun).order_by(RetentionRun.started_at.desc()).limit(limit)
            )
        ).scalars().all()
    return [
        RetentionRunOut(
            id=row.id, kind=row.kind, action=row.action, status=row.status,
            s3_key=row.s3_key, rows=row.rows, size_bytes=row.size_bytes,
            error=row.error, trigger_type=row.trigger_type,
            started_at=row.started_at.isoformat() if row.started_at else "",
            finished_at=row.finished_at.isoformat() if row.finished_at else None,
        )
        for row in rows
    ]
