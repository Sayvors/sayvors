"""Workspace MCP preferences: optional Auto Pilot auto-approval.

Defaults fail closed: every executable MCP action request waits in
``mcp_approval_requests`` until a logged-in Sayvors user with the matching
permission approves it. When the workspace owner explicitly enables
``auto_approve_actions`` (Settings -> Connections), newly created executable
requests are approved by the workspace Auto Pilot actor and immediately run
through the same ``executor`` path with all domain/policy re-checks. Draft-only
Phase 2 rows keep ``execution_kind`` NULL and never execute.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS: dict[str, bool] = {"auto_approve_actions": False}


def normalize_settings(raw) -> dict[str, bool]:
    source = raw if isinstance(raw, dict) else {}
    return {"auto_approve_actions": source.get("auto_approve_actions") is True}


async def get_settings(db, tenant_id: str) -> dict[str, bool]:
    """Read the workspace owner's MCP settings; missing row -> safe defaults."""
    from ..users.models import User

    owner = (
        await db.execute(
            select(User).where(User.id == str(tenant_id))
        )
    ).scalar_one_or_none()
    if owner is None:
        return dict(DEFAULT_SETTINGS)
    return normalize_settings(owner.mcp_settings)


async def set_settings(
    db, tenant_id: str, *, auto_approve_actions: bool
) -> dict[str, bool]:
    """Persist the explicit Auto Pilot toggle on the workspace owner row."""
    from ..users.models import User

    owner = (
        await db.execute(
            select(User).where(User.id == str(tenant_id))
        )
    ).scalar_one_or_none()
    if owner is None:
        raise LookupError("Workspace owner not found")
    data = normalize_settings(owner.mcp_settings)
    data["auto_approve_actions"] = bool(auto_approve_actions)
    owner.mcp_settings = data
    await db.commit()
    return dict(data)


async def auto_approve_enabled(db, tenant_id: str) -> bool:
    return bool((await get_settings(db, tenant_id)).get("auto_approve_actions"))


async def auto_approve_and_execute(db, *, tenant_id: str, request_id: str):
    """Approve one pending executable request as Auto Pilot, then execute it.

    Returns the resulting row (executed/failed) or None if the workspace owner
    cannot be resolved (fail closed: request stays pending). Human/permission
    authorization was established when the workspace owner enabled Auto Pilot;
    executor still re-validates targets, status and policy gates.
    """
    from ..users.models import User
    from . import executor
    from .models import McpApprovalEvent, McpApprovalRequest

    owner = (
        await db.execute(
            select(User).where(User.id == str(tenant_id))
        )
    ).scalar_one_or_none()
    if owner is None:
        logger.warning(
            "MCP Auto Pilot skipped: workspace owner missing for tenant=%s request=%s",
            tenant_id,
            request_id,
        )
        return None
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.id == str(request_id),
                McpApprovalRequest.tenant_id == str(tenant_id),
            )
        )
    ).scalar_one_or_none()
    if (
        row is None
        or row.status != "pending"
        or row.execution_kind is None
    ):
        return row
    row.status = "approved"
    row.decided_by = None
    row.decided_at = datetime.now(timezone.utc)
    row.decision_note = "Auto-approved by workspace MCP Auto Pilot"
    db.add(
        McpApprovalEvent(
            request_id=row.id,
            tenant_id=row.tenant_id,
            action="auto_approved",
            actor_kind="autopilot",
            actor_id=owner.id,
            note="Workspace MCP Auto Pilot",
        )
    )
    await db.commit()
    await db.refresh(row)
    return await executor.execute_approved_request(
        db,
        request_id=row.id,
        actor_user_id=owner.id,
    )
