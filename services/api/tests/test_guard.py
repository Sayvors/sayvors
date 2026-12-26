"""Sayvors Guard: snapshots, change history, notifications, approval restore.

Covers the security-sensitive contract end to end:
- 20+ live GBP fields extracted into a canonical comparable snapshot;
- baseline capture is silent, real changes append one row per field + alert;
- transient attributes/services read failures never look like a cleared field;
- failed captures record backoff without losing the last good snapshot;
- restore requests are approval-gated executable rows and the executor only
  marks fields Google actually accepted; local state + scheduler are refreshed;
- worker sweep is bounded and respects paused/future-scheduled channels;
- MCP Guard tools report status/changes and create approval requests only.
"""
from __future__ import annotations

import copy
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from conftest import TEST_SESSION
from sqlalchemy import func, select

from app.modules.channels.google_reviews import GoogleReviewsError
from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token
from app.modules.guard import fields as guard_fields
from app.modules.guard import service as guard_service
from app.modules.guard import worker as guard_worker
from app.modules.guard.models import GuardChange, GuardDailyCount, GuardState
from app.modules.mcp_server.models import McpApprovalRequest
from app.modules.notifications.models import Notification

pytestmark = pytest.mark.asyncio

NOW = datetime.now(timezone.utc)


def _location(**overrides) -> dict:
    loc = {
        "name": "locations/123",
        "title": "Sayvors",
        "storeCode": "BR-1",
        "languageCode": "en",
        "phoneNumbers": {
            "primaryPhone": "+966500000001",
            "additionalPhones": ["+966500000002"],
        },
        "categories": {
            "primaryCategory": {
                "name": "gcid:software_company",
                "displayName": "Software company",
            },
            "additionalCategories": [
                {"name": "gcid:consultant", "displayName": "Consultant"},
            ],
        },
        "storefrontAddress": {
            "addressLines": ["King Fahd Rd"],
            "locality": "Riyadh",
            "administrativeArea": "Riyadh",
            "postalCode": "12345",
            "regionCode": "SA",
        },
        "websiteUri": "https://sayvors.com",
        "regularHours": {
            "periods": [
                {
                    "openDay": "MONDAY",
                    "openTime": {"hours": 9, "minutes": 0},
                    "closeDay": "MONDAY",
                    "closeTime": {"hours": 17, "minutes": 0},
                }
            ]
        },
        "specialHours": {
            "specialHourPeriods": [
                {
                    "startDate": {"year": 2026, "month": 12, "day": 25},
                    "closed": True,
                }
            ]
        },
        "moreHours": [
            {
                "hoursTypeId": "DELIVERY",
                "periods": [
                    {
                        "openDay": "MONDAY",
                        "openTime": {"hours": 10, "minutes": 0},
                        "closeDay": "MONDAY",
                        "closeTime": {"hours": 22, "minutes": 0},
                    }
                ],
            }
        ],
        "serviceArea": {"places": [{"placeName": "Riyadh", "placeId": "place-1"}]},
        "labels": ["label-b", "label-a"],
        "openInfo": {
            "status": "OPEN",
            "canReopen": False,
            "openingDate": {"year": 2020, "month": 1, "day": 15},
        },
        "latlng": {"latitude": 24.7136, "longitude": 46.6753},
        "profile": {"description": "AI agents for local businesses"},
        "serviceItems": [
            {"freeFormServiceItem": {"label": {"displayName": "Agent setup"}}}
        ],
        "metadata": {
            "placeId": "ChIJ-sayvors",
            "mapsUri": "https://maps.google.com/?cid=1",
            "newReviewUrl": "https://g.page/r/sayvors",
        },
    }
    loc.update(overrides)
    return loc


def _extended_attributes(attrs: dict | None = None) -> dict:
    attrs = attrs if attrs is not None else {
        "wi_fi": "free_wi_fi",
        "has_delivery": "yes",
    }
    return {
        "extendedAttributes": [
            {
                "attributeSeenByConsumers": {
                    "name": f"attributes/{key}",
                    "stringValue": value,
                }
            }
            for key, value in attrs.items()
        ]
    }


class _FakeGoogleClient:
    def __init__(self, location=None, attributes=None, series=None):
        self.location = location or _location()
        self.attributes = attributes if attributes is not None else _extended_attributes()
        self.series = series if series is not None else {
            "WEBSITE_CLICKS": [(NOW.date(), 4)],
            "CALL_CLICKS": [(NOW.date(), 2)],
            "BUSINESS_DIRECTION_REQUESTS": [(NOW.date(), 3)],
            "BUSINESS_IMPRESSIONS_DESKTOP_MAPS": [(NOW.date(), 100)],
            "BUSINESS_IMPRESSIONS_MOBILE_MAPS": [(NOW.date(), 50)],
            "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH": [(NOW.date(), 20)],
            "BUSINESS_IMPRESSIONS_MOBILE_SEARCH": [(NOW.date(), 10)],
        }
        self.fail_location: Exception | None = None
        self.fail_attributes = False
        self.fail_performance = False
        self.closed = False
        self.calls: list[tuple] = []

    async def close(self):
        self.closed = True

    async def get_location(self, location_id: str, read_mask: str | None = None):
        self.calls.append(("get_location", location_id, read_mask))
        if self.fail_location is not None:
            raise self.fail_location
        return copy.deepcopy(self.location)

    async def get_extended_attributes(self, location_id: str):
        self.calls.append(("get_extended_attributes", location_id))
        if self.fail_attributes:
            raise GoogleReviewsError("alpha disabled", 404)
        return copy.deepcopy(self.attributes)

    async def get_attributes(self, location_id: str):
        self.calls.append(("get_attributes", location_id))
        if self.fail_attributes:
            raise GoogleReviewsError("attributes unavailable", 404)
        return []

    async def get_service_items(self, location_id: str):
        return copy.deepcopy(self.location.get("serviceItems") or [])

    async def fetch_performance_timeseries(self, location_id, start, end):
        self.calls.append(("fetch_performance", location_id))
        if self.fail_performance:
            raise GoogleReviewsError("performance denied", 403)
        return copy.deepcopy(self.series)


