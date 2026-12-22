"""Job handler: execute one approved MCP action request off the API path.

The approval decision inserts the durable job atomically with status=queued.
This handler runs on the publishing lane and delegates to the existing
``mcp_server.executor`` claim + domain handlers. A retried job is idempotent:
an already executed/failed/cancelled request is skipped, and a stale
``executing`` claim is re-claimed by the executor only after its stale
window has elapsed.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select


async def handle_mcp_execute_action(job: Any, db: Any) -> dict:
    from ...mcp_server import executor
    from ...mcp_server.models import McpApprovalRequest

    payload = job.payload or {}
    request_id = str(payload.get("request_id") or job.subject_id or "").strip()
    if not request_id:
        raise ValueError("request_id missing from MCP execution job payload")

    before = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.id == request_id,
                McpApprovalRequest.tenant_id == job.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if before is None:
        return {"request_id": request_id, "status": "missing", "skipped": True}

    if before.execution_kind is None or before.status in (
        "pending",
        "rejected",
        "cancelled",
        "executed",
        "failed",
    ):
        return {
            "request_id": request_id,
            "status": before.status,
            "skipped": True,
        }

    actor_user_id = payload.get("actor_user_id")
    acted = int(before.execution_attempts or 0)
    row = await executor.execute_approved_request(
        db,
        request_id=request_id,
        actor_user_id=actor_user_id,
        tenant_id=job.tenant_id,
    )
    if row is None:
        return {"request_id": request_id, "status": "missing", "skipped": True}

    if (
        before.status == "executing"
        and row.status == "executing"
        and int(row.execution_attempts or 0) == acted
    ):
        # The request still has a fresh executing claim (or the worker lease
        # was reclaimed early). Raise so the jobs runner retries after the
        # stale-claim window instead of marking the job succeeded.
        raise RuntimeError(
            "MCP action execution claim is still in progress; retry after the claim window"
        )

    result_ref = row.result_ref if isinstance(row.result_ref, dict) else {}
    return {
        "request_id": request_id,
        "status": row.status,
        "execution_attempts": int(row.execution_attempts or 0),
        "summary": result_ref.get("summary"),
    }
