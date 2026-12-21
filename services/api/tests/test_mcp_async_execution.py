"""MCP approved-action async execution: durable jobs, worker, stale recovery."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.modules.jobs.models import Job
from app.modules.jobs.service import claim_due_jobs
from app.modules.mcp_server import approvals, executor
from app.modules.mcp_server.execution import (
    MAX_EXECUTION_ATTEMPTS,
    STALE_EXECUTION_SECONDS,
    execution_idempotency_key,
    recover_stale_executions,
)
from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio


class _Ctx:
    def __init__(self, tenant: str, user_id: str):
        self.tenant_id = tenant
        self.user = SimpleNamespace(id=user_id)

    def has(self, _perm: str) -> bool:
        return True

    def channel_level(self, _channel_id: str) -> str:
        return "edit"


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)
    monkeypatch.setattr("app.modules.jobs.runner.async_session", factory)
    monkeypatch.setattr("app.modules.jobs.service.async_session", factory)
    return factory


async def _owner(db, user_id: str) -> None:
    db.add(
        User(
            id=user_id,
            email=f"{user_id}@example.com",
            first_name="Owner",
            last_name="User",
            password_hash="x",
            tenant_id=user_id,
        )
    )
    await db.commit()


async def _make_request(db, user_id: str, *, request_id: str) -> McpApprovalRequest:
    row, _created = await approvals.create_request(
        db,
        tenant_id=user_id,
        kind="report_generate",
        target={"channel_id": "ch-async"},
        payload={"month": "2026-12"},
        idempotency_key=f"req-{request_id}",
        execution_kind="report_generate",
        actor_kind="pat",
        actor_id="tok-async",
    )
    assert row.id
    return row


async def test_decision_queues_durable_job_and_worker_executes(
    db, user_id, monkeypatch
):
    factory = _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-1")
    calls: list[str] = []

    async def _fake_handler(_db, *, row, target, payload, actor_user_id):
        calls.append(row.id)
        return {"summary": "report generated"}

    monkeypatch.setitem(executor._HANDLERS, "report_generate", _fake_handler)

    decided = await approvals.decide_request(
        db,
        ctx=_Ctx(user_id, user_id),
        request_id=row.id,
        decision="approve",
        note="ship it",
    )
    assert decided.status == "queued"
    assert calls == []  # approval path did not execute synchronously

    jobs = (
        await db.execute(
            select(Job).where(Job.tenant_id == user_id)
        )
    ).scalars().all()
    assert len(jobs) == 1
    job = jobs[0]
    assert job.idempotency_key == f"mcp-exec:{row.id}"
    assert job.job_type == "mcp.execute_action"
    assert job.lane == "publishing"
    assert job.status == "queued"
    assert job.subject_type == "mcp_approval_request"
    assert job.subject_id == row.id
    assert job.payload["request_id"] == row.id
    assert job.payload["actor_user_id"] == user_id

    from app.modules.jobs import runner as runner_module

    async with factory() as worker_db:
        claimed = await claim_due_jobs(
            worker_db, lane="publishing", worker_id="test-worker", limit=5
        )
        await worker_db.commit()
        assert [j.id for j in claimed] == [job.id]
        await runner_module.JobRunner(
            lane="publishing", worker_id="test-worker"
        )._process_job(claimed[0])

    async with factory() as check_db:
        done_request = await check_db.get(McpApprovalRequest, row.id)
        assert done_request is not None
        assert done_request.status == "executed"
        assert done_request.result_ref["summary"] == "report generated"
        assert done_request.execution_attempts == 1
        done_job = await check_db.get(Job, job.id)
        assert done_job is not None and done_job.status == "succeeded"
    assert calls == [row.id]


async def test_repeated_approval_does_not_enqueue_duplicate_job(
    db, user_id, monkeypatch
):
    _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-dup")
    ctx = _Ctx(user_id, user_id)
    for _ in range(2):
        decided = await approvals.decide_request(
            db, ctx=ctx, request_id=row.id, decision="approve"
        )
        assert decided.status == "queued"
    jobs = (
        await db.execute(select(Job).where(Job.tenant_id == user_id))
    ).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].idempotency_key == execution_idempotency_key(row.id)
    events = (
        await db.execute(
            select(McpApprovalEvent).where(
                McpApprovalEvent.request_id == row.id
            )
        )
    ).scalars().all()
    assert [e.action for e in events].count("queued") == 1


async def test_stale_executing_claim_is_recovered_and_requeued(
    db, user_id, monkeypatch
):
    factory = _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-stale")
    now = datetime.now(timezone.utc)
    row.status = "executing"
    row.execution_attempts = 1
    row.execution_started_at = now - timedelta(
        seconds=STALE_EXECUTION_SECONDS + 30
    )
    await db.commit()

    recovered = await recover_stale_executions(db, now=now)
    await db.commit()
    assert recovered == 1
    await db.refresh(row)
    assert row.status == "queued"
    assert row.execution_started_at is None
    job = (
        await db.execute(
            select(Job).where(
                Job.tenant_id == user_id,
                Job.idempotency_key == f"mcp-exec:{row.id}",
            )
        )
    ).scalar_one()
    assert job.status == "queued"
    assert job.job_type == "mcp.execute_action"
    events = (
        await db.execute(
            select(McpApprovalEvent).where(
                McpApprovalEvent.request_id == row.id
            )
        )
    ).scalars().all()
    assert any(e.action == "requeued" for e in events)

    # The requeued claim is executable by the normal worker claim path.
    async def _fake_handler(_db, *, row, target, payload, actor_user_id):
        return {"summary": "recovered and executed"}

    monkeypatch.setitem(executor._HANDLERS, "report_generate", _fake_handler)
    async with factory() as worker_db:
        await executor.execute_approved_request(
            worker_db, request_id=row.id, tenant_id=user_id
        )
    async with factory() as check_db:
        done = await check_db.get(McpApprovalRequest, row.id)
        assert done is not None
        assert done.status == "executed", done.error
        assert done.execution_attempts == 2


async def test_stale_claim_with_live_job_lease_is_left_alone(
    db, user_id, monkeypatch
):
    _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-live")
    now = datetime.now(timezone.utc)
    row.status = "executing"
    row.execution_attempts = 1
    row.execution_started_at = now - timedelta(
        seconds=STALE_EXECUTION_SECONDS + 30
    )
    db.add(
        Job(
            id="job-live-lease",
            tenant_id=user_id,
            job_type="mcp.execute_action",
            lane="publishing",
            status="running",
            priority=50,
            payload={"request_id": row.id},
            idempotency_key=execution_idempotency_key(row.id),
            subject_type="mcp_approval_request",
            subject_id=row.id,
            lane_key=row.id,
            attempts=0,
            max_attempts=5,
            next_run_at=now,
            lease_owner="live-worker",
            lease_expires_at=now + timedelta(seconds=120),
        )
    )
    await db.commit()

    assert await recover_stale_executions(db, now=now) == 0
    await db.refresh(row)
    assert row.status == "executing"


async def test_stale_claim_exhausts_attempt_budget_into_visible_failure(
    db, user_id, monkeypatch
):
    _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-exhausted")
    now = datetime.now(timezone.utc)
    row.status = "executing"
    row.execution_attempts = MAX_EXECUTION_ATTEMPTS
    row.execution_started_at = now - timedelta(
        seconds=STALE_EXECUTION_SECONDS + 30
    )
    await db.commit()

    assert await recover_stale_executions(db, now=now) == 1
    await db.commit()
    await db.refresh(row)
    assert row.status == "failed"
    assert "did not finish" in (row.error or "")
    events = (
        await db.execute(
            select(McpApprovalEvent).where(
                McpApprovalEvent.request_id == row.id,
                McpApprovalEvent.action == "failed",
            )
        )
    ).scalars().all()
    assert len(events) == 1


async def test_executor_reclaims_stale_executing_row_in_place(
    db, user_id, monkeypatch
):
    _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-reclaim")
    now = datetime.now(timezone.utc)
    row.status = "executing"
    row.execution_attempts = 1
    row.execution_started_at = now - timedelta(
        seconds=STALE_EXECUTION_SECONDS + 30
    )
    await db.commit()

    calls: list[str] = []

    async def _fake_handler(_db, *, row, target, payload, actor_user_id):
        calls.append(row.id)
        return {"summary": "reclaimed"}

    monkeypatch.setitem(executor._HANDLERS, "report_generate", _fake_handler)
    result = await executor.execute_approved_request(
        db, request_id=row.id, tenant_id=user_id
    )
    assert result is not None
    assert result.status == "executed", result.error
    assert result.execution_attempts == 2
    assert calls == [row.id]


async def test_jobs_reaper_recovers_stale_mcp_execution_and_queues_job(
    db, user_id, monkeypatch
):
    from app.modules.jobs.reaper import reap_in_session

    _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-reaper")
    now = datetime.now(timezone.utc)
    row.status = "executing"
    row.execution_attempts = 1
    row.execution_started_at = now - timedelta(
        seconds=STALE_EXECUTION_SECONDS + 60
    )
    await db.commit()

    totals = await reap_in_session(db)
    assert totals["mcp_executions_recovered"] == 1
    await db.refresh(row)
    assert row.status == "queued"
    job = (
        await db.execute(
            select(Job).where(
                Job.tenant_id == user_id,
                Job.idempotency_key == execution_idempotency_key(row.id),
            )
        )
    ).scalar_one()
    assert job.status == "queued"
    assert job.job_type == "mcp.execute_action"


async def test_executor_job_handler_is_tenant_scoped(db, user_id, monkeypatch):
    from app.modules.jobs.handlers.mcp_execute_action import (
        handle_mcp_execute_action,
    )

    _factory(db, monkeypatch)
    await _owner(db, user_id)
    row = await _make_request(db, user_id, request_id="async-tenant")
    # A job claiming another tenant must not execute this request.
    job = SimpleNamespace(
        tenant_id="other-tenant",
        subject_id=row.id,
        payload={"request_id": row.id},
    )
    result = await handle_mcp_execute_action(job, db)
    assert result["skipped"] is True
    await db.refresh(row)
    assert row.status == "pending"
