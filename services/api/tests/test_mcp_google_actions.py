"""Approval-gated Google media and post action tools (P2 parity).

Request creation is validated and tenant-scoped; nothing touches Google until
the shared executor runs on an approved request. Executor handlers re-check
location/media ownership and report provider refusals visibly.
"""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token
from app.modules.mcp_server.models import McpApprovalRequest
from app.modules.posts.models import LocationPost

pytestmark = pytest.mark.asyncio


def _channel(user_id: str, channel_id: str = "media-ch") -> Channel:
    return Channel(
        id=channel_id,
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="account-1",
        listing_key="loc-live",
        display_name="Sayvors Riyadh",
        status="active",
        access_token=encrypt_token("access-token"),
        refresh_token=encrypt_token("refresh-token"),
        metadata_json=json.dumps({"location_id": "loc-live"}),
    )


def _post(
    user_id: str,
    *,
    post_id: str = "post-1",
    google_post_id: str | None = "accounts/account-1/locations/loc-live/localPosts/p1",
) -> LocationPost:
    return LocationPost(
        id=post_id,
        user_id=user_id,
        listing_id="loc-live",
        location_name="Sayvors Riyadh",
        business_name="Sayvors",
        title="Old title",
        description="Old body",
        status="published" if google_post_id else "draft",
        post_type="update",
        google_post_id=google_post_id,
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


class FakeMediaClient:
    def __init__(self):
        self.calls: list[tuple] = []
        self.closed = 0
        self.created_category: str | None = None

    async def close(self):
        self.closed += 1

    async def start_media_upload(self, account_id, location_id):
        self.calls.append(("start_upload", account_id, location_id))
        return "uploads/ref-1"

    async def upload_media_bytes(self, ref, data, content_type):
        self.calls.append(("upload", ref, data, content_type))

    async def create_location_media(
        self,
        account_id,
        location_id,
        *,
        category="ADDITIONAL",
        data_ref=None,
        description=None,
        fresh_data_ref=None,
    ):
        self.created_category = category
        self.calls.append(
            (
                "create",
                account_id,
                location_id,
                category,
                data_ref,
                description,
            )
        )
        return {
            "name": f"accounts/{account_id}/locations/{location_id}/media/m-new",
            "mediaFormat": "PHOTO",
            "locationAssociation": {"category": category},
            "createTime": "2026-12-20T08:00:00Z",
            "description": description,
        }

    async def delete_media(self, name):
        self.calls.append(("delete", name))


async def test_google_media_add_and_delete_are_approval_gated(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    await db.commit()
    _wire(db, monkeypatch)
    fake = FakeMediaClient()

    from app.modules.locations import service as locations_service
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_actions import (
        sayvors_request_google_media_add,
        sayvors_request_google_media_delete,
    )

    async def _client(db_, channel_):
        return fake

    monkeypatch.setattr(locations_service, "_google_client", _client)

    async def _invalidate(*args, **kwargs):
        return None

    monkeypatch.setattr(executor, "_invalidate_google_media_cache", _invalidate)
    monkeypatch.setattr(
        "app.core.pinned_http.fetch_pinned_media",
        lambda url, max_bytes: (b"image-bytes", "image/jpeg"),
    )

    with _mcp_context(user_id):
        added = await sayvors_request_google_media_add(
            "media-ch",
            "https://cdn.example.com/front.jpg",
            category="exterior",
            description="Front entrance",
            idempotency_key="media-add-1",
        )
        assert "Action request — Add Google media" in added
        assert "Nothing has run yet" in added
        assert "Nothing has been added yet" in added
        assert fake.calls == []

        replay = await sayvors_request_google_media_add(
            "media-ch",
            "https://cdn.example.com/front.jpg",
            category="exterior",
            description="Front entrance",
            idempotency_key="media-add-1",
        )
        assert "Existing request returned" in replay

        bad_url = await sayvors_request_google_media_add(
            "media-ch", "ftp://example.com/x.jpg"
        )
        assert "source_url must be a valid" in bad_url
        bad_cat = await sayvors_request_google_media_add(
            "media-ch", "https://cdn.example.com/x.jpg", category="bogus"
        )
        assert "Invalid media category" in bad_cat
        cover_desc = await sayvors_request_google_media_add(
            "media-ch",
            "https://cdn.example.com/x.jpg",
            category="COVER",
            description="not allowed",
        )
        assert "not allowed for COVER" in cover_desc

        delete_bad = await sayvors_request_google_media_delete(
            "media-ch", "accounts/other/locations/loc-live/media/m1"
        )
        assert "does not belong to this Google location" in delete_bad

    rows = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_media_add",
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    add_row = rows[0]
    assert add_row.status == "pending"
    assert add_row.execution_kind == "google_media_add"
    assert add_row.target == {"channel_id": "media-ch"}

    add_row.status = "approved"
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id=add_row.id, actor_user_id=user_id
    )
    assert executed.status == "executed", executed.error
    result = executed.result_ref
    assert result["added"] is True
    assert result["media"]["name"].endswith("/media/m-new")
    assert result["category_fallback"] is None
    assert fake.created_category == "EXTERIOR"
    create_call = next(c for c in fake.calls if c[0] == "create")
    assert create_call[3] == "EXTERIOR"
    assert create_call[5] == "Front entrance"
    assert fake.closed >= 1

    media_name = "accounts/account-1/locations/loc-live/media/m-new"
    with _mcp_context(user_id):
        deleted = await sayvors_request_google_media_delete(
            "media-ch", media_name, idempotency_key="media-del-1"
        )
        assert "Action request — Delete Google media" in deleted
        assert "cannot undo it" in deleted
    del_row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_media_delete",
            )
        )
    ).scalar_one()
    assert del_row.status == "pending"
    del_row.status = "approved"
    await db.commit()
    deleted_result = await executor.execute_approved_request(
        db, request_id=del_row.id, actor_user_id=user_id
    )
    assert deleted_result.status == "executed", deleted_result.error
    assert deleted_result.result_ref["deleted"] is True
    assert ("delete", media_name) in fake.calls


