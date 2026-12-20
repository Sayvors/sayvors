"""Live Google Business Profile MCP read tools (P2 parity).

Covers the new read tools end to end with a fake Google client:
- live profile field extraction and read mask
- live attributes + available metadata
- verification state/requests/options
- pending edits via the budgeted status snapshot
- category search with location-country derivation
- live media list and category validation
- live service items
- tenant isolation, inactive-connection handling and visible Google errors
"""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from app.modules.channels.google_reviews import GoogleReviewsError
from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token

pytestmark = pytest.mark.asyncio

LOCATION = {
    "name": "locations/loc-live",
    "title": "Sayvors Riyadh",
    "storeCode": "RYD-1",
    "phoneNumbers": {"primaryPhone": "+966500000001"},
    "categories": {
        "primaryCategory": {"displayName": "Software company"},
        "additionalCategories": [{"displayName": "Consultant"}],
    },
    "websiteUri": "https://sayvors.com",
    "profile": {"description": "Local business platform"},
    "storefrontAddress": {
        "addressLines": ["King Fahd Rd"],
        "locality": "Riyadh",
        "administrativeArea": "Riyadh",
        "postalCode": "12345",
        "regionCode": "SA",
    },
    "regularHours": {
        "periods": [
            {
                "openDay": "MONDAY",
                "closeDay": "MONDAY",
                "openTime": {"hours": 9, "minutes": 0},
                "closeTime": {"hours": 17, "minutes": 0},
            }
        ]
    },
    "openInfo": {
        "status": "OPEN",
        "openingDate": {"year": 2020, "month": 1, "day": 15},
    },
    "latlng": {"latitude": 24.7, "longitude": 46.7},
    "metadata": {
        "placeId": "ChIJ-live",
        "mapsUri": "https://maps.google.com/?cid=1",
    },
    "serviceItems": [
        {"freeFormServiceItem": {"label": {"displayName": "Agent setup"}}}
    ],
}