async def _channel(db, user_id: str, *, channel_id: str = "guard-ch", location_id: str = "loc-1") -> Channel:
    channel = Channel(
        id=channel_id,
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="google-account",
        listing_key=location_id,
        display_name="Sayvors Riyadh",
        status="active",
        access_token=encrypt_token("access-token"),
        refresh_token=encrypt_token("refresh-token"),
        metadata_json=json.dumps({"location_id": location_id}),
    )
    db.add(channel)
    await db.commit()
    return channel


# ── pure extraction / diff / restore mapping ──────────────────────────────


async def test_extract_fields_covers_20_plus_fields_and_normalizes_values():
    fields = guard_fields.extract_fields(
        _location(),
        attributes={"wi_fi": "free_wi_fi", "has_delivery": "yes"},
        services=[{"freeFormServiceItem": {"label": {"displayName": "Agent setup"}}}],
    )
    assert len(fields) == 28
    assert fields["title"] == "Sayvors"
    assert fields["phone_primary"] == "+966500000001"
    assert fields["phone_additional"] == ["+966500000002"]
    assert fields["primary_category"] == "Software company"
    assert fields["additional_categories"] == ["Consultant"]
    assert fields["locality"] == "Riyadh"
    assert fields["region_code"] == "SA"
    assert fields["regular_hours"]["Monday"]["open"] == "09:00"
    assert fields["regular_hours"]["Monday"]["close"] == "17:00"
    assert fields["special_hours"][0]["date"] == "2026-12-25"
    assert fields["more_hours"] == [
        {"type": "Delivery", "open": "10:00", "close": "22:00"}
    ]
    assert fields["service_area"] == ["Riyadh"]
    assert fields["attributes"] == {"has_delivery": "yes", "wi_fi": "free_wi_fi"}
    assert fields["services"] == ["Agent setup"]
    assert fields["opening_date"] == "2020-01-15"
    assert fields["open_status"] == "OPEN"
    assert fields["latitude"] == 24.7136
    assert fields["longitude"] == 46.6753
    assert fields["place_id"] == "ChIJ-sayvors"
    assert fields["labels"] == ["label-a", "label-b"]
    # Missing optional sources are omitted, never defaulted to "cleared".
    omitted = guard_fields.extract_fields(
        {"title": "X", "serviceItems": []}, attributes=None, services=None
    )
    assert "attributes" not in omitted
    assert omitted["services"] == []


async def test_diff_fields_detects_only_changed_present_fields():
    old = guard_fields.extract_fields(_location())
    changed_loc = _location(
        title="Sayvors Updated",
        phoneNumbers={"primaryPhone": "+966500000099", "additionalPhones": []},
        regularHours={"periods": []},
    )
    new = guard_fields.extract_fields(changed_loc)
    changes = guard_fields.diff_fields(old, new)
    by_field = {c["field"]: c for c in changes}
    assert set(by_field) == {"title", "phone_primary", "phone_additional", "regular_hours"}
    assert by_field["title"]["old_value"] == "Sayvors"
    assert by_field["title"]["new_value"] == "Sayvors Updated"
    assert by_field["title"]["label"] == "Business name"
    # Backwards/transient missing field is ignored, not treated as empty.
    partial = {k: v for k, v in new.items() if k != "title"}
    assert all(c["field"] != "title" for c in guard_fields.diff_fields(old, partial))


async def test_restore_mapping_is_allowlisted_and_fails_closed():
    old = guard_fields.extract_fields(
        _location(),
        attributes={"wi_fi": "free_wi_fi", "has_delivery": "yes"},
        services=[],
    )
    kwargs = guard_fields.restore_update_kwargs({
        "title": old["title"],
        "phone_primary": old["phone_primary"],
        "website": old["website"],
        "description": old["description"],
        "primary_category": old["primary_category"],
        "additional_categories": old["additional_categories"],
        "regular_hours": old["regular_hours"],
        "special_hours": old["special_hours"],
        "more_hours": old["more_hours"],
        "service_area": old["service_area"],
        "attributes": old["attributes"],
        "opening_date": old["opening_date"],
    })
    assert kwargs["name"] == "Sayvors"
    assert kwargs["phone"] == "+966500000001"
    assert kwargs["website"] == "https://sayvors.com"
    assert kwargs["description"] == "AI agents for local businesses"
    assert kwargs["categories"] == {
        "primary": "Software company",
        "additional": ["Consultant"],
    }
    assert kwargs["hours"]["regular"]["Monday"]["open"] == "09:00"
    assert kwargs["hours"]["special"][0]["date"] == "2026-12-25"
    assert kwargs["hours"]["more"][0]["type"] == "Delivery"
    assert kwargs["service_area"] == ["Riyadh"]
    assert kwargs["attributes"]["wi_fi"] == "free_wi_fi"
    assert kwargs["opening_date"] == "2020-01-15"

    assert not guard_fields.change_restorable("place_id", "ChIJ-sayvors")
    assert not guard_fields.change_restorable("latitude", 24.7)
    assert not guard_fields.change_restorable("title", "")
    with pytest.raises(ValueError):
        guard_fields.restore_update_kwargs({"place_id": "ChIJ-sayvors"})
    with pytest.raises(ValueError):
        guard_fields.restore_update_kwargs({})
    with pytest.raises(ValueError):
        guard_fields.restore_update_kwargs({"title": ""})


