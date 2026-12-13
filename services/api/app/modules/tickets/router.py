"""Ticket API: the unified complaint queue with SLA state.

Tenant scope always comes from the authenticated context; branch scope comes
from the caller's team context (per-channel overrides), never from a query
parameter. A ticket that a member may not see is a 404, not a 403 - the same
rule the channel endpoints follow, so ids do not leak existence.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_db
from ..team.context import TenantContext, require_perm, tenant_id_of
from . import service

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])


class TicketOut(BaseModel):
    id: str
    tenant_id: str
    channel_id: str | None
    source: str
    source_ref: str
    subject: str
    body: str
    severity: str
    status: str
    sla_minutes: int
    sla_due_at: str | None
    overdue: bool
    first_response_at: str | None
    resolved_at: str | None
    assigned_to: str | None
    resolution_note: str | None
    created_at: str | None
    updated_at: str | None


class TicketListOut(BaseModel):
    items: list[TicketOut]
    total: int


class TicketUpdateIn(BaseModel):
    status: str | None = Field(None, pattern="^(open|acknowledged|resolved|dismissed)$")
    assigned_to: str | None = Field(None, max_length=36)
    clear_assignee: bool = False
    resolution_note: str | None = Field(None, max_length=2000)


@router.get("", response_model=TicketListOut)
async def list_tickets(
    status: str | None = Query(None, description="open = open + acknowledged"),
    severity: str | None = None,
    channel_id: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    db: AsyncSession = Depends(get_db),
):
    rows, total = await service.list_tickets(
        db,
        tenant_id_of(ctx.user),
        status=status,
        severity=severity,
        channel_id=channel_id,
        visible_channel_ids=ctx.visible_channel_ids(),
        limit=limit,
        offset=offset,
    )
    return TicketListOut(items=[TicketOut(**service.serialize(r)) for r in rows], total=total)


@router.get("/stats")
async def ticket_stats(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    db: AsyncSession = Depends(get_db),
):
    return await service.stats(
        db, tenant_id_of(ctx.user), visible_channel_ids=ctx.visible_channel_ids()
    )


@router.get("/{ticket_id}", response_model=TicketOut)
async def get_ticket(
    ticket_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    db: AsyncSession = Depends(get_db),
):
    row = await service.get_ticket(db, tenant_id_of(ctx.user), ticket_id)
    if row is None or (
        row.channel_id is not None and ctx.channel_level(row.channel_id) == "none"
    ):
        raise HTTPException(404, "Ticket not found")
    return TicketOut(**service.serialize(row))


@router.patch("/{ticket_id}", response_model=TicketOut)
async def update_ticket(
    ticket_id: str,
    body: TicketUpdateIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    db: AsyncSession = Depends(get_db),
):
    row = await service.get_ticket(db, tenant_id_of(ctx.user), ticket_id)
    if row is None or (
        row.channel_id is not None and ctx.channel_level(row.channel_id) == "none"
    ):
        raise HTTPException(404, "Ticket not found")
    try:
        updated = await service.update_ticket(
            db,
            row,
            status=body.status,
            assigned_to=body.assigned_to,
            resolution_note=body.resolution_note,
            clear_assignee=body.clear_assignee,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return TicketOut(**service.serialize(updated))
