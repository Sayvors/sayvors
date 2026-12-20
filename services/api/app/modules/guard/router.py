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
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_current_user, get_db
from ...core.upstream_errors import upstream_http_error
from ..auth.rate_limit import rate_limit
from ..team.context import TenantContext, require_perm, tenant_id_of
from ..users.models import User
from . import service
from .schemas import (
    GuardAcknowledgeIn,
    GuardChangeOut,
    GuardChangesOut,
    GuardCheckOut,
    GuardLocationOut,
    GuardLocationsOut,
    GuardModeIn,
    GuardModeOut,
    GuardMonitorIn,
    GuardRestoreIn,
    GuardRestoreOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/guard", tags=["guard"])

CHECK_RATE_LIMIT = 30
CHECK_RATE_WINDOW_SECONDS = 3600


def _change_out(row) -> GuardChangeOut:
    return GuardChangeOut(**service.serialize_change(row))


@router.get("/locations", response_model=GuardLocationsOut)
async def list_guard_locations(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100000),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    items, total = await service.list_locations(
        db, tenant_id_of(user), limit=limit, offset=offset
    )
    mode = await service.guard_mode_status(db, tenant_id_of(user))
    return GuardLocationsOut(
        items=[GuardLocationOut(**item) for item in items],
        total=total,
        mode=GuardModeOut(**mode),
    )


@router.get("/mode", response_model=GuardModeOut)
async def get_guard_mode(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Workspace Guard mode (any monitored location = on)."""
    return GuardModeOut(
        **(await service.guard_mode_status(db, tenant_id_of(user)))
    )


@router.patch("/mode", response_model=GuardModeOut)
async def update_guard_mode(
    body: GuardModeIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Turn Guard mode on/off for every Google location in this workspace."""
    return GuardModeOut(
        **(
            await service.set_guard_mode(
                db, tenant_id_of(user), body.enabled
            )
        )
    )


@router.get("/locations/{channel_ref}", response_model=GuardLocationOut)
async def get_guard_location(
    channel_ref: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    channel = await service.resolve_owned_channel(
        db, tenant_id_of(user), channel_ref
    )
    if channel is None:
        raise HTTPException(status_code=404, detail="Google location not found")
    return GuardLocationOut(
        **(await service.location_summary(db, tenant_id_of(user), channel))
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
    state = await service.set_monitoring(
        db, tenant_id_of(user), channel_ref, body.monitor_enabled
    )
    if state is None:
        raise HTTPException(status_code=404, detail="Google location not found")
    channel = await service.resolve_owned_channel(
        db, tenant_id_of(user), channel_ref
    )
    return GuardLocationOut(
        **(await service.location_summary(db, tenant_id_of(user), channel))
    )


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
    return await service.daily_change_counts(
        db, tenant_id_of(user), channel_id=channel_id, days=days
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
    return await service.performance_history(
        db, tenant_id_of(user), channel_id=channel_id, days=days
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

    rows, total = await competitors.list_competitor_changes(
        db,
        tenant_id_of(user),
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
    return await competitors.refresh_tenant_external_peers(db, uid)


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
    rows, total = await service.list_changes(
        db,
        tenant_id_of(user),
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
    return GuardRestoreOut(
        request_id=row.id,
        status=row.status,
        kind=row.kind,
        kind_label=approvals.KIND_LABELS.get(row.kind, row.kind),
        created=created,
        title=str(payload.get("title") or "Restore Google profile changes"),
        approvals_url=f"/dashboard/approvals/{row.id}",
    )