async def test_restore_mapping_covers_address_labels_services_and_open_status():
    old = guard_fields.extract_fields(
        _location(),
        attributes={"wi_fi": "free_wi_fi"},
        services=_location()["serviceItems"],
    )
    kwargs = guard_fields.restore_update_kwargs(
        {
            "address_lines": old["address_lines"],
            "locality": old["locality"],
            "administrative_area": old["administrative_area"],
            "postal_code": old["postal_code"],
            "region_code": old["region_code"],
            "labels": old["labels"],
            "services": old["services"],
            "open_status": old["open_status"],
        }
    )
    assert kwargs["address_fields"]["locality"] == "Riyadh"
    assert kwargs["address_fields"]["address_lines"] == ["King Fahd Rd"]
    assert kwargs["labels"] == ["label-a", "label-b"]
    assert kwargs["services"] == ["Agent setup"]
    assert kwargs["open_status"] == "OPEN"
    assert guard_fields.change_restorable("place_id", "ChIJ-sayvors") is False
    assert guard_fields.change_restorable("latitude", 24.7) is False
    assert guard_fields.change_restorable("labels", ["a"]) is True
    assert guard_fields.change_restorable("services", ["A"]) is True
    assert guard_fields.change_restorable("open_status", "CLOSED_TEMPORARILY") is True
    assert guard_fields.change_restorable("open_status", "BOGUS") is False

    address = guard_fields.build_storefront_address(
        {"locality": "Jeddah"},
        {
            "address_lines": ["King Fahd Rd"],
            "locality": "Riyadh",
            "administrative_area": "Riyadh",
            "postal_code": "12345",
            "region_code": "SA",
        },
    )
    assert address == {
        "regionCode": "SA",
        "languageCode": "en",
        "locality": "Jeddah",
        "addressLines": ["King Fahd Rd"],
        "administrativeArea": "Riyadh",
        "postalCode": "12345",
    }
    assert guard_fields.build_storefront_address({"locality": "Jeddah"}, {}) is None


# ── capture / diff / notification / failure behavior ─────────────────────


async def test_capture_baseline_is_silent_then_change_records_and_alerts(db, user_id):
    channel = await _channel(db, user_id)
    fake = _FakeGoogleClient()

    baseline = await guard_service.capture_channel(db, channel, client=fake)
    assert baseline["baseline"] is True
    assert baseline["changed"] == 0
    state = (
        await db.execute(select(GuardState).where(GuardState.channel_id == channel.id))
    ).scalar_one()
    assert state.fields["title"] == "Sayvors"
    assert state.fields["attributes"] == {"has_delivery": "yes", "wi_fi": "free_wi_fi"}
    assert state.performance["available"] is True
    assert state.performance["totals"]["impressions_maps"] == 150
    assert state.performance["totals"]["calls"] == 2
    assert state.next_check_at is not None
    assert state.next_check_at > state.last_checked_at
    assert (
        await db.execute(select(func.count(Notification.id)))
    ).scalar_one() == 0

    fake.location["title"] = "Sayvors Changed"
    fake.location["phoneNumbers"]["primaryPhone"] = "+966500000077"
    fake.attributes = _extended_attributes({"wi_fi": "paid_wi_fi"})
    fake.series["CALL_CLICKS"] = [(NOW.date(), 9)]

    changed = await guard_service.capture_channel(db, channel, client=fake)
    assert changed["changed"] == 3
    assert set(changed["fields"]) == {"title", "phone_primary", "attributes"}
    rows = (
        await db.execute(
            select(GuardChange).where(GuardChange.channel_id == channel.id)
        )
    ).scalars().all()
    assert len(rows) == 3
    by_field = {row.field: row for row in rows}
    assert by_field["title"].old_value == "Sayvors"
    assert by_field["title"].new_value == "Sayvors Changed"
    assert by_field["title"].label == "Business name"
    assert by_field["attributes"].old_value == {
        "has_delivery": "yes", "wi_fi": "free_wi_fi"
    }
    assert by_field["attributes"].new_value == {"wi_fi": "paid_wi_fi"}
    await db.refresh(state)
    assert state.fields["title"] == "Sayvors Changed"
    assert state.last_changed_at is not None
    assert state.performance["totals"]["calls"] == 9
    notes = (
        await db.execute(
            select(Notification).where(Notification.type == "guard_change")
        )
    ).scalars().all()
    assert len(notes) == 1
    assert "3 fields" in notes[0].title
    assert notes[0].data["change_count"] == 3
    assert set(notes[0].data["fields"]) == {"title", "phone_primary", "attributes"}
    assert notes[0].href == f"/dashboard/guard?channel={channel.id}"

    daily = (
        await db.execute(
            select(GuardDailyCount).where(
                GuardDailyCount.tenant_id == user_id,
                GuardDailyCount.day == NOW.date(),
            )
        )
    ).scalars().all()
    assert {(row.scope_channel_id, row.change_count) for row in daily} == {
        ("", 3),
        (channel.id, 3),
    }

    # Identical re-capture is fully idempotent: no new changes or alerts.
    again = await guard_service.capture_channel(db, channel, client=fake)
    assert again["changed"] == 0
    assert (
        await db.execute(
            select(func.count(GuardChange.id)).where(GuardChange.channel_id == channel.id)
        )
    ).scalar_one() == 3
    assert (
        await db.execute(
            select(func.count(Notification.id)).where(Notification.type == "guard_change")
        )
    ).scalar_one() == 1