class FakeGoogleClient:
    def __init__(self):
        self.calls: list[tuple[str, tuple, dict]] = []
        self.closed = 0
        self.voice_state = {
            "hasVoiceOfMerchant": True,
            "hasBusinessAuthority": True,
        }
        self.fail_profile: Exception | None = None

    async def close(self):
        self.closed += 1

    async def get_location(self, location_id, read_mask=None):
        self.calls.append(("get_location", (location_id,), {"read_mask": read_mask}))
        if self.fail_profile is not None:
            raise self.fail_profile
        return dict(LOCATION)

    async def get_extended_attributes(self, location_id):
        self.calls.append(("get_extended_attributes", (location_id,), {}))
        return {
            "extendedAttributes": [
                {
                    "attributeProvidedByMerchant": {"name": "attributes/wi_fi"},
                    "attributeSeenByConsumers": {
                        "name": "attributes/wi_fi",
                        "enumValue": "free_wi_fi",
                    },
                    "extendedFieldData": {
                        "lastEditLifecycleStage": "EDIT_LIFECYCLE_STAGE_ACCEPTED"
                    },
                }
            ]
        }

    async def get_attributes(self, location_id):
        self.calls.append(("get_attributes", (location_id,), {}))
        return []

    async def get_attribute_metadata(self, location_id):
        self.calls.append(("get_attribute_metadata", (location_id,), {}))
        return [
            {
                "parent": "attributes/wi_fi",
                "valueType": "ENUM",
                "displayName": "Wi-Fi",
                "groupDisplayName": "Amenities",
                "valueMetadata": [
                    {"value": "free_wi_fi", "displayName": "Free"},
                    {"value": "paid_wi_fi", "displayName": "Paid"},
                ],
            }
        ]

    async def get_voice_of_merchant_state(self, location_id):
        self.calls.append(("get_voice_of_merchant_state", (location_id,), {}))
        return dict(self.voice_state)

    async def list_verifications(self, location_id):
        self.calls.append(("list_verifications", (location_id,), {}))
        return [
            {
                "name": "locations/loc-live/verifications/1",
                "method": "PHONE_CALL",
                "state": "COMPLETED",
                "createTime": "2026-12-19T08:00:00Z",
            }
        ]

    async def fetch_verification_options(self, location_id):
        self.calls.append(("fetch_verification_options", (location_id,), {}))
        return [{"method": "PHONE_CALL", "phoneNumber": "+966500000001"}]

    async def list_media(self, account_id, location_id, *, category=None, **kwargs):
        self.calls.append(
            ("list_media", (account_id, location_id), {"category": category})
        )
        items = [
            {
                "name": "accounts/1/locations/loc-live/media/m1",
                "mediaFormat": "PHOTO",
                "locationAssociation": {"category": "EXTERIOR"},
                "createTime": "2026-12-19T08:00:00Z",
                "description": "Front entrance",
            }
        ]
        if category:
            items = [
                item
                for item in items
                if item["locationAssociation"]["category"] == category
            ]
        return {"mediaItems": items, "totalMediaItemCount": len(items)}

    async def get_service_items(self, location_id):
        self.calls.append(("get_service_items", (location_id,), {}))
        return [
            {"freeFormServiceItem": {"label": {"displayName": "Agent setup"}}},
            {"freeFormServiceItem": {"label": {"displayName": "Onboarding"}}},
        ]

    async def list_local_posts(self, account_id, location_id):
        self.calls.append(("list_local_posts", (account_id, location_id), {}))
        return [
            {
                "name": "accounts/account-1/locations/loc-live/localPosts/p1",
                "topicType": "STANDARD",
                "state": "LIVE",
                "summary": "Weekend offer live",
                "callToAction": {
                    "actionType": "ORDER",
                    "url": "https://order.example.com",
                },
                "createTime": "2026-12-19T08:00:00Z",
            },
            {
                "name": "accounts/account-1/locations/loc-live/localPosts/p2",
                "topicType": "OFFER",
                "state": "LIVE",
                "summary": "Holiday menu",
                "offer": {
                    "couponCode": "HOLIDAY",
                    "redeemOnlineUrl": "https://order.example.com/holiday",
                },
                "createTime": "2026-12-20T08:00:00Z",
            },
        ]

    async def fetch_performance_timeseries(self, location_id, start, end):
        self.calls.append(
            ("fetch_performance_timeseries", (location_id, start, end), {})
        )
        from datetime import date

        return {
            "BUSINESS_IMPRESSIONS_DESKTOP_MAPS": [(date(2026, 12, 18), 10)],
            "BUSINESS_IMPRESSIONS_MOBILE_MAPS": [(date(2026, 12, 18), 20)],
            "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH": [(date(2026, 12, 18), 5)],
            "WEBSITE_CLICKS": [(date(2026, 12, 18), 3)],
            "CALL_CLICKS": [(date(2026, 12, 18), 2)],
            "BUSINESS_DIRECTION_REQUESTS": [(date(2026, 12, 18), 4)],
        }


async def _channel(db, user_id: str, *, channel_id: str = "live-ch") -> Channel:
    channel = Channel(
        id=channel_id,
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="account-1",
        listing_key="loc-live",
        display_name="Sayvors Riyadh",
        status="active",
        access_token=encrypt_token("access-token"),
        refresh_token=encrypt_token("refresh-token"),
        metadata_json=json.dumps(
            {
                "location_id": "loc-live",
                "country": "SA",
                "account_id": "account-1",
            }
        ),
    )
    db.add(channel)
    await db.commit()
    return channel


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


def _wire(db, monkeypatch, fake: FakeGoogleClient):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)

    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)

    from app.modules.locations import service as locations_service

    async def _client(db_, channel_):
        fake.calls.append(("open_client", (channel_.id,), {}))
        return fake

    monkeypatch.setattr(locations_service, "_google_client", _client)


