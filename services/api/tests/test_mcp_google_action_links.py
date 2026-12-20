"""Live Google action links and open/closed override MCP tools (P2)."""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from app.modules.channels.google_reviews import GoogleReviewsError
from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token
from app.modules.guard.models import GuardState
from app.modules.mcp_server.models import McpApprovalRequest

pytestmark = pytest.mark.asyncio

LINK = {
    "name": "locations/loc-1/placeActionLinks/link-1",
    "placeActionType": "APPOINTMENT",
    "uri": "https://book.example.com",
    "isPreferred": True,
    "isDisabled": False,
    "isEditable": True,
    "providerType": "MERCHANT",
    "updateTime": "2026-12-20T08:00:00Z",
}


def _channel(user_id: str) -> Channel:
    return Channel(
        id="action-ch",
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="account-1",
        listing_key="loc-1",
        display_name="Sayvors Riyadh",
        status="active",
        access_token=encrypt_token("access-token"),
        refresh_token=encrypt_token("refresh-token"),
        metadata_json=json.dumps({"location_id": "loc-1", "country": "SA"}),
    )


class FakePlaceClient:
    def __init__(self):
        self.calls: list[tuple] = []
        self.closed = 0
        self.delete_error: Exception | None = None

    async def close(self):
        self.closed += 1

    async def list_place_action_links(
        self, location_id, *, place_action_type=None, page_size=100
    ):
        self.calls.append(
            ("list_links", location_id, {"place_action_type": place_action_type})
        )
        return [dict(LINK)]

    async def list_place_action_types(
        self,
        *,
        location_id=None,
        region_code=None,
        language_code="en",
        page_size=100,
    ):
        self.calls.append(
            (
                "list_types",
                {
                    "location_id": location_id,
                    "region_code": region_code,
                    "language_code": language_code,
                },
            )
        )
        return [
            {"placeActionType": "APPOINTMENT", "displayName": "Book appointment"}
        ]

    async def create_place_action_link(
        self, location_id, *, uri, place_action_type, is_preferred=None
    ):
        self.calls.append(
            (
                "create",
                location_id,
                uri,
                place_action_type,
                is_preferred,
            )
        )
        return {
            **LINK,
            "name": "locations/loc-1/placeActionLinks/new-1",
            "uri": uri,
            "placeActionType": place_action_type,
            "isPreferred": bool(is_preferred),
        }

    async def update_place_action_link(self, name, **kwargs):
        self.calls.append(("update", name, kwargs))
        return {**LINK, "name": name, "uri": kwargs.get("uri") or LINK["uri"]}

    async def delete_place_action_link(self, name):
        self.calls.append(("delete", name))
        if self.delete_error is not None:
            raise self.delete_error


class FakeBusinessClient:
    def __init__(self):
        self.calls: list[tuple] = []
        self.closed = 0

    async def patch_location(self, location_id, body, update_mask):
        self.calls.append((location_id, body, update_mask))
        return {"name": f"locations/{location_id}", **body}

    async def close(self):
        self.closed += 1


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


def _wire(db, monkeypatch, place: FakePlaceClient):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)

    from app.modules.channels import google_place_actions

    async def _open(db_, channel_):
        return place

    monkeypatch.setattr(google_place_actions, "open_client", _open)