async def test_transient_attribute_failure_is_not_an_attribute_clear(db, user_id):
    channel = await _channel(db, user_id)
    fake = _FakeGoogleClient()
    await guard_service.capture_channel(db, channel, client=fake)
    fake.fail_attributes = True
    fake.location["title"] = "Only title changed"
    result = await guard_service.capture_channel(db, channel, client=fake)
    assert result["fields"] == ["title"]
    rows = (
        await db.execute(select(GuardChange).where(GuardChange.channel_id == channel.id))
    ).scalars().all()
    assert [row.field for row in rows] == ["title"]


async def test_failed_capture_keeps_snapshot_and_records_backoff(db, user_id):
    channel = await _channel(db, user_id)
    fake = _FakeGoogleClient()
    await guard_service.capture_channel(db, channel, client=fake)
    state = (
        await db.execute(select(GuardState).where(GuardState.channel_id == channel.id))
    ).scalar_one()
    before = copy.deepcopy(state.fields)
    fake.fail_location = GoogleReviewsError("Google unavailable", 503)
    with pytest.raises(GoogleReviewsError):
        await guard_service.capture_channel(db, channel, client=fake)
    await db.refresh(state)
    assert "Google unavailable" in (state.last_error or "")
    assert state.consecutive_failures == 1
    assert state.fields == before
    assert state.next_check_at is not None
    assert guard_service._as_aware(state.next_check_at) > NOW
    # Performance failure degrades gracefully without failing the snapshot.
    fake.fail_location = None
    fake.fail_performance = True
    fake.location["profile"]["description"] = "Changed description"
    result = await guard_service.capture_channel(db, channel, client=fake)
    assert result["fields"] == ["description"]
    assert state.performance["available"] is True  # prior good metrics retained


async def test_concurrent_newer_capture_is_not_overwritten(db, user_id):
    channel = await _channel(db, user_id)
    fake = _FakeGoogleClient()
    await guard_service.capture_channel(db, channel, client=fake)
    state = (
        await db.execute(select(GuardState).where(GuardState.channel_id == channel.id))
    ).scalar_one()
    state.last_checked_at = NOW + timedelta(minutes=5)
    await db.commit()
    fake.location["title"] = "Stale fetch"
    result = await guard_service.capture_channel(db, channel, client=fake)
    assert result["concurrent"] is True
    assert result["changed"] == 0
    assert (
        await db.execute(
            select(func.count(GuardChange.id)).where(GuardChange.channel_id == channel.id)
        )
    ).scalar_one() == 0


async def test_toggle_monitoring_and_acknowledge_changes(db, user_id):
    channel = await _channel(db, user_id)
    fake = _FakeGoogleClient()
    await guard_service.capture_channel(db, channel, client=fake)
    fake.location["title"] = "New title"
    await guard_service.capture_channel(db, channel, client=fake)
    change = (
        await db.execute(select(GuardChange).where(GuardChange.channel_id == channel.id))
    ).scalar_one()
    state = await guard_service.set_monitoring(db, user_id, channel.id, False)
    assert state is not None and state.monitor_enabled is False
    count = await guard_service.acknowledge_changes(
        db, user_id, [change.id], user_id
    )
    assert count == 1
    await db.refresh(change)
    assert change.acknowledged_at is not None
    # Cross-tenant reference does not resolve.
    assert await guard_service.set_monitoring(db, "other-tenant", channel.id, True) is None


# ── restore request + executor ───────────────────────────────────────────


async def _seed_change(db, user_id, *, field="title", old="Old title", new="New title", channel=None):
    channel = channel or await _channel(db, user_id)
    row = GuardChange(
        id=str(uuid.uuid4()),
        tenant_id=user_id,
        channel_id=channel.id,
        location_id="loc-1",
        field=field,
        label=guard_fields.FIELD_LABELS.get(field, field),
        old_value=old,
        new_value=new,
        source="scheduled",
        detected_at=NOW,
    )
    db.add(row)
    await db.commit()
    return channel, row


async def test_restore_request_is_approval_gated_and_allowlisted(db, user_id):
    channel, title_change = await _seed_change(db, user_id)
    _, title_change_2 = await _seed_change(
        db, user_id, field="title", old="Older title", new="Old title", channel=channel
    )
    _, phone_change = await _seed_change(
        db, user_id, field="phone_primary", old="+966500000001", new="+966500000099", channel=channel
    )
    _, place_change = await _seed_change(
        db, user_id, field="place_id", old="ChIJ-old", new="ChIJ-new", channel=channel
    )

    row, created = await guard_service.create_restore_request(
        db,
        tenant_id=user_id,
        change_ids=[title_change.id, phone_change.id],
        actor_kind="user",
        actor_id=user_id,
    )
    assert created is True
    assert row.kind == "guard_restore"
    assert row.execution_kind == "guard_restore"
    assert row.status == "pending"
    from app.modules.mcp_server.approvals import decode_payload

    payload = decode_payload(row.payload_encrypted)
    assert payload["fields"] == {
        "title": "Old title",
        "phone_primary": "+966500000001",
    }
    assert set(row.target["change_ids"]) == {title_change.id, phone_change.id}
    assert row.target["location_id"] == "loc-1"
    assert len(payload["sections"]) == 2

    with pytest.raises(ValueError, match="cannot be restored"):
        await guard_service.create_restore_request(
            db, tenant_id=user_id, change_ids=[place_change.id]
        )
    with pytest.raises(ValueError, match="not found"):
        await guard_service.create_restore_request(
            db, tenant_id="other-tenant", change_ids=[title_change.id]
        )
    with pytest.raises(ValueError, match="one change"):
        await guard_service.create_restore_request(
            db, tenant_id=user_id, change_ids=[title_change.id, title_change_2.id]
        )


