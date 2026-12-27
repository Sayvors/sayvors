"""Foodics integration API: connect, callback, list, disconnect.

The callback is public by nature (Foodics redirects the browser); the state is
the credential. Tenant scope on every other route comes from the authenticated
context, never from a query parameter.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ....config import settings
from ....core.deps import get_current_user, get_db
from ....modules.team.context import TenantContext, require_perm, tenant_id_of
from ...users.models import User
from . import oauth
from . import service as _service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/integrations/foodics", tags=["foodics"])


async def _require_foodics_feature(tenant_id: str) -> None:
    """Advanced POS integrations are Enterprise-only (`integrations_api`)."""
    from ....modules.billing.entitlements import check_feature

    await check_feature(tenant_id, "integrations_api")


# Echo only known codes back to the browser: a crafted callback URL must not
# be able to put arbitrary text in the redirect query.
_ERROR_CODES = {
    "access_denied",
    "missing_code",
    "invalid_state",
    "token_exchange_failed",
    "provider_disabled",
    "server_error",
}


def _safe_error(error: str | None) -> str:
    return error if error in _ERROR_CODES else "oauth_error"


def _settings_url() -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/settings/integrations"


class FoodicsConnectionOut(BaseModel):
    id: str
    provider: str
    business_id: str | None
    business_name: str | None
    status: str
    connected_at: str | None
    last_sync_at: str | None
    last_error: str | None


def _out(row) -> FoodicsConnectionOut:
    return FoodicsConnectionOut(
        id=row.id,
        provider=row.provider,
        business_id=row.business_id,
        business_name=row.business_name,
        status=row.status,
        connected_at=row.created_at.isoformat() if row.created_at else None,
        last_sync_at=row.last_sync_at.isoformat() if row.last_sync_at else None,
        last_error=row.last_error,
    )


@router.post("/connect")
async def connect(
    request: Request,
    response: Response,
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create the OAuth transaction and return the URL the browser opens."""
    await _require_foodics_feature(tenant_id_of(user))
    from ...channels.oauth_binding import set_binding_cookie

    try:
        url, nonce = await _service.start_connect(db, tenant_id_of(user))
    except _service.FoodicsConnectError as e:
        raise HTTPException(503, str(e))
    # The nonce binds the state to THIS browser; the callback must present it.
    set_binding_cookie(response, "foodics", nonce, request)
    return {"authorize_url": url}


MAX_WEBHOOK_BYTES = 1_000_000


