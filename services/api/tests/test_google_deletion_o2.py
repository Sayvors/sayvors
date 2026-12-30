"""O2: Google access and queued work are severed immediately on deletion."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.modules.channels import google_deletion
from app.modules.channels.google_deletion import disconnect_google_on_deletion
from app.modules.channels.models import Channel, ReviewReply
from app.modules.jobs.models import Job, JobStatus
from app.modules.posts.models import LocationPost
from app.modules.users.account_deletion import request_deletion
from app.modules.users.models import User


def _reply(db, channel_id: str) -> ReviewReply:
    row = ReviewReply(
        id=str(uuid.uuid4()),
        channel_id=channel_id,
        review_id=f"reviews/{uuid.uuid4()}",
        rating=5,
        review_text="Great",
        reviewer_name="Guest",
        reply_text="Thank you",
        status="pending_approval",
    )
    db.add(row)
    return row


@pytest.mark.asyncio
async def test_disconnect_google_on_deletion_revokes_and_cancels_everything(
    db, user_id, channel_id, monkeypatch
):
    channel = await db.get(Channel, channel_id)
    channel.access_token = "enc-access"
    channel.refresh_token = "enc-refresh"
    _reply(db, channel_id)
    db.add(LocationPost(
        id=str(uuid.uuid4()), user_id=user_id, listing_id="loc",
        title="Scheduled", status="scheduled",
    ))
    db.add(Job(
        id=str(uuid.uuid4()), tenant_id=user_id, job_type="publish_post",
        lane="default", lane_key="k", status=JobStatus.queued.value,
    ))
    await db.commit()

    calls: list[tuple] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            calls.append(("post", url, kwargs))
            return SimpleNamespace(status_code=200)

        async def get(self, url, **kwargs):
            calls.append(("get", url, kwargs))
            return SimpleNamespace(status_code=200, json=lambda: {"admins": []})

        async def delete(self, url, **kwargs):
            calls.append(("delete", url, kwargs))
            return SimpleNamespace(status_code=204)

    monkeypatch.setattr(google_deletion.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(google_deletion, "decrypt_token", lambda v: "plain-token")

    result = await disconnect_google_on_deletion(db, user_id)
    assert result["channels_disconnected"] == 1
    assert result["tokens_revoked"] == 1
    assert result["queued_replies_cancelled"] == 1
    assert result["scheduled_posts_cancelled"] == 1
    assert result["jobs_cancelled"] == 1
    assert any(c[0] == "post" and "revoke" in c[1] for c in calls)

    await db.refresh(channel)
    assert channel.status == "disconnected"
    assert channel.access_token is None and channel.refresh_token is None
    reply = (await db.execute(__import__("sqlalchemy").select(ReviewReply))).scalars().first()
    assert reply.status == "rejected"


@pytest.mark.asyncio
async def test_owner_deletion_request_disconnects_google_immediately(
    db, user_id, channel_id, monkeypatch
):
    seen: list[str] = []

    async def fake_disconnect(_db, tenant_id):
        seen.append(tenant_id)
        return {"channels_disconnected": 1}

    monkeypatch.setattr(
        "app.modules.channels.google_deletion.disconnect_google_on_deletion",
        fake_disconnect,
    )
    user = User(
        id=user_id,
        email="o2-test@sayvors.com",
        first_name="O2",
        last_name="Owner",
        password_hash="x",
        onboarded=True,
    )
    db.add(user)
    await db.commit()
    await request_deletion(db, user)
    assert seen == [user_id]