async def test_executor_restore_marks_only_google_accepted_fields(
    db, user_id, monkeypatch
):
    channel, title_change = await _seed_change(db, user_id)
    _, phone_change = await _seed_change(
        db, user_id, field="phone_primary", old="+966500000001", new="+966500000099", channel=channel
    )
    row, _ = await guard_service.create_restore_request(
        db, tenant_id=user_id, change_ids=[title_change.id, phone_change.id],
        actor_kind="user", actor_id=user_id,
    )
    row.status = "approved"
    await db.commit()

    from app.modules.locations import service as locations_service

    captured: dict = {}

    async def _fake_push(channel_, **kwargs):
        captured["channel_id"] = channel_.id
        captured["kwargs"] = kwargs
        # Simulate Google accepting title but rejecting phone.
        return ["name"], {"phone": "rejected by google"}

    monkeypatch.setattr(locations_service, "_push_profile_native", _fake_push)

    from app.modules.mcp_server import executor

    # The executor opens its own request row; pass db through the shared session
    # factory by pointing app.database.async_session at the test engine only
    # where the handler needs it (it uses the passed db).
    result = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert result.status == "executed", result.error
    assert result.result_ref["restored_fields"] == ["title"]
    assert result.result_ref["skipped_fields"] == ["phone_primary"]
    assert result.result_ref["partial"] is True
    assert captured["kwargs"]["name"] == "Old title"
    assert captured["kwargs"]["phone"] == "+966500000001"
    await db.refresh(title_change)
    await db.refresh(phone_change)
    assert title_change.restored_at is not None
    assert title_change.restored_by == user_id
    assert title_change.restore_request_id == row.id
    assert phone_change.restored_at is None
    state = (
        await db.execute(select(GuardState).where(GuardState.channel_id == channel.id))
    ).scalar_one_or_none()
    assert state is None or state.next_check_at <= datetime.now(timezone.utc) + timedelta(
        seconds=5
    )


async def test_restore_updates_snapshot_so_own_restore_is_not_a_new_change(
    db, user_id, monkeypatch
):
    channel = await _channel(db, user_id)
    db.add(
        GuardState(
            id="gs-restore-snapshot",
            tenant_id=user_id,
            channel_id=channel.id,
            location_id="loc-1",
            monitor_enabled=True,
            fields={
                "title": "New title",
                "phone_primary": "+966500000001",
                "place_id": "ChIJ-old",
            },
            last_checked_at=NOW,
            next_check_at=NOW + timedelta(hours=12),
        )
    )
    await db.commit()
    _, change = await _seed_change(db, user_id, channel=channel)
    from app.modules.locations import service as locations_service

    async def _fake_push(channel_, **kwargs):
        return ["name"], {}

    monkeypatch.setattr(locations_service, "_push_profile_native", _fake_push)
    result = await guard_service.restore_changes(
        db,
        tenant_id=user_id,
        channel=channel,
        fields={"title": "Old title"},
        change_ids=[change.id],
        actor_user_id=user_id,
        request_id="req-snapshot",
    )
    assert result["restored_fields"] == ["title"]
    state = (
        await db.execute(
            select(GuardState).where(GuardState.channel_id == channel.id)
        )
    ).scalar_one()
    assert state.fields["title"] == "Old title"
    # Untouched fields stay as they were; the next live read matching the
    # restored profile produces no Guard change rows or alerts at all.
    assert state.fields["place_id"] == "ChIJ-old"
    live = {
        "title": "Old title",
        "phone_primary": "+966500000001",
        "place_id": "ChIJ-old",
    }
    assert guard_fields.diff_fields(state.fields, live) == []


async def test_restore_force_pushes_even_when_local_profile_matches(
    db, user_id, monkeypatch
):
    """Unauthorized edits live on Google while local still holds the old value.

    A normal update_profile would diff locally, see no change and never push;
    Guard must force the selected section to Google and keep local in sync.
    """
    from app.modules.locations import service as locations_service
    from app.modules.locations.models import LocationProfile

    channel = await _channel(db, user_id)
    channel.display_name = "Old title"
    db.add(
        LocationProfile(
            user_id=user_id,
            listing_id="loc-1",
            description="Old description",
        )
    )
    row = GuardChange(
        id=str(uuid.uuid4()),
        tenant_id=user_id,
        channel_id=channel.id,
        location_id="loc-1",
        field="description",
        label="Description",
        old_value="Old description",
        new_value="Unauthorized new description",
        source="scheduled",
        detected_at=NOW,
    )
    db.add(row)
    await db.commit()
    captured: dict = {}

    async def _fake_push(channel_, **kwargs):
        captured["kwargs"] = kwargs
        return ["description"], {}

    monkeypatch.setattr(locations_service, "_push_profile_native", _fake_push)
    result = await guard_service.restore_changes(
        db,
        tenant_id=user_id,
        channel=channel,
        fields={"description": "Old description"},
        change_ids=[row.id],
        actor_user_id=user_id,
        request_id="req-force",
    )
    assert result["restored_fields"] == ["description"]
    assert captured["kwargs"]["description"] == "Old description"
    await db.refresh(row)
    assert row.restored_at is not None
    profile = await locations_service.get_profile(db, user_id, "loc-1")
    assert profile["description"] == "Old description"


async def test_restore_attributes_passes_live_value_as_previous(db, user_id, monkeypatch):
    channel, change = await _seed_change(
        db, user_id, field="attributes", old={"wi_fi": "free_wi_fi"},
        new={"wi_fi": "paid_wi_fi", "has_delivery": "yes"},
    )
    from app.modules.locations import service as locations_service

    captured: dict = {}

    async def _fake_push(channel_, **kwargs):
        captured["kwargs"] = kwargs
        return ["attributes"], {}

    monkeypatch.setattr(locations_service, "_push_profile_native", _fake_push)
    result = await guard_service.restore_changes(
        db,
        tenant_id=user_id,
        channel=channel,
        fields={"attributes": {"wi_fi": "free_wi_fi"}},
        change_ids=[change.id],
        actor_user_id=user_id,
        request_id="req-1",
    )
    assert result["restored_fields"] == ["attributes"]
    assert captured["kwargs"]["attributes_previous"] == {
        "wi_fi": "paid_wi_fi", "has_delivery": "yes"
    }