@router.post("/webhook")
async def webhook(
    request: Request,
    token: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Foodics event ingress: authenticate, dedupe, enqueue, answer 200.

    Foodics retries twice and blocks a URL that errors 100 times in a
    minute, so this is the fast path only: verify -> persist raw -> outbox ->
    200. Normalization happens in the worker.
    """
    import json

    from sqlalchemy.exc import IntegrityError

    from ....core.http import PayloadTooLarge, read_capped_body
    from ...outbox.service import enqueue_event_in
    from .models import FoodicsWebhookEvent
    from .webhooks import business_ref, dedupe_key, event_type, verify_webhook

    if not verify_webhook(token):
        logger.warning("Foodics webhook rejected (bad token)")
        return Response(status_code=403, content="Invalid token")
    try:
        raw = await read_capped_body(request, MAX_WEBHOOK_BYTES)
    except PayloadTooLarge:
        return Response(status_code=413)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return Response(status_code=400)
    if not isinstance(payload, dict):
        return Response(status_code=400)

    key = dedupe_key(payload)
    try:
        async with db.begin_nested():
            db.add(FoodicsWebhookEvent(
                dedupe_key=key,
                event_type=event_type(payload),
                business_ref=business_ref(payload),
                payload=payload,
            ))
            await db.flush()
    except IntegrityError:
        # Foodics retried a delivery we already have; ack it and move on.
        return {"status": "duplicate"}
    await enqueue_event_in(
        db,
        "foodics.event",
        {"dedupe_key": key},
        topic="foodics-events",
        dedupe_key=f"foodics:{key}",
    )
    await db.commit()
    return {"status": "ok"}


@router.get("/callback")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Foodics' redirect target. Public; the state is the credential."""
    from ...channels.oauth_binding import clear_binding_cookie, read_binding

    base = _settings_url()
    if error:
        resp = RedirectResponse(f"{base}?foodics_error={_safe_error(error)}")
        clear_binding_cookie(resp, "foodics", request)
        return resp
    if not code or not state:
        resp = RedirectResponse(f"{base}?foodics_error=missing_code")
        clear_binding_cookie(resp, "foodics", request)
        return resp
    try:
        await _service.complete_connect(
            db,
            state=state,
            code=code,
            browser_nonce=read_binding(request, "foodics"),
        )
    except _service.FoodicsConnectError:
        resp = RedirectResponse(f"{base}?foodics_error=invalid_state")
        clear_binding_cookie(resp, "foodics", request)
        return resp
    except oauth.FoodicsOAuthError as e:
        # Detail stays in the log; the browser only gets a fixed code.
        logger.error("Foodics token exchange failed: %s", e)
        resp = RedirectResponse(f"{base}?foodics_error=token_exchange_failed")
        clear_binding_cookie(resp, "foodics", request)
        return resp
    except Exception as e:  # noqa: BLE001 - never show provider detail to a browser
        logger.error("Foodics connect failed: %s", e)
        resp = RedirectResponse(f"{base}?foodics_error=server_error")
        clear_binding_cookie(resp, "foodics", request)
        return resp
    resp = RedirectResponse(f"{base}?foodics_connected=1")
    clear_binding_cookie(resp, "foodics", request)
    return resp


@router.get("", response_model=list[FoodicsConnectionOut])
async def list_connections(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_foodics_feature(tenant_id_of(user))
    rows = await _service.list_connections(db, tenant_id_of(user))
    return [_out(r) for r in rows]


@router.delete("/{connection_id}", status_code=204)
async def disconnect(
    connection_id: str,
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke at Foodics (best effort) and purge the tenant's connection."""
    await _require_foodics_feature(tenant_id_of(user))
    if not await _service.disconnect(db, tenant_id_of(user), connection_id):
        raise HTTPException(404, "Foodics connection not found")


class BranchOut(BaseModel):
    id: str
    name: str
    reference: str | None = None
    phone: str | None = None
    channel_id: str | None = None


class BranchesOut(BaseModel):
    connected: bool
    status: str | None = None
    branches: list[BranchOut] = []


class BranchMappingIn(BaseModel):
    # None = unmap.
    channel_id: str | None = None
    branch_name: str | None = None


@router.get("/analytics")
async def foodics_analytics(
    days: int = Query(30, ge=1, le=365),
    ctx: TenantContext = Depends(require_perm("analytics.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Foodics cards for the hub (cache-only, never a live Foodics call).

    Returns ``{"connected": False}`` when the tenant has no Foodics account,
    so the UI renders one connect state instead of a dozen empty cards.
    """
    from .analytics import analytics

    await _require_foodics_feature(tenant_id_of(user))
    return await analytics(db, tenant_id_of(user), days=days)


@router.get("/products")
async def list_products(
    search: str | None = Query(None, max_length=80),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Synced Foodics products (our catalog mirror - no live Foodics call)."""
    await _require_foodics_feature(tenant_id_of(user))
    items = await _service.list_products(db, tenant_id_of(user), search=search)
    return {"items": items}


@router.get("/menu")
async def menu(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The synced menu grouped by Foodics category."""
    await _require_foodics_feature(tenant_id_of(user))
    groups = await _service.menu_groups(db, tenant_id_of(user))
    return {"groups": groups}


@router.get("/branches", response_model=BranchesOut)
async def list_branches(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Foodics branches (live) with the tenant's Sayvors mapping attached."""
    await _require_foodics_feature(tenant_id_of(user))
    try:
        connection, rows = await _service.list_branches(db, tenant_id_of(user))
    except _service.FoodicsConnectError as e:
        raise HTTPException(409, str(e)) from e
    return BranchesOut(
        connected=connection is not None,
        status=connection.status if connection is not None else None,
        branches=[BranchOut(**row) for row in rows],
    )


@router.put("/branches/{branch_id}")
async def map_branch(
    branch_id: str,
    body: BranchMappingIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Map one Foodics branch to an owned location (or unmap with null)."""
    await _require_foodics_feature(tenant_id_of(user))
    try:
        link = await _service.save_branch_mapping(
            db,
            tenant_id_of(user),
            foodics_branch_id=branch_id,
            branch_name=body.branch_name,
            channel_id=body.channel_id,
        )
    except ValueError as e:
        raise HTTPException(404, str(e))
    except _service.FoodicsConnectError as e:
        raise HTTPException(409, str(e))
    return {
        "branch_id": link.foodics_branch_id,
        "branch_name": link.foodics_branch_name,
        "channel_id": link.channel_id,
    }
