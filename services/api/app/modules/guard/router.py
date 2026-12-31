"""Sayvors Guard API: monitored locations, change history, monitoring toggle,
manual check, acknowledge and approval-gated restore requests.

Every endpoint is tenant-scoped via the authenticated team context. Restore
never writes to Google synchronously: it creates an executable request in the
existing MCP approval queue (`/dashboard/approvals`) where a human with
`locations.manage` approves it; the executor then force-pushes the previous
values through the existing Locations pipeline.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_current_user, get_db
from ...core.upstream_errors import upstream_http_error
from ..auth.rate_limit import rate_limit
from ..billing.entitlements import (
    entitlement_403,
    get_entitlements,
    require_feature,
)
from ..team.context import TenantContext, require_perm, tenant_id_of
from ..users.models import User
from . import (
    brand_protection,
    cache as guard_cache,
    evidence_packet,
    media_protection,
    report_guide,
    service,
)
from .models import GuardAlert
from .schemas import (
    GuardAcknowledgeIn,
    GuardAlertCaseIn,
    GuardAlertOut,
    GuardEvidencePacketOut,
    GuardAlertsBulkOut,
    GuardAlertsBulkStatusIn,
    GuardAlertsBulkWhitelistIn,
    GuardAlertsOut,
    GuardAlertStatusIn,
    GuardBrandKeywordIn,
    GuardBrandOverviewOut,
    GuardBrandScanDetailOut,
    GuardBrandScanNowOut,
    GuardBrandUpdateIn,
    GuardWhitelistValidationOut,
    GuardChangeOut,
    GuardChangesOut,
    GuardCheckOut,
    GuardLocationOut,
    GuardLocationsOut,
    GuardModeIn,
    GuardModeOut,
    GuardMonitorIn,
    GuardReportGuideOut,
    GuardRestoreIn,
    GuardRestoreOut,
    GuardWhitelistLocationIn,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/guard",
    tags=["guard"],
    dependencies=[Depends(require_feature("guard"))],
)

CHECK_RATE_LIMIT = 30
CHECK_RATE_WINDOW_SECONDS = 3600
MEDIA_DELETE_RATE_LIMIT = 20
MEDIA_DELETE_RATE_WINDOW_SECONDS = 3600

BRAND_ONLY_ALERT_TYPES = tuple(
    alert_type
    for alert_type in brand_protection.ALERT_TYPES
    if alert_type != brand_protection.ALERT_TYPE_MEDIA
)


def _change_out(row) -> GuardChangeOut:
    return GuardChangeOut(**service.serialize_change(row))


async def _require_alert_access(
    db: AsyncSession,
    tenant_id: str,
    alert_id: str,
    *,
    allow_media: bool = True,
) -> None:
    """Growth gets Guard media alerts; every other alert type is Enterprise."""
    ent = await get_entitlements(tenant_id, db)
    if ent.has_feature("brand_protection"):
        return
    alert_type = (
        await db.execute(
            select(GuardAlert.alert_type).where(
                GuardAlert.id == str(alert_id),
                GuardAlert.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if alert_type is None:
        return
    if allow_media and alert_type == brand_protection.ALERT_TYPE_MEDIA:
        return
    raise entitlement_403(
        "Brand Protection is not included in your plan.",
        "brand_protection",
    )


async def _require_bulk_alert_access(
    db: AsyncSession, tenant_id: str, alert_ids: list[str]
) -> None:
    ent = await get_entitlements(tenant_id, db)
    if ent.has_feature("brand_protection"):
        return
    ids = [str(value) for value in alert_ids if value]
    if not ids:
        return
    other = (
        await db.execute(
            select(GuardAlert.id)
            .where(
                GuardAlert.tenant_id == tenant_id,
                GuardAlert.id.in_(ids),
                GuardAlert.alert_type.in_(BRAND_ONLY_ALERT_TYPES),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if other is not None:
        raise entitlement_403(
            "Brand Protection is not included in your plan.",
            "brand_protection",
        )


async def _fresh_brand_overview(
    db: AsyncSession, tenant_id: str
) -> GuardBrandOverviewOut:
    """Invalidate cached Guard reads, then return an uncached brand overview."""
    await guard_cache.invalidate(tenant_id)
    return GuardBrandOverviewOut(
        **(await brand_protection.brand_overview(db, tenant_id))
    )


@router.get("/locations", response_model=GuardLocationsOut)
async def list_guard_locations(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100000),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = tenant_id_of(user)

    async def load() -> GuardLocationsOut:
        items, total = await service.list_locations(
            db, tenant_id, limit=limit, offset=offset
        )
        mode = await service.guard_mode_status(db, tenant_id)
        return GuardLocationsOut(
            items=[GuardLocationOut(**item) for item in items],
            total=total,
            mode=GuardModeOut(**mode),
        )

    return await guard_cache.get_or_set(
        tenant_id, "locations", {"limit": limit, "offset": offset}, load
    )


@router.get("/mode", response_model=GuardModeOut)
async def get_guard_mode(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Workspace Guard mode (any monitored location = on)."""
    tenant_id = tenant_id_of(user)

    async def load() -> GuardModeOut:
        return GuardModeOut(**(await service.guard_mode_status(db, tenant_id)))

    return await guard_cache.get_or_set(tenant_id, "mode", {}, load)


