"""Approval-gated Google review reply edit/delete/batch MCP tools."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import ClassVar

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel, ReviewReply
from app.modules.channels.service import encrypt_token
from app.modules.mcp_server.models import McpApprovalRequest

pytestmark = pytest.mark.asyncio


def _channel(user_id: str) -> Channel:
    return Channel(
        id="reply-ch",
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="account-1",
        listing_key="loc-reply",
        display_name="Sayvors Riyadh",
        status="active",
        access_token=encrypt_token("access-token"),
        refresh_token=encrypt_token("refresh-token"),
        metadata_json=json.dumps({"location_id": "loc-reply"}),
    )


def _reply(
    reply_id: str,
    *,
    status: str = "pending_approval",
    text: str = "Thanks for visiting!",
    review_suffix: str = "r1",
    channel_id: str = "reply-ch",
) -> ReviewReply:
    return ReviewReply(
        id=reply_id,
        channel_id=channel_id,
        review_id=f"accounts/account-1/locations/loc-reply/reviews/{review_suffix}",
        rating=5,
        review_text="Great place",
        reviewer_name="Nora",
        reply_text=text,
        status=status,
    )


@contextmanager
def _mcp_context(tenant: str):
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.constants import SUPPORTED_SCOPES

    tenant_token = auth._current_tenant.set(tenant)
    scope_token = auth._current_scopes.set(frozenset(SUPPORTED_SCOPES))
    try:
        yield
    finally:
        auth._current_scopes.reset(scope_token)
        auth._current_tenant.reset(tenant_token)


def _wire(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)
    return factory


class FakeReviewClient:
    """Configurable GoogleReviewsClient stand-in shared across handlers."""

    instances: ClassVar[list[FakeReviewClient]] = []
    reject_reviews: ClassVar[set[str]] = set()

    def __init__(self, access, refresh=None):
        self.access = access
        self.refresh = refresh
        self.calls: list[tuple] = []
        self.closed = 0
        FakeReviewClient.instances.append(self)

    async def refresh_access_token(self):
        self.calls.append(("refresh",))
        return "new-access"

    async def reply_to_review(self, review_id, comment):
        self.calls.append(("reply", review_id, comment))

    async def read_reply_state(self, review_id):
        self.calls.append(("state", review_id))
        if review_id in FakeReviewClient.reject_reviews:
            return {
                "state": "rejected",
                "policy_violation": "promotional",
                "updated_at": None,
            }
        return {
            "state": "approved",
            "policy_violation": None,
            "updated_at": datetime(2026, 12, 20, 9, 0, tzinfo=UTC),
        }

    async def delete_reply(self, review_id):
        self.calls.append(("delete", review_id))

    async def close(self):
        self.closed += 1


def _patch_google(monkeypatch):
    from app.config import settings

    FakeReviewClient.instances = []
    FakeReviewClient.reject_reviews = set()
    monkeypatch.setattr(settings, "GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(
        "app.modules.channels.google_reviews.GoogleReviewsClient",
        FakeReviewClient,
    )

    async def _noop_store(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "app.modules.channels.reviews_worker._store_reply_message", _noop_store
    )


async def test_review_reply_edit_request_and_execute(db, user_id, monkeypatch):
    db.add(_channel(user_id))
    db.add(_reply("rr-posted", status="posted", text="Old reply"))
    db.add(_reply("rr-pending", status="pending_approval", text="Draft"))
    await db.commit()
    _wire(db, monkeypatch)
    _patch_google(monkeypatch)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.review_actions import (
        sayvors_request_review_reply_edit,
    )

    with _mcp_context(user_id):
        empty = await sayvors_request_review_reply_edit("rr-posted", "   ")
        assert "reply_text cannot be empty" in empty
        long_text = await sayvors_request_review_reply_edit(
            "rr-posted", "x" * 4001
        )
        assert "at most 4000" in long_text
        missing = await sayvors_request_review_reply_edit("nope", "Hi")
        assert "not found in this workspace" in missing
        same = await sayvors_request_review_reply_edit(
            "rr-posted", "Old reply"
        )
        assert "unchanged" in same

        out = await sayvors_request_review_reply_edit(
            "rr-posted",
            "Updated public reply",
            idempotency_key="edit-1",
        )
        assert "Action request — Edit Google review reply" in out
        assert "Nothing has run yet" in out
        replay = await sayvors_request_review_reply_edit(
            "rr-posted",
            "Updated public reply",
            idempotency_key="edit-1",
        )
        assert "Existing request returned" in replay

    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "review_reply_edit",
            )
        )
    ).scalar_one()
    assert row.status == "pending"
    assert row.execution_kind == "review_reply_edit"
    assert row.target == {"channel_id": "reply-ch", "reply_id": "rr-posted"}
    row.status = "approved"
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert executed.status == "executed", executed.error
    assert executed.result_ref["edited"] is True
    assert executed.result_ref["google_reply_state"] == "approved"
    client = FakeReviewClient.instances[-1]
    assert ("reply", "accounts/account-1/locations/loc-reply/reviews/r1", "Updated public reply") in client.calls
    reply = (
        await db.execute(
            select(ReviewReply)
            .where(ReviewReply.id == "rr-posted")
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert reply.reply_text == "Updated public reply"
    assert reply.status == "posted"
    assert reply.error is None
    assert reply.generation_attempt == 2
    assert client.closed == 1


async def test_review_reply_edit_rejected_marks_failed(db, user_id, monkeypatch):
    db.add(_channel(user_id))
    db.add(_reply("rr-pending", status="pending_approval", text="Draft"))
    await db.commit()
    _wire(db, monkeypatch)
    _patch_google(monkeypatch)
    FakeReviewClient.reject_reviews = {
        "accounts/account-1/locations/loc-reply/reviews/r1"
    }
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.review_actions import (
        sayvors_request_review_reply_edit,
    )

    with _mcp_context(user_id):
        out = await sayvors_request_review_reply_edit(
            "rr-pending", "Edited text"
        )
        assert "Edit Google review reply" in out
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "review_reply_edit",
            )
        )
    ).scalar_one()
    row.status = "approved"
    await db.commit()
    failed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert failed.status == "failed"
    assert "promotional" in (failed.error or "")
    reply = (
        await db.execute(
            select(ReviewReply)
            .where(ReviewReply.id == "rr-pending")
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert reply.status == "failed"
    assert reply.reply_text == "Edited text"
    assert "promotional" in (reply.error or "")


async def test_review_reply_delete_request_and_execute(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    db.add(_reply("rr-posted", status="posted", text="Live reply"))
    db.add(_reply("rr-pending", status="pending_approval"))
    await db.commit()
    _wire(db, monkeypatch)
    _patch_google(monkeypatch)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.review_actions import (
        sayvors_request_review_reply_delete,
    )

    with _mcp_context(user_id):
        not_posted = await sayvors_request_review_reply_delete("rr-pending")
        assert "Only a reply posted on Google can be deleted" in not_posted
        missing = await sayvors_request_review_reply_delete("nope")
        assert "not found in this workspace" in missing
        out = await sayvors_request_review_reply_delete(
            "rr-posted", idempotency_key="del-1"
        )
        assert "Action request — Delete Google review reply" in out
        assert "cannot be undone" in out

    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "review_reply_delete",
            )
        )
    ).scalar_one()
    row.status = "approved"
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert executed.status == "executed", executed.error
    assert executed.result_ref["deleted"] is True
    assert executed.result_ref["already_gone"] is False
    client = FakeReviewClient.instances[-1]
    assert ("delete", "accounts/account-1/locations/loc-reply/reviews/r1") in client.calls
    reply = (
        await db.execute(
            select(ReviewReply)
            .where(ReviewReply.id == "rr-posted")
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert reply.status == "rejected"
    assert reply.reply_external_id is None
    assert reply.google_reply_state is None


async def test_batch_review_replies_validation_and_partial_execution(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    db.add_all(
        [
            _reply("rr-1", text="Reply one", review_suffix="r1"),
            _reply("rr-2", text="Reply two", review_suffix="r2"),
            _reply("rr-posted", status="posted", review_suffix="r3"),
        ]
    )
    await db.commit()
    _wire(db, monkeypatch)
    _patch_google(monkeypatch)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.review_actions import (
        sayvors_request_batch_review_replies,
    )

    with _mcp_context(user_id):
        empty = await sayvors_request_batch_review_replies([])
        assert "at least one pending" in empty
        too_many = await sayvors_request_batch_review_replies(
            [f"r{i}" for i in range(11)]
        )
        assert "at most 10" in too_many
        not_pending = await sayvors_request_batch_review_replies(
            ["rr-1", "rr-posted"]
        )
        assert "not pending approval" in not_pending
        missing = await sayvors_request_batch_review_replies(["rr-1", "nope"])
        assert "not found in this workspace" in missing

        out = await sayvors_request_batch_review_replies(
            ["rr-1", "rr-2", "rr-1"], idempotency_key="batch-1"
        )
        assert "Action request — Publish review replies (batch)" in out
        assert "Approving publishes 2 replies" in out

    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "review_reply_batch_publish",
            )
        )
    ).scalar_one()
    assert row.status == "pending"
    assert row.target == {
        "channel_id": "reply-ch",
        "reply_ids": ["rr-1", "rr-2"],
    }
    FakeReviewClient.reject_reviews = {
        "accounts/account-1/locations/loc-reply/reviews/r2"
    }
    row.status = "approved"
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert executed.status == "executed", executed.error
    result = executed.result_ref
    assert result["published"] == 1
    assert result["failed"] == 1
    assert result["skipped"] == 0
    assert result["partial"] is True
    statuses = {item["reply_id"]: item["status"] for item in result["results"]}
    assert statuses == {"rr-1": "published", "rr-2": "failed"}
    client = FakeReviewClient.instances[-1]
    assert ("reply", "accounts/account-1/locations/loc-reply/reviews/r1", "Reply one") in client.calls
    assert ("reply", "accounts/account-1/locations/loc-reply/reviews/r2", "Reply two") in client.calls
    replies = {
        reply.id: reply
        for reply in (
            await db.execute(
                select(ReviewReply).execution_options(populate_existing=True)
            )
        ).scalars().all()
    }
    assert replies["rr-1"].status == "posted"
    assert replies["rr-2"].status == "failed"
    assert "promotional" in (replies["rr-2"].error or "")


async def test_batch_review_replies_all_failed_marks_request_failed(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    db.add(_reply("rr-1", text="Reply one", review_suffix="r1"))
    await db.commit()
    _wire(db, monkeypatch)
    _patch_google(monkeypatch)
    FakeReviewClient.reject_reviews = {
        "accounts/account-1/locations/loc-reply/reviews/r1"
    }
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.review_actions import (
        sayvors_request_batch_review_replies,
    )

    with _mcp_context(user_id):
        out = await sayvors_request_batch_review_replies(["rr-1"])
        assert "Publish review replies (batch)" in out
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "review_reply_batch_publish",
            )
        )
    ).scalar_one()
    row.status = "approved"
    await db.commit()
    failed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert failed.status == "failed"
    assert "No review replies were published" in (failed.error or "")
