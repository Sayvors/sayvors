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

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..jobs.models import Job, JobStatus
from ..jobs.service import submit_job
from ..jobs.types import JobType
from .models import McpApprovalEvent, McpApprovalRequest

logger = logging.getLogger(__name__)

EXECUTION_IDEMPOTENCY_PREFIX = "mcp-exec:"
MAX_EXECUTION_ATTEMPTS = 3

# Must stay below the jobs runner's 300s lease. The reaper first releases
# expired job leases, then recovers approval claims whose worker died; a
# re-claimed approval is never parked behind a dead job idempotency key.
STALE_EXECUTION_SECONDS = 240


def execution_idempotency_key(request_id: str) -> str:
    return f"{EXECUTION_IDEMPOTENCY_PREFIX}{request_id}"


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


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
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=max(1, int(stale_after_seconds)))
    rows = list(
        (
            await db.execute(
                select(McpApprovalRequest)
                .where(
                    McpApprovalRequest.status == "executing",
                    McpApprovalRequest.execution_kind.isnot(None),
                    McpApprovalRequest.execution_started_at.isnot(None),
                    McpApprovalRequest.execution_started_at <= cutoff,
                )
                .order_by(McpApprovalRequest.execution_started_at.asc())
                .limit(max(1, min(int(limit or 100), 500)))
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()
    )
    recovered = 0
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

        attempts = int(row.execution_attempts or 0)
        if attempts >= MAX_EXECUTION_ATTEMPTS:
            message = (
                "Execution did not finish after "
                f"{MAX_EXECUTION_ATTEMPTS} attempt(s); the worker claim was "
                "recovered as stale. Create a new request."
            )
            row.status = "failed"
            row.error = message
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
            if job is not None and job.status in (
                JobStatus.accepted.value,
                JobStatus.queued.value,
                JobStatus.running.value,
                JobStatus.retrying.value,
                JobStatus.blocked.value,
            ):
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