async def test_restore_marks_all_selected_when_google_accepts(db, user_id, monkeypatch):
    channel, title_change = await _seed_change(db, user_id)
    _, phone_change = await _seed_change(
        db, user_id, field="phone_primary", old="+966500000001", new="+966500000099", channel=channel
    )
    row, _ = await guard_service.create_restore_request(
        db, tenant_id=user_id, change_ids=[title_change.id, phone_change.id],
        actor_kind="user", actor_id=user_id,
    )
    row.status = "approved"
    await db.commit()
    from app.modules.locations import service as locations_service

    async def _fake_push(channel_, **kwargs):
        return ["name", "phone"], {}

    monkeypatch.setattr(locations_service, "_push_profile_native", _fake_push)
    from app.modules.mcp_server import executor

    result = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert result.status == "executed", result.error
    assert set(result.result_ref["restored_fields"]) == {"title", "phone_primary"}
    assert result.result_ref["partial"] is False


async def test_restore_rejected_by_google_fails_execution_visibly(db, user_id, monkeypatch):
    _, change = await _seed_change(db, user_id)
    row, _ = await guard_service.create_restore_request(
        db, tenant_id=user_id, change_ids=[change.id], actor_kind="user", actor_id=user_id
    )
    row.status = "approved"
    await db.commit()
    from app.modules.locations import service as locations_service

    async def _fake_push(channel_, **kwargs):
        return [], {"name": "reserved name"}

    monkeypatch.setattr(locations_service, "_push_profile_native", _fake_push)
    from app.modules.mcp_server import executor

    result = await executor.execute_approved_request(
        db, request_id=row.id, actor_user_id=user_id
    )
    assert result.status == "failed"
    assert "reserved name" in (result.error or "")
    await db.refresh(change)
    assert change.restored_at is None


# ── worker sweep ──────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def worker_sessions(monkeypatch):
    # Conftest's TEST_SESSION is bound to the shared in-memory engine.
    monkeypatch.setattr(guard_worker, "async_session", TEST_SESSION)
    return TEST_SESSION


async def test_worker_sweep_processes_due_monitored_channels_only(
    db, user_id, monkeypatch, worker_sessions
):
    due_ch = await _channel(db, user_id, channel_id="guard-due", location_id="loc-due")
    paused_ch = await _channel(db, user_id, channel_id="guard-paused", location_id="loc-paused")
    future_ch = await _channel(db, user_id, channel_id="guard-future", location_id="loc-future")
    now = datetime.now(timezone.utc)
    db.add_all([
        GuardState(
            id="gs-due", tenant_id=user_id, channel_id=due_ch.id,
            location_id="loc-due", monitor_enabled=True, fields={},
            next_check_at=now - timedelta(minutes=1),
        ),
        GuardState(
            id="gs-paused", tenant_id=user_id, channel_id=paused_ch.id,
            location_id="loc-paused", monitor_enabled=False, fields={},
            next_check_at=now - timedelta(minutes=1),
        ),
        GuardState(
            id="gs-future", tenant_id=user_id, channel_id=future_ch.id,
            location_id="loc-future", monitor_enabled=True, fields={},
            next_check_at=now + timedelta(hours=4),
        ),
    ])
    await db.commit()
    seen: list[str] = []

    async def _fake_capture(channel_id):
        seen.append(channel_id)
        return {"channel_id": channel_id, "changed": 1}

    monkeypatch.setattr(guard_worker, "_capture_channel", _fake_capture)
    result = await guard_worker.run_guard_sweep(now=now)
    assert seen == [due_ch.id]
    assert result["due"] == 1
    assert result["changed"] == 1


# ── API + MCP ────────────────────────────────────────────────────────────


async def test_guard_api_lists_changes_and_creates_restore_request(client, db, user_id, monkeypatch):
    channel, change = await _seed_change(db, user_id)
    listed = client.get("/api/v1/guard/locations")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["channel_id"] == channel.id
    detail = client.get(f"/api/v1/guard/locations/{channel.id}")
    assert detail.status_code == 200, detail.text
    assert "fields" in detail.json()

    changes = client.get(
        "/api/v1/guard/changes", params={"channel_id": channel.id, "days": 30}
    )
    assert changes.status_code == 200, changes.text
    body = changes.json()
    assert body["total"] == 1
    assert body["items"][0]["field"] == "title"
    assert body["items"][0]["restorable"] is True

    toggled = client.patch(
        f"/api/v1/guard/locations/{channel.id}", json={"monitor_enabled": False}
    )
    assert toggled.status_code == 200, toggled.text
    assert toggled.json()["monitor_enabled"] is False

    restore = client.post(
        "/api/v1/guard/restore", json={"change_ids": [change.id]}
    )
    assert restore.status_code == 200, restore.text
    data = restore.json()
    assert data["kind"] == "guard_restore"
    assert data["status"] == "pending"
    assert data["approvals_url"] == f"/dashboard/approvals/{data['request_id']}"

    acked = client.post(
        "/api/v1/guard/changes/acknowledge", json={"change_ids": [change.id]}
    )
    assert acked.status_code == 200
    assert acked.json()["acknowledged"] == 1

    foreign = client.get(
        "/api/v1/guard/locations", params={"channel_id": "other"}
    )
    assert foreign.status_code == 200  # ignored filter? list endpoint has no channel_id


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