async def test_action_link_read_tools(db, user_id, monkeypatch):
    db.add(_channel(user_id))
    await db.commit()
    place = FakePlaceClient()
    _wire(db, monkeypatch, place)
    from app.modules.mcp_server.tools.google_place_actions import (
        sayvors_list_google_action_links,
        sayvors_list_google_action_types,
    )

    with _mcp_context(user_id):
        links = await sayvors_list_google_action_links(
            "action-ch", place_action_type="appointment"
        )
        assert "Live Google action links" in links
        assert "locations/loc-1/placeActionLinks/link-1" in links
        assert "APPOINTMENT" in links
        assert "https://book.example.com" in links
        assert "2026-12-20 08:00" in links
        assert place.calls[-1] == (
            "list_links",
            "loc-1",
            {"place_action_type": "APPOINTMENT"},
        )
        invalid = await sayvors_list_google_action_links(
            "action-ch", place_action_type="nope"
        )
        assert "Invalid place_action_type" in invalid

        types = await sayvors_list_google_action_types("action-ch")
        assert "Google place-action types" in types
        assert "Book appointment" in types
        assert "Scope: location loc-1" in types
        assert place.calls[-1][0] == "list_types"
        assert place.calls[-1][1]["location_id"] == "loc-1"

        region_types = await sayvors_list_google_action_types(
            region_code="sa", language_code="ar"
        )
        assert "Book appointment" in region_types
        assert place.calls[-1][1] == {
            "location_id": None,
            "region_code": "SA",
            "language_code": "ar",
        }
    assert place.closed >= 3


async def test_action_link_create_update_delete_requests_and_executor(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    await db.commit()
    place = FakePlaceClient()
    _wire(db, monkeypatch, place)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_place_actions import (
        sayvors_request_google_action_link_create,
        sayvors_request_google_action_link_delete,
        sayvors_request_google_action_link_update,
    )

    with _mcp_context(user_id):
        bad_uri = await sayvors_request_google_action_link_create(
            "action-ch", "ftp://example.com", "APPOINTMENT"
        )
        assert "http(s) URL" in bad_uri
        bad_type = await sayvors_request_google_action_link_create(
            "action-ch", "https://book.example.com", "BOGUS"
        )
        assert "Invalid place_action_type" in bad_type
        created = await sayvors_request_google_action_link_create(
            "action-ch",
            "https://book.example.com/reserve",
            "APPOINTMENT",
            is_preferred=True,
            idempotency_key="link-create-1",
        )
        assert "Action request — Add Google action link" in created
        assert "Nothing has run yet" in created
        replay = await sayvors_request_google_action_link_create(
            "action-ch",
            "https://book.example.com/reserve",
            "APPOINTMENT",
            is_preferred=True,
            idempotency_key="link-create-1",
        )
        assert "Existing request returned" in replay

        no_fields = await sayvors_request_google_action_link_update(
            "action-ch", "locations/loc-1/placeActionLinks/link-1"
        )
        assert "Provide at least one field" in no_fields
        wrong_name = await sayvors_request_google_action_link_update(
            "action-ch",
            "locations/other/placeActionLinks/link-1",
            uri="https://example.com",
        )
        assert "does not belong to this Google location" in wrong_name
        updated = await sayvors_request_google_action_link_update(
            "action-ch",
            "locations/loc-1/placeActionLinks/link-1",
            uri="https://book.example.com/new",
            is_disabled=True,
            idempotency_key="link-update-1",
        )
        assert "Action request — Update Google action link" in updated

        deleted_bad = await sayvors_request_google_action_link_delete(
            "action-ch", "locations/other/placeActionLinks/link-1"
        )
        assert "does not belong to this Google location" in deleted_bad
        deleted = await sayvors_request_google_action_link_delete(
            "action-ch",
            "locations/loc-1/placeActionLinks/link-1",
            idempotency_key="link-delete-1",
        )
        assert "Action request — Delete Google action link" in deleted
        assert "Deletion is permanent" in deleted

    rows = {
        row.kind: row
        for row in (
            await db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.tenant_id == user_id
                )
            )
        ).scalars().all()
    }
    assert rows["google_action_link_create"].status == "pending"
    assert rows["google_action_link_update"].target == {"channel_id": "action-ch"}

    for kind in ("google_action_link_create", "google_action_link_update", "google_action_link_delete"):
        rows[kind].status = "approved"
    await db.commit()

    ran = []
    for kind in ("google_action_link_create", "google_action_link_update", "google_action_link_delete"):
        result = await executor.execute_approved_request(
            db, request_id=rows[kind].id, actor_user_id=user_id
        )
        assert result.status == "executed", (kind, result.error)
        ran.append(result.result_ref)

    assert ran[0]["created"] is True
    assert ("create", "loc-1", "https://book.example.com/reserve", "APPOINTMENT", True) in place.calls
    assert ran[1]["updated"] is True
    update_call = next(c for c in place.calls if c[0] == "update")
    assert update_call[1] == "locations/loc-1/placeActionLinks/link-1"
    assert update_call[2]["uri"] == "https://book.example.com/new"
    assert update_call[2]["is_disabled"] is True
    assert ran[2]["deleted"] is True
    assert ran[2]["already_gone"] is False


