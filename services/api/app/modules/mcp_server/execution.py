"""Durable queueing and stale-claim recovery for approved MCP actions.

Approved action requests execute on the unified jobs worker instead of the
approval HTTP request or the Auto Pilot MCP tool call. The job carries the
stable idempotency key ``mcp-exec:<request_id>`` so retries and concurrent
approvals cannot enqueue two executions of the same request.

Approval lifecycle for executable requests:

    pending -> queued -> executing -> executed | failed
                    ^         |
                    +-- stale claim recovery (bounded attempts)

``queued`` means the decision is recorded and the durable job exists.
``executing`` is claimed by ``executor.execute_approved_request`` on the
worker. If the worker dies mid-call, the jobs reaper releases the job lease
and ``recover_stale_executions`` requeues the approval claim while attempts
remain; after ``MAX_EXECUTION_ATTEMPTS`` the request fails visibly instead of
looping forever.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..jobs.models import Job, JobStatus
from ..jobs.service import submit_job
from ..jobs.types import JobType
from .models import (
    McpApprovalEvent,
    McpApprovalRequest,
    McpExecutionEffect,
)

logger = logging.getLogger(__name__)

EXECUTION_IDEMPOTENCY_PREFIX = "mcp-exec:"
MAX_EXECUTION_ATTEMPTS = 3

# Must stay below the jobs runner's 300s lease. The reaper first releases
# expired job leases, then recovers approval claims whose worker died; a
# re-claimed approval is never parked behind a dead job idempotency key.
STALE_EXECUTION_SECONDS = 240
# Refresh execution_heartbeat_at well before the stale window so a live slow
# provider call is never mistaken for a crashed worker.
EXECUTION_HEARTBEAT_SECONDS = max(1, STALE_EXECUTION_SECONDS // 3)

UNKNOWN_EFFECT_MESSAGE = (
    "Execution was interrupted after starting an external action; its outcome "
    "is unknown. Verify the provider (for example the sent comment, DM, post, "
    "or review request) before creating a new request."
)


class ExecutionEffectUnknown(RuntimeError):
    """A recovered attempt found an external effect whose result is unknown."""


def execution_idempotency_key(request_id: str) -> str:
    return f"{EXECUTION_IDEMPOTENCY_PREFIX}{request_id}"


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def touch_execution_claim(
    db: AsyncSession,
    *,
    request_id: str,
    tenant_id: str,
    attempt: int,
    now: datetime | None = None,
) -> bool:
    """Heartbeat one executing claim, fenced by attempt number.

    Returns False once the row is no longer owned by this exact attempt
    (recovered, reclaimed, executed, or failed), so the caller can stop.
    """
    stamp = now or datetime.now(timezone.utc)
    result = await db.execute(
        update(McpApprovalRequest)
        .where(
            McpApprovalRequest.id == str(request_id),
            McpApprovalRequest.tenant_id == str(tenant_id),
            McpApprovalRequest.status == "executing",
            McpApprovalRequest.execution_attempts == int(attempt),
        )
        .values(execution_heartbeat_at=stamp, updated_at=stamp)
    )
    return (result.rowcount or 0) == 1


async def claim_or_replay_execution_effect(
    db: AsyncSession,
    *,
    request_id: str,
    tenant_id: str,
    attempt: int,
    kind: str,
) -> tuple[str, dict | None]:
    """Reserve the durable effect slot for this request, or replay a result.

    The row is committed before the handler runs any external call. Unique
    ``request_id`` is the race arbiter: a second concurrent/recovered attempt
    either replays the stored result (``status='succeeded'``) or fails closed
    because the provider outcome is unknown (``status='started'``).
    """
    request_key = str(request_id)
    existing = await db.get(McpExecutionEffect, request_key)
    if existing is None:
        db.add(
            McpExecutionEffect(
                request_id=request_key,
                tenant_id=str(tenant_id),
                attempt=int(attempt),
                kind=str(kind)[:32],
                status="started",
            )
        )
        try:
            await db.commit()
            return "run", None
        except IntegrityError:
            # Another attempt won the unique request_id insert.
            await db.rollback()
            existing = await db.get(McpExecutionEffect, request_key)
    if existing is None:
        raise RuntimeError("Could not claim the MCP execution effect.")
    if existing.status == "succeeded":
        stored = existing.result
        if not isinstance(stored, dict):
            stored = {"result": stored}
        return "replay", stored
    raise ExecutionEffectUnknown(UNKNOWN_EFFECT_MESSAGE)


async def mark_execution_effect_succeeded(
    db: AsyncSession,
    *,
    request_id: str,
    tenant_id: str,
    attempt: int,
    result: dict,
) -> None:
    """Persist the handler result before finalizing the approval row."""
    now = datetime.now(timezone.utc)
    updated = await db.execute(
        update(McpExecutionEffect)
        .where(
            McpExecutionEffect.request_id == str(request_id),
            McpExecutionEffect.tenant_id == str(tenant_id),
            McpExecutionEffect.attempt == int(attempt),
            McpExecutionEffect.status == "started",
        )
        .values(status="succeeded", result=result, error=None, updated_at=now)
    )
    if (updated.rowcount or 0) != 1:
        raise RuntimeError("MCP execution effect is no longer owned by this attempt.")
    await db.commit()


async def finalize_execution_succeeded(
    db: AsyncSession,
    *,
    request_id: str,
    tenant_id: str,
    attempt: int,
    result: dict,
    now: datetime | None = None,
) -> bool:
    """Fence the terminal success update to the exact attempt that claimed it."""
    stamp = now or datetime.now(timezone.utc)
    updated = await db.execute(
        update(McpApprovalRequest)
        .where(
            McpApprovalRequest.id == str(request_id),
            McpApprovalRequest.tenant_id == str(tenant_id),
            McpApprovalRequest.status == "executing",
            McpApprovalRequest.execution_attempts == int(attempt),
        )
        .values(
            status="executed",
            executed_at=stamp,
            error=None,
            result_ref=result,
            execution_heartbeat_at=None,
            updated_at=stamp,
        )
    )
    return (updated.rowcount or 0) == 1


async def finalize_execution_failed(
    db: AsyncSession,
    *,
    request_id: str,
    tenant_id: str,
    attempt: int,
    error: str,
    now: datetime | None = None,
) -> bool:
    """Fence the terminal failure update to the exact attempt that claimed it."""
    stamp = now or datetime.now(timezone.utc)
    updated = await db.execute(
        update(McpApprovalRequest)
        .where(
            McpApprovalRequest.id == str(request_id),
            McpApprovalRequest.tenant_id == str(tenant_id),
            McpApprovalRequest.status == "executing",
            McpApprovalRequest.execution_attempts == int(attempt),
        )
        .values(
            status="failed",
            error=(error or "Execution failed")[:1000],
            execution_heartbeat_at=None,
            updated_at=stamp,
        )
    )
    return (updated.rowcount or 0) == 1


async def enqueue_execution(
    db: AsyncSession,
    *,
    tenant_id: str,
    request_id: str,
    actor_user_id: str | None = None,
) -> Job:
    """Create (or return) the durable execution job for one request.

    The caller commits the session together with the approval status/event,
    so an approval decision and its job are atomic.
    """
    return await submit_job(
        db,
        tenant_id=tenant_id,
        job_type=JobType.mcp_execute_action.value,
        payload={"request_id": str(request_id), "actor_user_id": actor_user_id},
        idempotency_key=execution_idempotency_key(str(request_id)),
        subject_type="mcp_approval_request",
        subject_id=str(request_id),
        lane_key=str(request_id),
    )


async def _ensure_job_queued(
    db: AsyncSession,
    *,
    tenant_id: str,
    request_id: str,
    actor_user_id: str | None = None,
) -> Job | None:
    """Make the request's execution job claimable again after a stale claim."""
    key = execution_idempotency_key(request_id)
    job = (
        await db.execute(
            select(Job).where(
                Job.tenant_id == tenant_id,
                Job.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if job is None:
        return await enqueue_execution(
            db,
            tenant_id=tenant_id,
            request_id=request_id,
            actor_user_id=actor_user_id,
        )

    now = datetime.now(timezone.utc)
    if job.status == JobStatus.running.value:
        lease = _aware(job.lease_expires_at)
        if lease is not None and lease > now:
            # A live worker still owns this job lease; do not steal it.
            return job

    # Terminal or expired jobs cannot be reclaimed by the normal runner.
    # Reset the row in place because the unique idempotency key prevents a
    # second job row for the same approval request.
    if job.status in (
        JobStatus.succeeded.value,
        JobStatus.failed.value,
        JobStatus.dead.value,
        JobStatus.cancelled.value,
    ):
        job.attempts = 0
        job.error_code = None
        job.last_error = None
        job.external_intent = None
        job.external_result = None
    job.status = JobStatus.queued.value
    job.next_run_at = now
    job.lease_owner = None
    job.lease_expires_at = None
    job.updated_at = now
    payload = {**(job.payload or {}), "request_id": str(request_id)}
    if actor_user_id is not None:
        payload["actor_user_id"] = actor_user_id
    job.payload = payload
    db.add(job)
    return job


async def recover_stale_executions(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    stale_after_seconds: int = STALE_EXECUTION_SECONDS,
    limit: int = 100,
) -> int:
    """Requeue or fail approval requests stuck in ``executing``.

    A crash after the executor's atomic claim leaves ``status='executing'``.
    The job lease expiry returns the job to the queue; this sweep returns the
    approval claim too, bounded by ``MAX_EXECUTION_ATTEMPTS``. Rows whose job
    still holds a live lease are skipped so an in-flight call is untouched.
    Rows whose execution heartbeat is still fresh are also left alone.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=max(1, int(stale_after_seconds)))
    activity = func.coalesce(
        McpApprovalRequest.execution_heartbeat_at,
        McpApprovalRequest.execution_started_at,
    )
    rows = list(
        (
            await db.execute(
                select(McpApprovalRequest)
                .where(
                    McpApprovalRequest.status == "executing",
                    McpApprovalRequest.execution_kind.isnot(None),
                    McpApprovalRequest.execution_started_at.isnot(None),
                    or_(
                        and_(
                            McpApprovalRequest.execution_heartbeat_at.is_(None),
                            McpApprovalRequest.execution_started_at <= cutoff,
                        ),
                        McpApprovalRequest.execution_heartbeat_at <= cutoff,
                    ),
                )
                .order_by(activity.asc())
                .limit(max(1, min(int(limit or 100), 500)))
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()
    )
    recovered = 0
    active_job_states = (
        JobStatus.accepted.value,
        JobStatus.queued.value,
        JobStatus.running.value,
        JobStatus.retrying.value,
        JobStatus.blocked.value,
    )
    for row in rows:
        key = execution_idempotency_key(row.id)
        job = (
            await db.execute(
                select(Job).where(
                    Job.tenant_id == row.tenant_id,
                    Job.idempotency_key == key,
                )
            )
        ).scalar_one_or_none()
        if job is not None and job.status == JobStatus.running.value:
            lease = _aware(job.lease_expires_at)
            if lease is not None and lease > now:
                continue

        effect = await db.get(McpExecutionEffect, row.id)
        if effect is not None and effect.status == "succeeded":
            # The handler already produced its result and persisted the
            # durable effect, then the worker died before finalizing the
            # approval row. Finish from the recorded result without rerunning.
            stored = effect.result
            result = stored if isinstance(stored, dict) else {"result": stored}
            row.status = "executed"
            row.executed_at = now
            row.result_ref = result
            row.error = None
            row.execution_heartbeat_at = None
            row.updated_at = now
            db.add(row)
            db.add(
                McpApprovalEvent(
                    request_id=row.id,
                    tenant_id=row.tenant_id,
                    action="executed",
                    actor_kind="system",
                    actor_id=None,
                    note="Recovered completed external action from the durable effect record",
                )
            )
            recovered += 1
            continue

        if effect is not None:
            # The external call started, but no result was recorded. Replaying
            # a provider send (Meta comment/DM, review request) could
            # double-apply, so fail visibly instead of retrying.
            message = UNKNOWN_EFFECT_MESSAGE
            row.status = "failed"
            row.error = message
            row.execution_heartbeat_at = None
            row.updated_at = now
            db.add(row)
            db.add(
                McpApprovalEvent(
                    request_id=row.id,
                    tenant_id=row.tenant_id,
                    action="failed",
                    actor_kind="system",
                    actor_id=None,
                    note=message,
                )
            )
            if job is not None and job.status in active_job_states:
                job.status = JobStatus.cancelled.value
                job.error_code = "mcp_effect_outcome_unknown"
                job.last_error = message
                job.lease_owner = None
                job.lease_expires_at = None
                job.updated_at = now
                db.add(job)
            recovered += 1
            continue

        attempts = int(row.execution_attempts or 0)
        if attempts >= MAX_EXECUTION_ATTEMPTS:
            message = (
                "Execution did not finish after "
                f"{MAX_EXECUTION_ATTEMPTS} attempt(s); the worker claim was "
                "recovered as stale. Create a new request."
            )
            row.status = "failed"
            row.error = message
            row.execution_heartbeat_at = None
            row.updated_at = now
            db.add(row)
            db.add(
                McpApprovalEvent(
                    request_id=row.id,
                    tenant_id=row.tenant_id,
                    action="failed",
                    actor_kind="system",
                    actor_id=None,
                    note=message,
                )
            )
            if job is not None and job.status in active_job_states:
                job.status = JobStatus.cancelled.value
                job.error_code = "stale_claim_exhausted"
                job.last_error = message
                job.lease_owner = None
                job.lease_expires_at = None
                job.updated_at = now
                db.add(job)
            recovered += 1
            continue

        row.status = "queued"
        row.execution_started_at = None
        row.execution_heartbeat_at = None
        row.error = None
        row.updated_at = now
        db.add(row)
        db.add(
            McpApprovalEvent(
                request_id=row.id,
                tenant_id=row.tenant_id,
                action="requeued",
                actor_kind="system",
                actor_id=None,
                note=(
                    "Recovered stale execution claim "
                    f"(attempt {attempts} of {MAX_EXECUTION_ATTEMPTS})"
                ),
            )
        )
        await _ensure_job_queued(
            db,
            tenant_id=row.tenant_id,
            request_id=row.id,
            actor_user_id=row.decided_by,
        )
        recovered += 1

    if recovered:
        logger.info("Recovered %d stale MCP execution claim(s)", recovered)
    return recovered