async def test_live_google_profile_and_attributes(db, user_id, monkeypatch):
    channel = await _channel(db, user_id)
    fake = FakeGoogleClient()
    _wire(db, monkeypatch, fake)
    from app.modules.mcp_server.tools.google_live import (
        sayvors_google_attributes,
        sayvors_google_profile,
    )

    with _mcp_context(user_id):
        profile = await sayvors_google_profile(channel.id)
        assert "Live Google profile" in profile
        assert "Sayvors Riyadh" in profile
        assert "Software company" in profile
        assert "Monday: 09:00–17:00" in profile
        assert "ChIJ-live" in profile
        assert "Agent setup" in profile
        open_call = next(c for c in fake.calls if c[0] == "open_client")
        assert open_call[1] == (channel.id,)
        loc_call = next(c for c in fake.calls if c[0] == "get_location")
        assert loc_call[1] == ("loc-live",)
        assert "title" in (loc_call[2]["read_mask"] or "")
        assert "profile" in (loc_call[2]["read_mask"] or "")

        attrs = await sayvors_google_attributes(channel.id)
        assert "Live Google attributes" in attrs
        assert "wi_fi" in attrs
        assert "free_wi_fi" in attrs
        assert "accepted" in attrs
        assert "Wi-Fi" in attrs
        assert "Free" in attrs
        assert "ENUM" in attrs

        values_only = await sayvors_google_attributes(
            channel.id, include_available=False
        )
        assert "wi_fi" in values_only
        assert "Available attributes" not in values_only
    assert fake.closed >= 3


async def test_live_google_verification_options_and_service_items(
    db, user_id, monkeypatch
):
    channel = await _channel(db, user_id)
    fake = FakeGoogleClient()
    _wire(db, monkeypatch, fake)
    from app.modules.mcp_server.tools.google_live import (
        sayvors_google_service_items,
        sayvors_google_verification,
    )

    with _mcp_context(user_id):
        verified = await sayvors_google_verification(channel.id)
        assert "Live Google verification" in verified
        assert "Voice of Merchant: verified" in verified
        assert "PHONE_CALL" in verified
        assert "COMPLETED" in verified
        assert "2026-12-19 08:00" in verified
        assert not any(c[0] == "fetch_verification_options" for c in fake.calls)

        fake.voice_state = {
            "hasVoiceOfMerchant": False,
            "hasBusinessAuthority": True,
        }
        unverified = await sayvors_google_verification(
            channel.id, include_options=True
        )
        assert "Voice of Merchant: not verified" in unverified
        assert "Eligible verification options" in unverified
        assert "phoneNumber=+966500000001" in unverified
        assert any(c[0] == "fetch_verification_options" for c in fake.calls)

        services = await sayvors_google_service_items(channel.id)
        assert "Live Google services" in services
        assert "Agent setup" in services
        assert "Onboarding" in services
        assert "Service items: 2" in services


async def test_live_google_media_and_pending_edits(db, user_id, monkeypatch):
    channel = await _channel(db, user_id)
    fake = FakeGoogleClient()
    _wire(db, monkeypatch, fake)
    from app.modules.locations import google_status
    from app.modules.mcp_server.tools.google_live import (
        sayvors_google_pending_edits,
        sayvors_list_google_media,
    )

    with _mcp_context(user_id):
        media = await sayvors_list_google_media(channel.id)
        assert "Live Google media" in media
        assert "accounts/1/locations/loc-live/media/m1" in media
        assert "EXTERIOR" in media
        assert "PHOTO" in media
        assert "Front entrance" in media
        assert "2026-12-19 08:00" in media

        filtered = await sayvors_list_google_media(
            channel.id, category="profile"
        )
        assert "Shown: 0 of 0" in filtered
        media_call = next(
            c for c in reversed(fake.calls) if c[0] == "list_media"
        )
        assert media_call[2]["category"] == "PROFILE"

        bad = await sayvors_list_google_media(channel.id, category="nope")
        assert "Invalid media category" in bad

        snapshot_calls: list[dict] = []

        async def _fake_snapshot(channel_, listing_id, *, force=False):
            snapshot_calls.append(
                {
                    "channel_id": channel_.id,
                    "listing_id": listing_id,
                    "force": force,
                }
            )
            return {
                "sections": {
                    "hours.regular": {
                        "stage": "pending",
                        "rejection_reason": None,
                        "update_time": "2026-12-19T09:00:00Z",
                    },
                    "name": {
                        "stage": "rejected",
                        "rejection_reason": "reserved name",
                        "update_time": "2026-12-19T09:05:00Z",
                    },
                },
                "current": {
                    "name": "Sayvors Riyadh",
                    "phone": "+966500000001",
                },
                "checked_at": "2026-12-19T09:10:00Z",
                "alpha_available": True,
                "reason": None,
                "source": "live",
            }

        monkeypatch.setattr(google_status, "snapshot", _fake_snapshot)
        edits = await sayvors_google_pending_edits(channel.id, force=True)
        assert "Live Google edit status" in edits
        assert "Source: live" in edits
        assert "hours.regular" in edits
        assert "pending" in edits
        assert "rejected" in edits
        assert "reserved name" in edits
        assert "Sayvors Riyadh" in edits
        assert snapshot_calls == [
            {
                "channel_id": channel.id,
                "listing_id": "loc-live",
                "force": True,
            }
        ]

        async def _unavailable(channel_, listing_id, *, force=False):
            return {
                "sections": {},
                "current": {},
                "checked_at": None,
                "alpha_available": False,
                "reason": "budget",
                "source": "unavailable",
            }

        monkeypatch.setattr(google_status, "snapshot", _unavailable)
        unavailable = await sayvors_google_pending_edits(channel.id)
        assert "Source: unavailable" in unavailable
        assert "No pending state is inferred" in unavailable