async def test_mcp_guard_tools_status_changes_monitor_and_restore(
    db, user_id, monkeypatch
):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)
    channel, change = await _seed_change(db, user_id)
    # Mark the change restorable via a full snapshot seed so title old is real.
    from app.modules.analytics.models import LocationDailyMetric
    from app.modules.mcp_server.tools.guard import (
        sayvors_guard_performance_history,
        sayvors_guard_status,
        sayvors_list_guard_changes,
        sayvors_monitor_location,
        sayvors_request_guard_restore,
    )

    today = datetime.now(timezone.utc).date()
    db.add(
        LocationDailyMetric(
            id="gdm-mcp-1",
            user_id=user_id,
            channel_id=channel.id,
            date=today - timedelta(days=1),
            impressions_maps_desktop=20,
            impressions_maps_mobile=5,
            call_clicks=2,
            website_clicks=3,
            direction_requests=4,
            extra={"impressions_search": 7},
        )
    )
    await db.commit()

    with _mcp_context(user_id):
        status = await sayvors_guard_status()
        assert "Sayvors Guard status" in status
        assert channel.id in status
        perf = await sayvors_guard_performance_history(channel.id, days=7)
        assert "Guard performance history" in perf
        assert "25 map views" in perf
        assert "7 search views" in perf
        changes = await sayvors_list_guard_changes(location_id=channel.id)
        assert "Guard changes" in changes
        assert change.id in changes
        assert "detected by" in changes
        assert "| scheduled |" in changes
        assert "Old title" in changes and "New title" in changes
        monitor = await sayvors_monitor_location(channel.id, False)
        assert "PAUSED" in monitor
        restore = await sayvors_request_guard_restore(
            [change.id], idempotency_key="mcp-restore-1"
        )
        assert "Guard restore request" in restore
        assert "Nothing has been changed on Google yet" in restore
    req = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "guard_restore",
            )
        )
    ).scalars().all()
    assert len(req) == 1


async def test_mcp_guard_check_and_acknowledge_tools(db, user_id, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)
    allow_guard_check = [True]
    rate_calls: list[tuple] = []

    async def _guard_rate_limit(key, limit, window, **kwargs):
        rate_calls.append((key, limit, window, kwargs))
        return allow_guard_check[0]

    monkeypatch.setattr(
        "app.modules.auth.rate_limit.rate_limit", _guard_rate_limit
    )
    channel, change = await _seed_change(db, user_id)
    from app.modules.guard import service as guard_service

    captured: list[tuple[str, str]] = []

    async def _fake_capture(db_, channel_, *, source="scheduled", client=None):
        captured.append((channel_.id, source))
        return {
            "channel_id": channel_.id,
            "location_id": "loc-1",
            "changed": 1,
            "fields": ["title"],
            "labels": ["Business name"],
            "baseline": False,
            "concurrent": False,
            "last_checked_at": NOW,
            "performance": {
                "available": True,
                "totals": {
                    "impressions_maps": 30,
                    "calls": 2,
                    "website_clicks": 3,
                    "directions": 10,
                },
            },
        }

    monkeypatch.setattr(guard_service, "capture_channel", _fake_capture)
    from app.modules.mcp_server.tools.guard import (
        sayvors_acknowledge_guard_changes,
        sayvors_check_guard_now,
    )

    with _mcp_context(user_id):
        out = await sayvors_check_guard_now(channel.id)
        assert "Sayvors Guard check" in out
        assert "Changed fields: 1" in out
        assert "Business name" in out
        assert "30 map views" in out
        assert captured == [(channel.id, "mcp")]
        assert rate_calls[-1] == (
            f"guard:check:{user_id}",
            30,
            3600,
            {"fail_closed": True},
        )

        missing = await sayvors_check_guard_now("loc-missing")
        assert "No location 'loc-missing' in this workspace" in missing

        allow_guard_check[0] = False
        denied = await sayvors_check_guard_now(channel.id)
        assert "limit reached" in denied
        assert captured == [(channel.id, "mcp")]

        acked = await sayvors_acknowledge_guard_changes(
            [change.id, change.id]
        )
        assert "Acknowledged 1 Guard change" in acked
        again = await sayvors_acknowledge_guard_changes([change.id])
        assert "No unacknowledged Guard changes" in again
        empty = await sayvors_acknowledge_guard_changes([])
        assert "Provide at least one Guard change id" in empty

    await db.refresh(change)
    assert change.acknowledged_at is not None


