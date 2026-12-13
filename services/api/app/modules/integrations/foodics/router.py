"""Foodics integration API: connect, callback, list, disconnect.

The callback is public by nature (Foodics redirects the browser); the state is
the credential. Tenant scope on every other route comes from the authenticated
context, never from a query parameter.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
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
    from ...channels.oauth_binding import set_binding_cookie

    try:
        url, nonce = await _service.start_connect(db, tenant_id_of(user))
    except _service.FoodicsConnectError as e:
        raise HTTPException(503, str(e))
    # The nonce binds the state to THIS browser; the callback must present it.
    set_binding_cookie(response, "foodics", nonce, request)
    return {"authorize_url": url}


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
    if not await _service.disconnect(db, tenant_id_of(user), connection_id):
        raise HTTPException(404, "Foodics connection not found")