async def test_google_media_add_fetch_failure_is_visible_and_not_google_call(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    db.add(_post(user_id))
    await db.commit()
    _wire(db, monkeypatch)
    fake = FakeMediaClient()
    from app.modules.locations import service as locations_service
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_actions import (
        sayvors_request_google_media_add,
    )

    async def _client(db_, channel_):
        return fake

    monkeypatch.setattr(locations_service, "_google_client", _client)
    monkeypatch.setattr(
        "app.core.pinned_http.fetch_pinned_media",
        lambda url, max_bytes: (_ for _ in ()).throw(RuntimeError("blocked")),
    )
    monkeypatch.setattr(
        executor, "_invalidate_google_media_cache", lambda *a, **k: None
    )
    with _mcp_context(user_id):
        out = await sayvors_request_google_media_add(
            "media-ch", "https://internal.example/photo.jpg"
        )
        assert "Add Google media" in out
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_media_add",
            )
        )
    ).scalar_one()
    row.status = "approved"
    await db.commit()
    failed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert failed.status == "failed"
    assert "Could not fetch source_url" in (failed.error or "")
    assert fake.calls == []


async def test_google_post_update_and_delete_requests_and_executor(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    db.add(_post(user_id))
    db.add(_post(user_id, post_id="post-draft", google_post_id=None))
    await db.commit()
    _wire(db, monkeypatch)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_actions import (
        sayvors_request_google_post_delete,
        sayvors_request_google_post_update,
    )

    with _mcp_context(user_id):
        out = await sayvors_request_google_post_update(
            "post-1",
            description="New body",
            cta_type="learn_more",
            cta_url="https://sayvors.com",
            idempotency_key="post-upd-1",
        )
        assert "Action request — Update Google post" in out
        assert "New body" not in out  # payload stays in encrypted approval payload
        bad_cta = await sayvors_request_google_post_update(
            "post-1", cta_type="bogus"
        )
        assert "cta_type must be one of" in bad_cta
        no_fields = await sayvors_request_google_post_update("post-1")
        assert "Provide at least one field" in no_fields
        missing = await sayvors_request_google_post_update(
            "nope", description="x"
        )
        assert "not found in this workspace" in missing
        draft = await sayvors_request_google_post_update(
            "post-draft", description="x"
        )
        assert "not live on Google yet" in draft
        draft_del = await sayvors_request_google_post_delete("post-draft")
        assert "not live on Google" in draft_del

    update_row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_post_update",
            )
        )
    ).scalar_one()
    assert update_row.status == "pending"
    assert update_row.execution_kind == "google_post_update"
    assert update_row.target == {"channel_id": "media-ch", "post_id": "post-1"}

    captured: dict = {}

    async def _fake_update(db_, tenant_, post_id_, data_):
        captured["update"] = (tenant_, post_id_, data_)
        return {
            "post": {"id": post_id_, "status": "published", "title": "Old title"},
            "google_published": True,
        }

    monkeypatch.setattr(
        "app.modules.posts.service.update_google_post", _fake_update
    )
    update_row.status = "approved"
    await db.commit()
    executed = await executor.execute_approved_request(
        db, request_id=update_row.id, actor_user_id=user_id
    )
    assert executed.status == "executed", executed.error
    assert executed.result_ref["google_published"] is True
    assert captured["update"] == (
        user_id,
        "post-1",
        {
            "description": "New body",
            "cta_type": "learn_more",
            "cta_url": "https://sayvors.com",
        },
    )

    with _mcp_context(user_id):
        out_del = await sayvors_request_google_post_delete(
            "post-1", idempotency_key="post-del-1"
        )
        assert "Action request — Delete Google post" in out_del
        assert "cannot undo it" in out_del
    delete_row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_post_delete",
            )
        )
    ).scalar_one()
    delete_row.status = "approved"
    await db.commit()
    deleted_capture: dict = {}

    async def _fake_delete(db_, tenant_, post_id_):
        deleted_capture["delete"] = (tenant_, post_id_)

    monkeypatch.setattr(
        "app.modules.posts.service.delete_google_post", _fake_delete
    )
    deleted = await executor.execute_approved_request(
        db, request_id=delete_row.id, actor_user_id=user_id
    )
    assert deleted.status == "executed", deleted.error
    assert deleted.result_ref["deleted"] is True
    assert deleted_capture["delete"] == (user_id, "post-1")


async def test_google_post_update_executor_failure_is_recorded(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    db.add(_post(user_id))
    await db.commit()
    _wire(db, monkeypatch)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_actions import (
        sayvors_request_google_post_update,
    )

    with _mcp_context(user_id):
        out = await sayvors_request_google_post_update(
            "post-1", description="Changed"
        )
        assert "Update Google post" in out
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_post_update",
            )
        )
    ).scalar_one()

    async def _boom(*args, **kwargs):
        raise RuntimeError("Google update failed: invalid summary")

    monkeypatch.setattr("app.modules.posts.service.update_google_post", _boom)
    row.status = "approved"
    await db.commit()
    failed = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert failed.status == "failed"
    assert "invalid summary" in (failed.error or "")