async def test_action_link_delete_treats_google_404_as_already_gone(
    db, user_id, monkeypatch
):
    db.add(_channel(user_id))
    await db.commit()
    place = FakePlaceClient()
    place.delete_error = GoogleReviewsError("delete placeActionLink failed: 404", 404)
    _wire(db, monkeypatch, place)
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_place_actions import (
        sayvors_request_google_action_link_delete,
    )

    with _mcp_context(user_id):
        out = await sayvors_request_google_action_link_delete(
            "action-ch", "locations/loc-1/placeActionLinks/link-1"
        )
        assert "Delete Google action link" in out
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_action_link_delete",
            )
        )
    ).scalar_one()
    row.status = "approved"
    await db.commit()
    result = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert result.status == "executed", result.error
    assert result.result_ref["already_gone"] is True


async def test_open_override_confirmation_and_executor(db, user_id, monkeypatch):
    db.add(_channel(user_id))
    db.add(
        GuardState(
            id="gs-open",
            tenant_id=user_id,
            channel_id="action-ch",
            location_id="loc-1",
            monitor_enabled=True,
            fields={"open_status": "OPEN", "title": "Sayvors Riyadh"},
        )
    )
    await db.commit()
    place = FakePlaceClient()
    _wire(db, monkeypatch, place)
    business = FakeBusinessClient()
    from app.modules.locations import google_status
    from app.modules.locations import service as locations_service
    from app.modules.mcp_server import executor
    from app.modules.mcp_server.tools.google_place_actions import (
        sayvors_request_google_open_override,
    )

    async def _client(db_, channel_):
        return business

    monkeypatch.setattr(locations_service, "_google_client", _client)
    invalidated: list[tuple] = []

    async def _invalidate(channel_, listing_id):
        invalidated.append((channel_, listing_id))

    monkeypatch.setattr(google_status, "invalidate", _invalidate)

    with _mcp_context(user_id):
        bad_status = await sayvors_request_google_open_override(
            "action-ch", "VACATION"
        )
        assert "status must be" in bad_status
        no_confirm = await sayvors_request_google_open_override(
            "action-ch", "CLOSED_PERMANENTLY"
        )
        assert "confirm_permanent=true" in no_confirm
        closed = await sayvors_request_google_open_override(
            "action-ch",
            "CLOSED_TEMPORARILY",
            reason="Ramadan renovation",
            idempotency_key="open-1",
        )
        assert "Action request — Change Google open/closed status" in closed
        assert "Nothing has run yet" in closed

    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "google_open_override",
            )
        )
    ).scalar_one()
    assert row.status == "pending"
    row.status = "approved"
    await db.commit()
    result = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert result.status == "executed", result.error
    assert result.result_ref["open_status"] == "CLOSED_TEMPORARILY"
    assert business.calls == [
        ("loc-1", {"openInfo": {"status": "CLOSED_TEMPORARILY"}}, "openInfo.status")
    ]
    state = (
        await db.execute(
            select(GuardState)
            .where(GuardState.channel_id == "action-ch")
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert state.fields["open_status"] == "CLOSED_TEMPORARILY"
    assert len(invalidated) == 1
