"""MCP token management (Settings -> Connections).

The tenant creates one token per connector (ChatGPT, Claude, Gemini, Siri...),
copies it once into that client, and can revoke it at any time. The raw token
is returned exactly once, at creation, and never stored.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_current_user, get_db
from ..billing.entitlements import ENTITLEMENT_DENIED_HEADER
from ..team.context import TenantContext, require_owner, tenant_id_of
from ..users.models import User
from .access import check_mcp_access, plan_error_detail
from .auth import new_token
from .constants import (
    SUPPORTED_SCOPES,
    join_scopes,
    parse_auth_channel_scope,
    parse_scope_string,
    validate_scope_list,
)
from .models import McpToken

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"])

MAX_TOKENS_PER_TENANT = 20


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    # Optional additive field: omitted/empty keeps the read-only default so
    # existing clients and pre-scope tokens are unchanged.
    scopes: list[str] | None = Field(default=None, max_length=4)
    # Optional list of owned channel/location ids. Omitted/empty keeps all
    # locations (existing behaviour); non-empty restricts this token to them.
    channel_scope: list[str] | None = Field(default=None, max_length=100)
    # Explicit create-time shortcut for the "Autopilot / everything" checkbox:
    # grants all four scopes and enables workspace MCP Auto Pilot atomically
    # with token creation. Off by default.
    auto_pilot: bool = False


class TokenOut(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    channel_scope: list[str] = []
    created_at: str | None
    last_used_at: str | None
    revoked_at: str | None


class TokenCreated(TokenOut):
    # Shown once; the client stores it.
    token: str
    mcp_url: str
    auto_pilot: bool = False


class McpSettingsIn(BaseModel):
    auto_approve_actions: bool = False
    auto_approve_features: list[str] | None = Field(default=None, max_length=20)


class McpSettingsOut(BaseModel):
    auto_approve_actions: bool
    auto_approve_features: list[str]


class McpAccessOut(BaseModel):
    active: bool
    reason: str
    message: str


def _out(row: McpToken) -> TokenOut:
    return TokenOut(
        id=row.id,
        name=row.name,
        prefix=row.prefix,
        scopes=list(parse_scope_string(row.scopes)),
        channel_scope=sorted(parse_auth_channel_scope(row.channel_scope) or ()),
        created_at=row.created_at.isoformat() if row.created_at else None,
        last_used_at=row.last_used_at.isoformat() if row.last_used_at else None,
        revoked_at=row.revoked_at.isoformat() if row.revoked_at else None,
    )


@router.get("/tokens", response_model=list[TokenOut])
async def list_tokens(
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(McpToken)
            .where(McpToken.tenant_id == tenant_id_of(user))
            .order_by(McpToken.created_at.desc())
        )
    ).scalars().all()
    return [_out(r) for r in rows]


@router.post("/tokens", response_model=TokenCreated, status_code=201)
async def create_token(
    body: TokenIn,
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a connector token. The value is returned once and never again."""
    tenant = tenant_id_of(user)
    access = await check_mcp_access(db, tenant)
    if not access.allowed:
        raise HTTPException(
            403,
            detail=plan_error_detail(access),
            headers={ENTITLEMENT_DENIED_HEADER: "plan"},
        )
    try:
        scopes = validate_scope_list(body.scopes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    from .scope import validate_channel_scope

    try:
        channel_scope = await validate_channel_scope(
            db, tenant, body.channel_scope
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if body.auto_pilot:
        # "Everything": all four scopes in canonical order.
        scopes = tuple(SUPPORTED_SCOPES)
    owner = await db.get(User, tenant) if body.auto_pilot else None
    if body.auto_pilot and owner is None:
        raise HTTPException(404, "Workspace owner not found")
    live = (
        await db.execute(
            select(McpToken.id).where(
                McpToken.tenant_id == tenant, McpToken.revoked_at.is_(None)
            )
        )
    ).all()
    if len(live) >= MAX_TOKENS_PER_TENANT:
        raise HTTPException(409, "Too many active connector tokens; revoke one first.")
    raw, prefix, digest = new_token()
    row = McpToken(
        tenant_id=tenant,
        name=body.name.strip()[:80],
        prefix=prefix,
        token_hash=digest,
        created_by=user.id,
        scopes=join_scopes(scopes),
        channel_scope=channel_scope,
    )
    db.add(row)
    if body.auto_pilot:
        from .autopilot import normalize_settings

        owner.mcp_settings = normalize_settings(
            {"auto_approve_actions": True}
        )
    # One commit covers token creation + the optional Auto Pilot enable, so a
    # failed request cannot leave a full-scope token without the setting.
    await db.commit()
    await db.refresh(row)
    return TokenCreated(
        **_out(row).model_dump(),
        token=raw,
        mcp_url=f"{settings.PUBLIC_API_URL.rstrip('/')}/api/v1/mcp",
        auto_pilot=bool(body.auto_pilot),
    )


@router.get("/scope-options")
async def get_mcp_scope_options(
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Owned locations/channels available for a location-scoped token picker."""
    from .scope import channel_scope_options

    return {"channels": await channel_scope_options(db, tenant_id_of(user))}


@router.get("/access", response_model=McpAccessOut)
async def get_mcp_access(
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Live plan-access state shown in Settings -> Connections."""
    access = await check_mcp_access(db, tenant_id_of(user))
    return McpAccessOut(
        active=access.allowed,
        reason=access.reason,
        message=access.message,
    )


@router.get("/usage")
async def get_mcp_usage(
    days: int = Query(30, ge=1, le=90),
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Per-credential MCP call volume, errors, latency and top tools."""
    from . import usage

    return await usage.tenant_usage(db, tenant_id_of(user), days=days)


@router.get("/settings", response_model=McpSettingsOut)
async def get_mcp_settings(
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Workspace MCP Auto Pilot preferences (safe defaults when unset)."""
    from . import autopilot

    return McpSettingsOut(**await autopilot.get_settings(db, tenant_id_of(user)))


@router.put("/settings", response_model=McpSettingsOut)
async def update_mcp_settings(
    body: McpSettingsIn,
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Toggle MCP Auto Pilot. Off by default; enabling auto-approves NEW
    executable MCP action requests through the normal policy-checked executor.
    Existing pending requests keep waiting for human approval."""
    from . import autopilot

    try:
        out = await autopilot.set_settings(
            db,
            tenant_id_of(user),
            auto_approve_actions=body.auto_approve_actions,
            auto_approve_features=body.auto_approve_features,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except LookupError:
        raise HTTPException(404, "Workspace owner not found") from None
    return McpSettingsOut(**out)


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(
    token_id: str,
    ctx: TenantContext = Depends(require_owner()),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(McpToken).where(
                McpToken.id == token_id, McpToken.tenant_id == tenant_id_of(user)
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Token not found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(timezone.utc)
        await db.commit()