async def test_guard_performance_history_endpoint_zero_fills_and_scopes(
    client, db, user_id
):
    from app.modules.analytics.models import LocationDailyMetric

    channel = await _channel(db, user_id)
    other = await _channel(
        db, user_id, channel_id="guard-perf-other", location_id="loc-perf-other"
    )
    today = datetime.now(timezone.utc).date()
    db.add(
        LocationDailyMetric(
            id="gdm-api-1",
            user_id=user_id,
            channel_id=channel.id,
            date=today - timedelta(days=1),
            impressions_maps_desktop=10,
            impressions_maps_mobile=5,
            call_clicks=2,
            website_clicks=3,
            direction_requests=4,
            extra={"impressions_search": 7},
        )
    )
    await db.commit()

    resp = client.get(
        "/api/v1/guard/performance",
        params={"channel_id": channel.id, "days": 7},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["days"] == 7
    assert len(body["items"]) == 7
    assert body["has_data"] is True
    assert body["totals"] == {
        "impressions_maps": 15,
        "impressions_search": 7,
        "calls": 2,
        "website_clicks": 3,
        "directions": 4,
    }
    yesterday = next(
        item
        for item in body["items"]
        if item["date"] == (today - timedelta(days=1)).isoformat()
    )
    assert yesterday["impressions_maps"] == 15
    assert yesterday["impressions_search"] == 7
    empty = client.get(
        "/api/v1/guard/performance",
        params={"channel_id": other.id, "days": 7},
    )
    assert empty.status_code == 200
    assert empty.json()["has_data"] is False
    assert empty.json()["totals"]["impressions_maps"] == 0


async def test_guard_mode_toggle_pauses_and_resumes_all_locations(db, user_id, client):
    channel = await _channel(db, user_id)
    other = await _channel(
        db, user_id, channel_id="guard-mode-other", location_id="loc-mode-other"
    )
    channel_id = channel.id
    other_id = other.id

    listed = client.get("/api/v1/guard/locations")
    assert listed.status_code == 200, listed.text
    assert listed.json()["mode"] == {
        "enabled": True,
        "monitored_locations": 2,
        "total_locations": 2,
        "all_locations_enabled": True,
    }

    off = client.patch("/api/v1/guard/mode", json={"enabled": False})
    assert off.status_code == 200, off.text
    assert off.json() == {
        "enabled": False,
        "monitored_locations": 0,
        "total_locations": 2,
        "all_locations_enabled": False,
    }
    states = (
        await db.execute(select(GuardState))
    ).scalars().all()
    assert len(states) == 2
    assert all(state.monitor_enabled is False for state in states)
    mode = client.get("/api/v1/guard/mode")
    assert mode.status_code == 200
    assert mode.json()["enabled"] is False

    on = client.patch("/api/v1/guard/mode", json={"enabled": True})
    assert on.status_code == 200, on.text
    assert on.json()["enabled"] is True
    assert on.json()["monitored_locations"] == 2
    db.expire_all()
    states = (await db.execute(select(GuardState))).scalars().all()
    assert all(state.monitor_enabled is True for state in states)
    assert all(state.next_check_at is not None for state in states)

    # Pausing one location leaves overall mode ON (partial), showing counts.
    single = client.patch(
        f"/api/v1/guard/locations/{channel_id}",
        json={"monitor_enabled": False},
    )
    assert single.status_code == 200, single.text
    partial = client.get("/api/v1/guard/locations").json()["mode"]
    assert partial == {
        "enabled": True,
        "monitored_locations": 1,
        "total_locations": 2,
        "all_locations_enabled": False,
    }
    assert other_id


async def test_guard_daily_change_counts_zero_filled_and_channel_scoped(
    db, user_id, client
):
    from datetime import timedelta

    channel = await _channel(db, user_id)
    other = await _channel(
        db, user_id, channel_id="guard-daily-other", location_id="loc-other"
    )
    now = datetime.now(timezone.utc)
    today = now.date()
    yesterday = today - timedelta(days=1)
    db.add_all(
        [
            GuardDailyCount(
                id="gdc-ch-today",
                tenant_id=user_id,
                scope_channel_id=channel.id,
                day=today,
                change_count=1,
            ),
            GuardDailyCount(
                id="gdc-ch-yday",
                tenant_id=user_id,
                scope_channel_id=channel.id,
                day=yesterday,
                change_count=1,
            ),
            GuardDailyCount(
                id="gdc-other-today",
                tenant_id=user_id,
                scope_channel_id=other.id,
                day=today,
                change_count=1,
            ),
            GuardDailyCount(
                id="gdc-all-today",
                tenant_id=user_id,
                scope_channel_id="",
                day=today,
                change_count=2,
            ),
            GuardDailyCount(
                id="gdc-all-yday",
                tenant_id=user_id,
                scope_channel_id="",
                day=yesterday,
                change_count=1,
            ),
        ]
    )
    await db.commit()

    res = client.get(
        f"/api/v1/guard/changes/daily?days=7&channel_id={channel.id}"
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["days"] == 7
    assert body["total"] == 2
    assert len(body["items"]) == 7
    assert body["items"][-1]["date"] == now.date().isoformat()
    assert body["items"][-1]["count"] == 1
    assert body["items"][-2]["count"] == 1
    assert sum(item["count"] for item in body["items"]) == 2
    assert all(item["count"] >= 0 for item in body["items"])

    all_channels = client.get("/api/v1/guard/changes/daily?days=7")
    assert all_channels.status_code == 200
    assert all_channels.json()["total"] == 3


async def test_guard_change_retention_prunes_only_old_history(
    db, user_id, monkeypatch
):
    from app.modules import retention

    monkeypatch.setattr(retention, "async_session", TEST_SESSION)
    channel = await _channel(db, user_id)
    now = datetime.now(timezone.utc)
    db.add(
        GuardState(
            id="gs-retention",
            tenant_id=user_id,
            channel_id=channel.id,
            location_id="loc-1",
            monitor_enabled=True,
            fields={"title": "Kept snapshot"},
        )
    )
    db.add_all(
        [
            GuardChange(
                id="change-old",
                tenant_id=user_id,
                channel_id=channel.id,
                location_id="loc-1",
                field="title",
                label="Business name",
                old_value="Old",
                new_value="Ancient",
                source="scheduled",
                detected_at=now - timedelta(days=400),
            ),
            GuardChange(
                id="change-recent",
                tenant_id=user_id,
                channel_id=channel.id,
                location_id="loc-1",
                field="description",
                label="Description",
                old_value="Before",
                new_value="After",
                source="scheduled",
                detected_at=now - timedelta(days=5),
            ),
        ]
    )
    await db.commit()

    deleted = await retention.cleanup_guard_changes()
    assert deleted == 1
    db.expire_all()
    remaining = (await db.execute(select(GuardChange.id))).scalars().all()
    assert remaining == ["change-recent"]
    state = await db.get(GuardState, "gs-retention")
    assert state is not None
    assert state.fields == {"title": "Kept snapshot"}