async def test_live_google_posts_and_performance_reads(db, user_id, monkeypatch):
    channel = await _channel(db, user_id)
    fake = FakeGoogleClient()
    _wire(db, monkeypatch, fake)
    from app.modules.mcp_server.tools.google_live import (
        sayvors_google_performance_live,
        sayvors_list_google_posts_live,
    )

    with _mcp_context(user_id):
        posts = await sayvors_list_google_posts_live(channel.id, limit=1)
        assert "Live Google posts" in posts
        assert "Shown: 1 of 2 live post(s)" in posts
        assert "Holiday menu" in posts
        assert "HOLIDAY" in posts
        assert "Weekend offer live" not in posts
        assert "1 more live post(s) not shown" in posts

        perf = await sayvors_google_performance_live(channel.id, days=7)
        assert "Live Google performance" in perf
        assert "Days with data: 1" in perf
        assert "Map views" in perf
        assert "30" in perf
        assert "Search views" in perf
        assert "Website clicks" in perf
        assert "Calls" in perf
        assert "Directions" in perf


async def test_category_search_tenant_isolation_and_visible_errors(
    db, user_id, other_user_id, monkeypatch
):
    channel = await _channel(db, user_id)
    fake = FakeGoogleClient()
    _wire(db, monkeypatch, fake)
    from app.modules.locations import service as locations_service
    from app.modules.mcp_server.tools.google_live import (
        sayvors_google_profile,
        sayvors_search_google_categories,
    )

    captured: list[tuple] = []

    async def _categories(db_, tenant, query, region, **kwargs):
        captured.append((tenant, query, region))
        return [
            {"name": "gcid:coffee_shop", "display_name": "Coffee shop"},
            {"name": "gcid:restaurant", "display_name": "Restaurant"},
        ]

    monkeypatch.setattr(
        locations_service, "list_google_categories", _categories
    )
    with _mcp_context(user_id):
        result = await sayvors_search_google_categories(
            "coffee", location_id=channel.id
        )
        assert "Google category search" in result
        assert "gcid:coffee_shop" in result
        assert "Coffee shop" in result
        assert "Region: SA" in result
        assert captured == [(user_id, "coffee", "SA")]

        limited = await sayvors_search_google_categories(
            "coffee", region_code="ae", limit=1
        )
        assert "Region: AE" in limited
        assert "gcid:restaurant" not in limited

        denied = await sayvors_search_google_categories(
            "coffee", location_id="loc-not-mine"
        )
        assert "No location 'loc-not-mine' in this workspace" in denied

        other = await _channel(
            db, other_user_id, channel_id="other-live-ch"
        )
        foreign = await sayvors_google_profile(other.id)
        assert f"No location '{other.id}' in this workspace" in foreign

        channel.status = "disconnected"
        await db.commit()
        inactive = await sayvors_google_profile(channel.id)
        assert "is not active" in inactive

        channel.status = "active"
        await db.commit()
        fake.fail_profile = GoogleReviewsError("google denied", 403)
        failed = await sayvors_google_profile(channel.id)
        assert "Google profile read failed" in failed
        assert "google denied" in failed
