"""Browser API for MCP draft approval requests (cookie + CSRF protected).

MCP clients create drafts via ``sayvors:draft`` tools; this router lets a
logged-in Sayvors member list visible drafts, edit single-text drafts and
approve or reject them. MCP credentials cannot call these endpoints.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_db
from ..team.context import TenantContext, require_perm
from . import approvals
from .models import McpApprovalEvent, McpApprovalRequest

router = APIRouter(prefix="/api/v1/mcp/approvals", tags=["mcp-approvals"])


class ApprovalDecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)
    text: str | None = Field(default=None, max_length=8000)


class _Cursor:
    pass


def _encode_cursor(created_at, row_id: str) -> str:
    from .tooling import encode_cursor

    return encode_cursor(
        {"t": created_at.isoformat() if created_at else "", "id": row_id}
    )


def _parse_cursor(cursor: str | None):
    if not cursor:
        return None
    from datetime import datetime, timezone

    from .tooling import decode_cursor

    try:
        data = decode_cursor(cursor)
        parsed = datetime.fromisoformat(str(data.get("t") or ""))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        ident = str(data.get("id") or "")
        if not ident:
            raise ValueError
        return parsed, ident
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, "Invalid cursor") from exc


# Bounded scan for visibility-filtered pagination: branch permissions live in
# Python (can_view), so exact totals require evaluating visible rows. The cap
# keeps an unusually large tenant bounded; anything past it is still reachable
# via the cursor path below.
MAX_VISIBLE_SCAN = 2000


@router.get("")
async def list_approvals(
    status: str | None = Query(default=None, max_length=16),
    kind: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    cursor: str | None = Query(default=None, max_length=512),
    ctx: TenantContext = Depends(require_perm("inbox.view")),
    db: AsyncSession = Depends(get_db),
):
    """List draft approval requests visible to this member (newest first).

    Supports both cursor paging (legacy / infinite scroll) and offset paging
    with an exact `total` for the numbered pagination control.
    """
    if status and status not in (
        "pending",
        "approved",
        "queued",
        "rejected",
        "executing",
        "executed",
        "failed",
        "cancelled",
        "decided",
    ):
        raise HTTPException(400, "Unknown status filter")
    if kind and kind not in approvals.KINDS:
        raise HTTPException(400, "Unknown kind filter")
    cursor_parts = _parse_cursor(cursor)
    stmt = select(
        McpApprovalRequest.id,
        McpApprovalRequest.created_at,
        McpApprovalRequest.target,
    ).where(McpApprovalRequest.tenant_id == ctx.tenant_id)
    if status == "decided":
        stmt = stmt.where(
            McpApprovalRequest.status.in_(
                ("approved", "queued", "executing", "executed", "failed")
            )
        )
    elif status:
        stmt = stmt.where(McpApprovalRequest.status == status)
    if kind:
        stmt = stmt.where(McpApprovalRequest.kind == kind)
    if cursor_parts:
        created, row_id = cursor_parts
        stmt = stmt.where(
            or_(
                McpApprovalRequest.created_at < created,
                and_(
                    McpApprovalRequest.created_at == created,
                    McpApprovalRequest.id < row_id,
                ),
            )
        )
    # Lightweight scan then branch visibility so a member never learns a
    # hidden branch's draft exists.
    fetched = list(
        (
            await db.execute(
                stmt.order_by(
                    McpApprovalRequest.created_at.desc(), McpApprovalRequest.id.desc()
                ).limit(MAX_VISIBLE_SCAN)
            )
        ).all()
    )
    visible = [row for row in fetched if approvals.can_view(ctx, row.target)]
    total = len(visible)
    page_meta = visible[offset : offset + limit]
    page_ids = [row.id for row in page_meta]
    by_id: dict[str, McpApprovalRequest] = {}
    if page_ids:
        rows = (
            await db.execute(
                select(McpApprovalRequest).where(McpApprovalRequest.id.in_(page_ids))
            )
        ).scalars().all()
        by_id = {row.id: row for row in rows}
    page = [by_id[ident] for ident in page_ids if ident in by_id]
    has_more = offset + len(page) < total or len(fetched) >= MAX_VISIBLE_SCAN
    return {
        "items": [approvals.serialize_request(ctx, row) for row in page],
        "total": total,
        "next_cursor": (
            _encode_cursor(page_meta[-1].created_at, page_meta[-1].id)
            if has_more and page_meta
            else None
        ),
    }


@router.get("/pending-count")
async def pending_approval_count(
    ctx: TenantContext = Depends(require_perm("inbox.view")),
    db: AsyncSession = Depends(get_db),
):
    """Visible pending approval count for the header badge (bounded)."""
    if ctx.is_owner:
        total = (
            await db.execute(
                select(func.count(McpApprovalRequest.id)).where(
                    McpApprovalRequest.tenant_id == ctx.tenant_id,
                    McpApprovalRequest.status == "pending",
                )
            )
        ).scalar_one()
        return {"pending": int(total or 0)}
    # Members only see requests for branches they can view; target is a small
    # JSON object and pending queues are bounded, so inspect at most 500 rows.
    targets = (
        await db.execute(
            select(McpApprovalRequest.target)
            .where(
                McpApprovalRequest.tenant_id == ctx.tenant_id,
                McpApprovalRequest.status == "pending",
            )
            .limit(500)
        )
    ).scalars().all()
    visible = sum(
        1 for target in targets if approvals.can_view(ctx, target or {})
    )
    return {"pending": visible}


@router.post("/{request_id}/decision")
async def decide_approval(
    request_id: str,
    body: ApprovalDecisionIn,
    ctx: TenantContext = Depends(require_perm("inbox.view")),
    db: AsyncSession = Depends(get_db),
):
    """Approve or reject one draft; executable approvals queue a worker job."""
    try:
        row = await approvals.decide_request(
            db,
            ctx=ctx,
            request_id=request_id,
            decision=body.decision,
            note=body.note,
            text_override=body.text,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    executed = row.status == "executed"
    queued = row.status == "queued"
    if body.decision == "approve" and row.execution_kind:
        if queued:
            message = (
                "Approved and queued for background execution. "
                "The approval status updates as the worker runs it."
            )
        elif executed:
            result = row.result_ref if isinstance(row.result_ref, dict) else {}
            summary = str(result.get("summary") or "").strip()
            message = (
                "Approved and executed through the existing Sayvors pipeline."
                if not summary
                else f"Approved and executed through the existing Sayvors pipeline: {summary}."
            )
        elif row.status in ("executing", "approved"):
            message = "Approved; execution is already in progress."
        elif row.status == "failed":
            message = f"Approved, but execution failed: {row.error or 'unknown error'}"
        else:
            message = "Decision recorded."
    else:
        message = (
            "Decision recorded. No message was sent or published; this draft has no "
            "external execution."
            if body.decision == "approve"
            else "Draft rejected. Nothing was sent or published."
        )
    return {
        "request": approvals.serialize_request(ctx, row),
        "executed": executed,
        "queued": queued,
        "message": message,
    }


@router.get("/{request_id}/events")
async def approval_events(
    request_id: str,
    ctx: TenantContext = Depends(require_perm("inbox.view")),
    db: AsyncSession = Depends(get_db),
):
    """Read the bounded transition events for one visible draft."""
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.id == request_id,
                McpApprovalRequest.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None or not approvals.can_view(ctx, row.target):
        raise HTTPException(404, "Draft not found")
    events = await approvals.list_events_for(db, ctx.tenant_id, row.id)
    return {
        "events": [
            {
                "id": event.id,
                "action": event.action,
                "actor_kind": event.actor_kind,
                "actor_id": event.actor_id,
                "note": event.note,
                "created_at": event.created_at.isoformat() if event.created_at else None,
            }
            for event in events
        ]
    }