@router.patch("/mode", response_model=GuardModeOut)
async def update_guard_mode(
    body: GuardModeIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Turn Guard mode on/off for every Google location in this workspace."""
    tenant_id = tenant_id_of(user)
    out = GuardModeOut(
        **(await service.set_guard_mode(db, tenant_id, body.enabled))
    )
    await guard_cache.invalidate(tenant_id)
    return out


@router.get("/locations/{channel_ref}", response_model=GuardLocationOut)
async def get_guard_location(
    channel_ref: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = tenant_id_of(user)

    async def load() -> GuardLocationOut:
        channel = await service.resolve_owned_channel(db, tenant_id, channel_ref)
        if channel is None:
            raise HTTPException(status_code=404, detail="Google location not found")
        return GuardLocationOut(
            **(await service.location_summary(db, tenant_id, channel))
        )

    return await guard_cache.get_or_set(
        tenant_id, "location", {"channel_ref": channel_ref}, load
    )


@router.patch("/locations/{channel_ref}", response_model=GuardLocationOut)
async def update_guard_monitoring(
    channel_ref: str,
    body: GuardMonitorIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Enable or pause twice-daily GBP monitoring for one location."""
    tenant_id = tenant_id_of(user)
    state = await service.set_monitoring(
        db, tenant_id, channel_ref, body.monitor_enabled
    )
    if state is None:
        raise HTTPException(status_code=404, detail="Google location not found")
    channel = await service.resolve_owned_channel(db, tenant_id, channel_ref)
    out = GuardLocationOut(
        **(await service.location_summary(db, tenant_id, channel))
    )
    await guard_cache.invalidate(tenant_id)
    return out


@router.post(
    "/locations/{channel_ref}/check",
    response_model=GuardCheckOut,
)
async def check_guard_location(
    channel_ref: str,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Capture one live snapshot now (bounded and rate-limited)."""
    tenant_id = tenant_id_of(user)
    if not await rate_limit(
        f"guard:check:{tenant_id}",
        CHECK_RATE_LIMIT,
        CHECK_RATE_WINDOW_SECONDS,
        fail_closed=True,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many Guard checks. Try again later.",
        )
    channel = await service.resolve_owned_channel(db, tenant_id, channel_ref)
    if channel is None:
        raise HTTPException(status_code=404, detail="Google location not found")
    if channel.status != "active":
        raise HTTPException(
            status_code=400,
            detail="Google connection is not active; reconnect Google first.",
        )
    try:
        result = await service.capture_channel(db, channel, source="manual")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception as exc:
        raise upstream_http_error(
            exc, context="Guard snapshot failed"
        ) from None
    await guard_cache.invalidate(tenant_id)
    return GuardCheckOut(**result)


@router.get("/changes/daily")
async def guard_daily_change_counts(
    channel_id: str | None = Query(None, max_length=64),
    days: int = Query(30, ge=1, le=90),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Daily counts of Guard-detected Google Business Profile changes."""
    tenant_id = tenant_id_of(user)

    async def load():
        return await service.daily_change_counts(
            db, tenant_id, channel_id=channel_id, days=days
        )

    return await guard_cache.get_or_set(
        tenant_id, "changes_daily", {"channel_id": channel_id, "days": days}, load
    )


@router.get("/performance")
async def guard_performance_history(
    channel_id: str | None = Query(None, max_length=64),
    days: int = Query(30, ge=1, le=90),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Zero-filled daily Google performance trend for Guard's selected scope."""
    tenant_id = tenant_id_of(user)

    async def load():
        return await service.performance_history(
            db, tenant_id, channel_id=channel_id, days=days
        )

    return await guard_cache.get_or_set(
        tenant_id, "performance", {"channel_id": channel_id, "days": days}, load
    )


@router.get("/competitor-changes")
async def list_guard_competitor_changes(
    place_id: str | None = Query(None, max_length=255),
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100000),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stored changes detected on tracked competitor peers during refreshes."""
    from ..analytics import competitors

    tenant_id = tenant_id_of(user)

    async def load():
        rows, total = await competitors.list_competitor_changes(
            db,
            tenant_id,
            place_id=place_id,
            days=days,
            limit=limit,
            offset=offset,
        )
        return {
            "items": [
                {
                    "id": row.id,
                    "place_id": row.place_id,
                    "competitor_name": row.competitor_name,
                    "field": row.field,
                    "label": row.label,
                    "old_value": row.old_value,
                    "new_value": row.new_value,
                    "source": row.source,
                    "detected_at": row.detected_at,
                }
                for row in rows
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    return await guard_cache.get_or_set(
        tenant_id,
        "competitor_changes",
        {
            "place_id": place_id,
            "days": days,
            "limit": limit,
            "offset": offset,
        },
        load,
    )


@router.post("/competitors/refresh")
async def refresh_guard_competitors(
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Manual Google Places refresh of the workspace's saved competitors.

    Same paid operation as the Benchmark refresh, exposed on the Guard page
    where competitor changes are shown. Scheduled refreshes run daily for Pro
    workspaces while Guard mode is on.
    """
    from ..analytics import competitors
    from ..billing.entitlements import entitlement_403, get_entitlements

    uid = tenant_id_of(user)
    ent = await get_entitlements(uid, db)
    if not ent.has_feature("benchmark_external"):
        raise entitlement_403(
            "Competitor monitoring is a Pro feature.", "benchmark_external"
        )
    result = await competitors.refresh_tenant_external_peers(db, uid)
    await guard_cache.invalidate(uid)
    return result


@router.get("/changes", response_model=GuardChangesOut)
async def list_guard_changes(
    channel_id: str | None = Query(None, max_length=64),
    location_id: str | None = Query(None, max_length=128),
    field: str | None = Query(None, max_length=64),
    days: int = Query(30, ge=1, le=365),
    include_acknowledged: bool = Query(True),
    include_restored: bool = Query(True),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100000),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = tenant_id_of(user)

    async def load() -> GuardChangesOut:
        rows, total = await service.list_changes(
            db,
            tenant_id,
            channel_id=channel_id,
            location_id=location_id,
            field=field,
            days=days,
            include_acknowledged=include_acknowledged,
            include_restored=include_restored,
            limit=limit,
            offset=offset,
        )
        return GuardChangesOut(
            items=[_change_out(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    return await guard_cache.get_or_set(
        tenant_id,
        "changes",
        {
            "channel_id": channel_id,
            "location_id": location_id,
            "field": field,
            "days": days,
            "include_acknowledged": include_acknowledged,
            "include_restored": include_restored,
            "limit": limit,
            "offset": offset,
        },
        load,
    )


@router.post("/changes/acknowledge")
async def acknowledge_guard_changes(
    body: GuardAcknowledgeIn,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Mark selected change alerts as seen (keeps them in history)."""
    try:
        count = await service.acknowledge_changes(
            db, tenant_id_of(user), body.change_ids, user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await guard_cache.invalidate(tenant_id_of(user))
    return {"acknowledged": count}


@router.post("/restore", response_model=GuardRestoreOut)
async def request_guard_restore(
    body: GuardRestoreIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a human-approval restore request for selected changes."""
    from ..mcp_server import approvals

    try:
        row, created = await service.create_restore_request(
            db,
            tenant_id=tenant_id_of(user),
            change_ids=body.change_ids,
            actor_kind="user",
            actor_id=user.id,
            idempotency_key=body.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    payload = approvals.decode_payload(row.payload_encrypted)
    out = GuardRestoreOut(
        request_id=row.id,
        status=row.status,
        kind=row.kind,
        kind_label=approvals.KIND_LABELS.get(row.kind, row.kind),
        created=created,
        title=str(payload.get("title") or "Restore Google profile changes"),
        approvals_url=f"/dashboard/approvals/{row.id}",
    )
    await guard_cache.invalidate(tenant_id_of(user))
    return out


# ── Brand protection: fake listing + unauthorized edit alerts ───────────────


@router.get(
    "/brand",
    response_model=GuardBrandOverviewOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def get_guard_brand(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Brand profile, whitelist, keywords and alert summary for this workspace."""
    tenant_id = tenant_id_of(user)

    async def load() -> GuardBrandOverviewOut:
        return GuardBrandOverviewOut(
            **(await brand_protection.brand_overview(db, tenant_id))
        )

    return await guard_cache.get_or_set(tenant_id, "brand", {}, load)


@router.put(
    "/brand",
    response_model=GuardBrandOverviewOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def update_guard_brand(
    body: GuardBrandUpdateIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await brand_protection.update_brand(
            db, tenant_id_of(user), body.model_dump(exclude_unset=True)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return await _fresh_brand_overview(db, tenant_id_of(user))


@router.get(
    "/brand/scans/{scan_id}",
    response_model=GuardBrandScanDetailOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def get_guard_brand_scan(
    scan_id: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = tenant_id_of(user)

    async def load() -> GuardBrandScanDetailOut:
        detail = await brand_protection.get_scan_detail(db, tenant_id, scan_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Scan not found")
        return GuardBrandScanDetailOut(**detail)

    return await guard_cache.get_or_set(
        tenant_id, "brand_scan", {"scan_id": scan_id}, load
    )


@router.post(
    "/brand/keywords",
    response_model=GuardBrandOverviewOut,
    status_code=201,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def add_guard_brand_keyword(
    body: GuardBrandKeywordIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await brand_protection.add_keyword(
            db, tenant_id_of(user), body.keyword, body.language
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return await _fresh_brand_overview(db, tenant_id_of(user))


@router.delete(
    "/brand/keywords/{keyword_id}",
    response_model=GuardBrandOverviewOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def delete_guard_brand_keyword(
    keyword_id: str,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        removed = await brand_protection.remove_keyword(
            db, tenant_id_of(user), keyword_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not removed:
        raise HTTPException(status_code=404, detail="Keyword not found")
    return await _fresh_brand_overview(db, tenant_id_of(user))


@router.post(
    "/brand/whitelist",
    response_model=GuardBrandOverviewOut,
    status_code=201,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def add_guard_whitelist_location(
    body: GuardWhitelistLocationIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await brand_protection.add_whitelist_location(
            db, tenant_id_of(user), body.model_dump()
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return await _fresh_brand_overview(db, tenant_id_of(user))


@router.post(
    "/brand/whitelist/validate",
    response_model=GuardWhitelistValidationOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def validate_guard_whitelist_locations(
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Re-check official branches against Google and flag dead/moved ids."""
    tenant_id = tenant_id_of(user)
    out = GuardWhitelistValidationOut(
        **(await brand_protection.validate_whitelist_locations(db, tenant_id))
    )
    await guard_cache.invalidate(tenant_id)
    return out


@router.delete(
    "/brand/whitelist/{whitelist_id}",
    response_model=GuardBrandOverviewOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def remove_guard_whitelist_location(
    whitelist_id: str,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        removed = await brand_protection.remove_whitelist_location(
            db, tenant_id_of(user), whitelist_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not removed:
        raise HTTPException(status_code=404, detail="Official branch not found")
    return await _fresh_brand_overview(db, tenant_id_of(user))


@router.post(
    "/brand/scan-now",
    response_model=GuardBrandScanNowOut,
    dependencies=[Depends(require_feature("brand_protection"))],
)
async def scan_guard_brand_now(
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tenant_id = tenant_id_of(user)
    if not brand_protection.scan_available():
        raise HTTPException(
            status_code=503,
            detail="No brand protection search provider is configured on this deployment.",
        )
    if not await rate_limit(
        f"guard:brand-scan:{tenant_id}",
        10,
        3600,
        fail_closed=True,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many brand scans. Try again later.",
        )
    brand = await brand_protection.ensure_brand(db, tenant_id)
    try:
        result = await brand_protection.scan_brand(db, brand, source="manual")
    except brand_protection.PlacesNotConfiguredError:
        raise HTTPException(
            status_code=503,
            detail="No brand protection search provider is configured on this deployment.",
        ) from None
    except brand_protection.PlacesSearchError:
        raise HTTPException(
            status_code=502,
            detail="Google search is temporarily unavailable. Try again later.",
        ) from None
    except Exception:
        logger.exception("Guard brand manual scan failed tenant=%s", tenant_id)
        raise HTTPException(
            status_code=502,
            detail="Guard brand scan failed. Try again later.",
        ) from None
    await guard_cache.invalidate(tenant_id)
    return GuardBrandScanNowOut(**result)


@router.get("/alerts", response_model=GuardAlertsOut)
async def list_guard_alerts(
    alert_type: str | None = Query(None, max_length=32),
    status: str | None = Query(None, max_length=16),
    channel_id: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100000),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if alert_type and alert_type.upper() not in brand_protection.ALERT_TYPES:
        raise HTTPException(status_code=400, detail="Unknown alert type")
    if status and status.upper() not in brand_protection.ALERT_STATUSES:
        raise HTTPException(status_code=400, detail="Unknown alert status")
    tenant_id = tenant_id_of(user)
    ent = await get_entitlements(tenant_id, db)
    if not ent.has_feature("brand_protection"):
        wanted = alert_type.upper() if alert_type else None
        if wanted and wanted != brand_protection.ALERT_TYPE_MEDIA:
            raise entitlement_403(
                "Brand Protection is not included in your plan.",
                "brand_protection",
            )
        alert_type = brand_protection.ALERT_TYPE_MEDIA
    async def load() -> GuardAlertsOut:
        rows, total = await brand_protection.list_alerts(
            db,
            tenant_id,
            alert_type=alert_type,
            status=status,
            channel_id=channel_id,
            limit=limit,
            offset=offset,
        )
        return GuardAlertsOut(
            items=[GuardAlertOut(**brand_protection.serialize_alert(row)) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    return await guard_cache.get_or_set(
        tenant_id,
        "alerts",
        {
            "alert_type": alert_type,
            "status": status,
            "channel_id": channel_id,
            "limit": limit,
            "offset": offset,
        },
        load,
    )


@router.get("/alerts/{alert_id}/report-guide", response_model=GuardReportGuideOut)
async def get_guard_alert_report_guide(
    alert_id: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_alert_access(db, tenant_id_of(user), alert_id, allow_media=True)
    try:
        guide = await report_guide.build_report_guide(
            db, tenant_id_of(user), alert_id, user=user
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if guide is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return GuardReportGuideOut(**guide)


@router.get(
    "/alerts/{alert_id}/evidence-packet",
    response_model=GuardEvidencePacketOut,
)
async def get_guard_alert_evidence_packet(
    alert_id: str,
    locale: str = "en",
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_alert_access(db, tenant_id_of(user), alert_id, allow_media=False)
    try:
        packet = await evidence_packet.build_evidence_packet(
            db, tenant_id_of(user), alert_id, locale=locale
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if packet is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return GuardEvidencePacketOut(**packet)


@router.post("/alerts/bulk-status", response_model=GuardAlertsBulkOut)
async def bulk_update_guard_alert_status(
    body: GuardAlertsBulkStatusIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_bulk_alert_access(db, tenant_id_of(user), body.alert_ids)
    try:
        updated, skipped = await brand_protection.bulk_update_alert_status(
            db,
            tenant_id_of(user),
            body.alert_ids,
            status=body.status,
            actor_id=user.id,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await guard_cache.invalidate(tenant_id_of(user))
    return GuardAlertsBulkOut(updated=updated, skipped=skipped)


@router.post("/alerts/bulk-whitelist", response_model=GuardAlertsBulkOut)
async def bulk_whitelist_guard_alert_locations(
    body: GuardAlertsBulkWhitelistIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_bulk_alert_access(db, tenant_id_of(user), body.alert_ids)
    updated, skipped = await brand_protection.bulk_whitelist_alerts(
        db,
        tenant_id_of(user),
        body.alert_ids,
        actor_id=user.id,
    )
    await guard_cache.invalidate(tenant_id_of(user))
    return GuardAlertsBulkOut(updated=updated, skipped=skipped)


@router.post("/alerts/{alert_id}/status", response_model=GuardAlertOut)
async def update_guard_alert_status(
    alert_id: str,
    body: GuardAlertStatusIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_alert_access(db, tenant_id_of(user), alert_id, allow_media=True)
    try:
        row = await brand_protection.update_alert_status(
            db,
            tenant_id_of(user),
            alert_id,
            status=body.status,
            actor_id=user.id,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    await guard_cache.invalidate(tenant_id_of(user))
    return GuardAlertOut(**brand_protection.serialize_alert(row))


@router.post("/alerts/{alert_id}/media/delete", response_model=GuardAlertOut)
async def delete_guard_alert_media(
    alert_id: str,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Explicit owner action: delete a flagged gallery photo from Google."""
    tenant_id = tenant_id_of(user)
    await _require_alert_access(db, tenant_id, alert_id, allow_media=True)
    if not await rate_limit(
        f"guard:media-delete:{tenant_id}",
        MEDIA_DELETE_RATE_LIMIT,
        MEDIA_DELETE_RATE_WINDOW_SECONDS,
        fail_closed=True,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many media deletion attempts. Try again later.",
        )
    try:
        row = await media_protection.delete_gallery_media_for_alert(
            db, tenant_id, alert_id, actor_id=user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except media_protection.MediaDeleteError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    await guard_cache.invalidate(tenant_id)
    return GuardAlertOut(**brand_protection.serialize_alert(row))


@router.post("/alerts/{alert_id}/case", response_model=GuardAlertOut)
async def update_guard_alert_case(
    alert_id: str,
    body: GuardAlertCaseIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_alert_access(db, tenant_id_of(user), alert_id, allow_media=True)
    try:
        row = await brand_protection.update_alert_case(
            db,
            tenant_id_of(user),
            alert_id,
            case_id=body.case_id,
            submission_channel=body.submission_channel,
            outcome=body.outcome,
            submitted=body.submitted,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    await guard_cache.invalidate(tenant_id_of(user))
    return GuardAlertOut(**brand_protection.serialize_alert(row))


@router.post("/alerts/{alert_id}/whitelist", response_model=GuardAlertOut)
async def whitelist_guard_alert_location(
    alert_id: str,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_alert_access(db, tenant_id_of(user), alert_id, allow_media=False)
    try:
        row = await brand_protection.whitelist_alert_location(
            db, tenant_id_of(user), alert_id, actor_id=user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    await guard_cache.invalidate(tenant_id_of(user))
    return GuardAlertOut(**brand_protection.serialize_alert(row))
