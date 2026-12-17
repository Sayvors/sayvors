"""MCP token management (Settings -> Connections).

The tenant creates one token per connector (ChatGPT, Claude, Gemini, Siri...),
copies it once into that client, and can revoke it at any time. The raw token
is returned exactly once, at creation, and never stored.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_current_user, get_db
from ..team.context import TenantContext, require_perm, tenant_id_of
from ..users.models import User
from .auth import new_token
from .constants import join_scopes, parse_scope_string, validate_scope_list
from .models import McpToken

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"])

MAX_TOKENS_PER_TENANT = 20


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    # Optional additive field: omitted/empty keeps the read-only default so
    # existing clients and pre-scope tokens are unchanged.
    scopes: list[str] | None = Field(default=None, max_length=4)


class TokenOut(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    created_at: str | None
    last_used_at: str | None
    revoked_at: str | None


class TokenCreated(TokenOut):
    # Shown once; the client stores it.
    token: str
    mcp_url: str


def _out(row: McpToken) -> TokenOut:
    return TokenOut(
        id=row.id,
        name=row.name,
        prefix=row.prefix,
        scopes=list(parse_scope_string(row.scopes)),
        created_at=row.created_at.isoformat() if row.created_at else None,
        last_used_at=row.last_used_at.isoformat() if row.last_used_at else None,
        revoked_at=row.revoked_at.isoformat() if row.revoked_at else None,
    )


@router.get("/tokens", response_model=list[TokenOut])
async def list_tokens(
    ctx: TenantContext = Depends(require_perm("settings.view")),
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
    ctx: TenantContext = Depends(require_perm("settings.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a connector token. The value is returned once and never again."""
    tenant = tenant_id_of(user)
    try:
        scopes = validate_scope_list(body.scopes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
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
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return TokenCreated(
        **_out(row).model_dump(),
        token=raw,
        mcp_url=f"{settings.PUBLIC_API_URL.rstrip('/')}/api/v1/mcp",
    )


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(
    token_id: str,
    ctx: TenantContext = Depends(require_perm("settings.edit")),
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
