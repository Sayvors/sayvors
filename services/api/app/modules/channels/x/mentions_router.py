"""X mentions API: list, draft, send and discard (tenant-scoped).

Sending is always explicit: nothing here posts publicly on its own. The
service claims the row atomically before calling X.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.deps import get_current_user, get_db
from ....modules.team.context import TenantContext, require_perm, tenant_id_of
from ...users.models import User
from ..models import XMention
from . import mentions as _service

router = APIRouter(prefix="/api/v1/channels/x/mentions", tags=["x-mentions"])


class MentionOut(BaseModel):
    id: str
    post_id: str
    author_username: str | None
    author_name: str | None
    text: str
    kind: str
    status: str
    draft_text: str | None
    reply_post_id: str | None
    last_error: str | None
    decision: str | None
    decision_reason: str | None
    action_status: str | None
    created_at: datetime
    url: str


class MentionListOut(BaseModel):
    items: list[MentionOut]
    total: int


class ReplyIn(BaseModel):
    # X accepts 280 characters unless the account has Premium.
    text: str = Field(min_length=1, max_length=280)


def _out(row: XMention) -> MentionOut:
    handle = row.author_username
    url = (
        f"https://x.com/{handle}/status/{row.post_id}"
        if handle
        else f"https://x.com/i/status/{row.post_id}"
    )
    return MentionOut(
        id=row.id,
        post_id=row.post_id,
        author_username=row.author_username,
        author_name=row.author_name,
        text=row.text,
        kind=row.kind,
        status=row.status,
        draft_text=row.draft_text,
        reply_post_id=row.reply_post_id,
        last_error=row.last_error,
        decision=row.decision,
        decision_reason=row.decision_reason,
        action_status=row.action_status,
        created_at=row.created_at,
        url=url,
    )


@router.get("", response_model=MentionListOut)
async def list_mentions(
    channel_id: str,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        rows, total = await _service.list_mentions(
            db,
            tenant_id=tenant_id_of(user),
            channel_id=channel_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except ValueError as e:
        raise HTTPException(404, str(e))
    return MentionListOut(items=[_out(row) for row in rows], total=total)


@router.post("/{mention_id}/draft", response_model=MentionOut)
async def save_draft(
    mention_id: str,
    body: ReplyIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await _service.save_draft(
            db, tenant_id=tenant_id_of(user), mention_id=mention_id, text=body.text
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _out(row)


@router.post("/{mention_id}/send", response_model=MentionOut)
async def send_reply(
    mention_id: str,
    body: ReplyIn | None = None,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await _service.send_reply(
            db,
            tenant_id=tenant_id_of(user),
            mention_id=mention_id,
            text=body.text if body else None,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _out(row)


@router.post("/{mention_id}/discard", response_model=MentionOut)
async def discard(
    mention_id: str,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await _service.discard(
            db, tenant_id=tenant_id_of(user), mention_id=mention_id
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _out(row)
