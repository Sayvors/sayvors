"""Native Google Business Information push (no network — HTTP mocked).

Covers the mapping builders (hours/special/more/attributes/categories),
per-section failure containment, the provider seam, and the opening-date
round trip. Live-API verification happens when GBP access lands; until
then every external shape is asserted exactly as coded.
"""
import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.modules.channels.google_business import (
    build_attributes,
    build_more_hours,
    build_regular_periods,
    parse_special_entry,
)


def test_regular_periods_normal_and_closed():
    periods = build_regular_periods({
        "Monday": {"open": "09:00", "close": "17:00", "closed": False},
        "Tuesday": {"open": "", "close": "", "closed": True},
    })
    assert periods == [{
        "openDay": "MONDAY", "openTime": {"hours": 9, "minutes": 0},
        "closeDay": "MONDAY", "closeTime": {"hours": 17, "minutes": 0},
    }]


def test_regular_periods_all_day_closes_at_24():
    periods = build_regular_periods({
        "Monday": {"open": "00:00", "close": "00:00", "closed": False, "all_day": True},
    })
    assert periods == [{
        "openDay": "MONDAY", "openTime": {"hours": 0, "minutes": 0},
        "closeDay": "MONDAY", "closeTime": {"hours": 24, "minutes": 0},
    }]


def test_regular_periods_overnight_rolls_close_day():
    periods = build_regular_periods({
        "Friday": {"open": "20:00", "close": "02:00", "closed": False},
    })
    assert periods[0]["openDay"] == "FRIDAY"
    assert periods[0]["closeDay"] == "SATURDAY"


def test_regular_periods_garbage_skipped():
    assert build_regular_periods({
        "Monday": {"open": "nine", "close": "17:00", "closed": False},
    }) == []
    assert build_regular_periods({}) == []


def test_special_entry_range_and_closed():
    parsed = parse_special_entry(
        {"date": "2026-12-25", "hours": "09:00 - 13:00", "reason": "Xmas"})
    assert parsed["startDate"] == {"year": 2026, "month": 12, "day": 25}
    assert parsed["openTime"] == {"hours": 9, "minutes": 0}
    assert parsed["closeTime"] == {"hours": 13, "minutes": 0}
    assert parse_special_entry(
        {"date": "2026-01-01", "hours": "closed", "reason": ""}) == {
        "startDate": {"year": 2026, "month": 1, "day": 1}, "closed": True}
    assert parse_special_entry(
        {"date": "2026-01-01", "hours": "whenever", "reason": ""}) is None
    assert parse_special_entry(
        {"date": "not-a-date", "hours": "09:00 - 10:00", "reason": ""}) is None


def test_more_hours_mapping_and_unknown_skip():
    built, skipped = build_more_hours([
        {"type": "Delivery", "open": "10:00", "close": "22:00"},
        {"type": "Happy Hour", "open": "17:00", "close": "19:00"},
        {"type": "Moonlight", "open": "00:00", "close": "01:00"},
    ])
    assert [b["hoursTypeId"] for b in built] == ["DELIVERY", "HAPPY_HOUR"]
    assert skipped == ["Moonlight"]


def test_attributes_map_to_google_attributes_body():
    entries, mask, skipped, unsupported = build_attributes({
        "wheelchair accessible entrance": "yes",
        "free wifi": "yes",
        "mystery perk": "yes",
        "outdoor seating": "sometimes",
    })
    by_name = {e["name"]: e["values"] for e in entries}
    assert by_name["attributes/has_wheelchair_accessible_entrance"] == [True]
    assert by_name["attributes/wi_fi"] == ["free_wi_fi"]
    assert mask == ["has_wheelchair_accessible_entrance", "wi_fi"]
    assert sorted(skipped) == ["mystery perk", "outdoor seating"]
    assert unsupported == []


def test_attributes_support_typed_values_and_metadata_filtering():
    metadata = [
        {"parent": "attributes/wi_fi", "displayName": "Wi-Fi",
         "valueType": "ENUM",
         "valueMetadata": [{"value": "free_wi_fi", "displayName": "Free"},
                           {"value": "paid_wi_fi", "displayName": "Paid"}]},
        {"parent": "attributes/url_facebook", "displayName": "Facebook",
         "valueType": "URL"},
        {"parent": "attributes/pay_credit_card_types_accepted",
         "displayName": "Credit cards", "valueType": "REPEATED_ENUM",
         "repeatable": True,
         "valueMetadata": [{"value": "visa", "displayName": "VISA"},
                           {"value": "mastercard", "displayName": "MasterCard"},
                           {"value": "jcb", "displayName": "JCB"}]},
        {"parent": "attributes/has_delivery", "displayName": "Delivery",
         "valueType": "BOOL"},
    ]
    entries, mask, skipped, unsupported = build_attributes({
        "wi_fi": "paid_wi_fi",
        "url_facebook": "https://facebook.com/sayvors",
        "pay_credit_card_types_accepted": "visa, mastercard",
        "has_wheelchair_accessible_entrance": "yes",
    }, metadata=metadata)
    by_name = {e["name"]: e for e in entries}
    assert by_name["attributes/wi_fi"]["values"] == ["paid_wi_fi"]
    assert by_name["attributes/url_facebook"]["uriValues"] == [
        {"uri": "https://facebook.com/sayvors"}
    ]
    repeated = by_name["attributes/pay_credit_card_types_accepted"]
    assert repeated["repeatedEnumValue"] == {
        "setValues": ["visa", "mastercard"],
        "unsetValues": ["jcb"],
    }
    assert mask == [
        "pay_credit_card_types_accepted", "url_facebook", "wi_fi",
    ]
    assert skipped == []
    assert unsupported == ["has_wheelchair_accessible_entrance"]


def test_attributes_previous_removed_via_mask_and_legacy_enum_delete():
    entries, mask, skipped, unsupported = build_attributes(
        {"free wifi": "no"},
        previous={
            "free wifi": "yes",
            "has_wheelchair_accessible_entrance": "yes",
            "Research Company": "yes",
        },
    )
    assert entries == []
    assert mask == ["has_wheelchair_accessible_entrance", "wi_fi"]
    assert skipped == []
    assert unsupported == []


def test_legacy_attribute_ids_are_in_static_catalog():
    from app.modules.channels.google_attributes import (
        LEGACY_ATTRIBUTE_SPECS,
        resolve_attribute_id,
        _STATIC_CATALOG,
    )

    assert {
        spec["id"]
        for spec in LEGACY_ATTRIBUTE_SPECS.values()
        if spec["id"] not in _STATIC_CATALOG
    } == set()
    assert resolve_attribute_id("Free WiFi") == "wi_fi"
    assert resolve_attribute_id("attributes/url_facebook") == "url_facebook"
    assert resolve_attribute_id("Research Company") is None


@pytest.mark.asyncio
async def test_update_attributes_patch_contract(monkeypatch):
    from types import SimpleNamespace
    from app.modules.channels.google_business import GoogleBusinessClient

    captured = {}

    async def _request(self, method, url, params=None, json=None):
        captured.update(method=method, url=url, params=params, json=json)
        return SimpleNamespace(
            status_code=200,
            text="{}",
            json=lambda: {"name": "locations/123/attributes"},
        )

    monkeypatch.setattr(GoogleBusinessClient, "_authed_request", _request)
    client = GoogleBusinessClient("tok", None)
    try:
        await client.update_attributes(
            "123",
            [{"name": "attributes/wi_fi", "values": ["free_wi_fi"]}],
            mask_ids=["has_delivery"],
        )
    finally:
        await client.close()
    assert captured["method"] == "PATCH"
    assert captured["url"].endswith("/v1/locations/123/attributes")
    assert captured["params"] == {
        "attributeMask": "attributes/has_delivery,attributes/wi_fi"
    }
    assert captured["json"] == {
        "name": "locations/123/attributes",
        "attributes": [{"name": "attributes/wi_fi", "values": ["free_wi_fi"]}],
    }


def test_url_attribute_upgrades_http_to_https():
    metadata = [{"parent": "attributes/url_twitter", "valueType": "URL"}]
    entries, mask, skipped, unsupported = build_attributes(
        {"url_twitter": "http://x.com/sayvors"}, metadata=metadata
    )
    assert entries == [
        {"name": "attributes/url_twitter", "uriValues": [{"uri": "https://x.com/sayvors"}]}
    ]
    assert mask == ["url_twitter"]
    assert skipped == []
    assert unsupported == []


@pytest.mark.asyncio
async def test_update_attributes_error_surfaces_field_violations(monkeypatch):
    from types import SimpleNamespace
    from app.modules.channels.google_business import GoogleBusinessClient
    from app.modules.channels.google_reviews import GoogleReviewsError

    body = {
        "error": {
            "code": 400,
            "message": "Request contains an invalid argument.",
            "status": "INVALID_ARGUMENT",
            "details": [{
                "@type": "type.googleapis.com/google.rpc.BadRequest",
                "fieldViolations": [{
                    "field": "attributes[1].uriValues[0].uri",
                    "description": "URI must use https://",
                }],
            }],
        }
    }
    resp = SimpleNamespace(status_code=400, text=json.dumps(body), json=lambda: body)

    async def _request(self, method, url, params=None, json=None):
        return resp

    monkeypatch.setattr(GoogleBusinessClient, "_authed_request", _request)
    client = GoogleBusinessClient("tok", None)
    try:
        with pytest.raises(GoogleReviewsError) as exc:
            await client.update_attributes(
                "123",
                [{"name": "attributes/url_twitter", "uriValues": [{"uri": "https://x.com/sayvors"}]}],
            )
    finally:
        await client.close()
    reason = str(exc.value)
    assert "attributes[1].uriValues[0].uri: URI must use https://" in reason
    assert "@type" not in reason


@pytest.mark.asyncio
async def test_resolve_category_id_matches_and_misses(monkeypatch):
    from app.modules.channels.google_business import GoogleBusinessClient

    pages = [
        {"categories": [{"name": "categories/gcid:restaurant",
                         "displayName": "Restaurant"}]},
        {"categories": [{"name": "categories/gcid:software_company",
                         "displayName": "Software company"}]},
    ]
    calls = {"n": 0}

    async def _list(self, page_token=None, page_size=100, region_code="US",
                    language_code="en", filter_text=None):
        calls["n"] += 1
        idx = 0 if page_token is None else 1
        out = dict(pages[idx])
        if idx == 0:
            out["nextPageToken"] = "p2"
        return out

    monkeypatch.setattr(GoogleBusinessClient, "list_categories", _list)
    client = GoogleBusinessClient("tok", None)
    try:
        assert await client.resolve_category_id("software COMPANY") == \
            "categories/gcid:software_company"
        assert calls["n"] == 2  # paginated past page one
        assert await client.resolve_category_id("Moonlight Emporium") is None
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_push_profile_per_section_containment(monkeypatch):
    """One rejected section never fails the others; report is exact."""
    from app.modules.channels.google_business import GoogleBusinessClient
    from app.modules.channels.google_reviews import GoogleReviewsError

    calls = []

    async def _patch(self, location_id, body, mask):
        calls.append(mask)
        if mask == "regularHours":
            raise GoogleReviewsError("regularHours rejected", 400)
        return {}

    async def _attrs(self, location_id, entries, *, mask_ids=None):
        calls.append(("attributes", entries, mask_ids))
        return {}

    async def _metadata(self, location_id):
        return [
            {"parent": "attributes/wi_fi", "displayName": "Wi-Fi",
             "valueType": "ENUM",
             "valueMetadata": [{"value": "free_wi_fi", "displayName": "Free"},
                               {"value": "paid_wi_fi", "displayName": "Paid"}]},
        ]

    async def _resolve(self, name, max_pages=10):
        return "categories/gcid:software_company"

    monkeypatch.setattr(GoogleBusinessClient, "patch_location", _patch)
    monkeypatch.setattr(GoogleBusinessClient, "update_attributes", _attrs)
    monkeypatch.setattr(GoogleBusinessClient, "get_attribute_metadata", _metadata)
    monkeypatch.setattr(GoogleBusinessClient, "resolve_category_id", _resolve)
    client = GoogleBusinessClient("tok", None)
    try:
        report = await client.push_profile(
            "loc-1",
            description="Hi",
            categories={"primary": "Software company"},
            hours={"regular": {"Monday": {"open": "09:00", "close": "17:00",
                                          "closed": False}}},
            attributes={"free wifi": "yes"},
        )
    finally:
        await client.close()
    assert "description" in report["pushed"]
    assert "categories" in report["pushed"]
    assert "attributes" in report["pushed"]
    assert "hours.regular" not in report["pushed"]
    assert "hours.regular" in report["skipped"]


@pytest.mark.asyncio
async def test_push_profile_supports_labels_services_open_status_and_address(monkeypatch):
    from app.modules.channels.google_business import GoogleBusinessClient

    calls: list[tuple[str, dict]] = []

    async def _patch(self, location_id, body, mask):
        calls.append((mask, body))
        return {}

    async def _location(self, location_id, read_mask=None):
        return {
            "categories": {
                "primaryCategory": {
                    "name": "gcid:cafe",
                    "serviceTypes": [
                        {"serviceTypeId": "gcid:coffee_shop", "displayName": "Coffee"}
                    ],
                }
            }
        }

    monkeypatch.setattr(GoogleBusinessClient, "patch_location", _patch)
    monkeypatch.setattr(GoogleBusinessClient, "get_location", _location)
    client = GoogleBusinessClient("tok", None)
    try:
        report = await client.push_profile(
            "loc-1",
            labels=["vip"],
            services=["Coffee", "Custom catering"],
            open_status="CLOSED_TEMPORARILY",
            storefront_address={
                "regionCode": "SA",
                "languageCode": "en",
                "locality": "Riyadh",
                "addressLines": ["King Fahd Rd"],
            },
        )
    finally:
        await client.close()
    assert set(report["pushed"]) == {
        "labels",
        "services",
        "open_status",
        "address",
    }
    by_mask = {mask: body for mask, body in calls}
    assert by_mask["labels"] == {"labels": ["vip"]}
    assert by_mask["openInfo.status"] == {
        "openInfo": {"status": "CLOSED_TEMPORARILY"}
    }
    assert by_mask["storefrontAddress"]["storefrontAddress"]["locality"] == "Riyadh"
    assert by_mask["serviceItems"]["serviceItems"] == [
        {"structuredServiceItem": {"serviceTypeId": "gcid:coffee_shop"}},
        {
            "freeFormServiceItem": {
                "category": "gcid:cafe",
                "label": {"displayName": "Custom catering", "languageCode": "en"},
            }
        },
    ]


@pytest.mark.asyncio
async def test_push_phone_sends_complete_phone_numbers(monkeypatch):
    """Google rejects phoneNumbers.primaryPhone as an update mask.

    Both fields must be sent under mask ``phoneNumbers``; the existing
    additional numbers must be preserved.
    """
    from app.modules.channels.google_business import GoogleBusinessClient

    captured: dict = {}

    async def _phones(self, location_id):
        return {"primaryPhone": "050 000 0000", "additionalPhones": ["+966 11 000 0000"]}

    async def _patch(self, location_id, body, mask):
        captured["body"] = body
        captured["mask"] = mask
        return {}

    monkeypatch.setattr(GoogleBusinessClient, "get_phone_numbers", _phones)
    monkeypatch.setattr(GoogleBusinessClient, "patch_location", _patch)
    client = GoogleBusinessClient("tok", None)
    try:
        report = await client.push_profile("loc-1", phone="+92 346 0561173")
    finally:
        await client.close()

    assert report["pushed"] == ["phone"]
    assert captured["mask"] == "phoneNumbers"
    assert captured["body"]["phoneNumbers"]["primaryPhone"] == "+92 346 0561173"
    assert captured["body"]["phoneNumbers"]["additionalPhones"] == ["+966 11 000 0000"]


@pytest.mark.asyncio
async def test_push_categories_sends_both_fields_under_categories_mask(monkeypatch):
    """Google rejects categories.primaryCategory as an update mask.

    The Categories object must be sent complete: primary + additional under
    mask ``categories``. A primary-only patch returns 400 INVALID_ARGUMENT and
    leaves the change local-only.
    """
    from app.modules.channels.google_business import GoogleBusinessClient

    captured: dict = {}
    ids = {
        "Software company": "categories/gcid:software_company",
        "Cafe": "categories/gcid:cafe",
    }

    async def _patch(self, location_id, body, mask):
        captured["body"] = body
        captured["mask"] = mask
        return {}

    async def _resolve(self, name, max_pages=10):
        return ids.get(name)

    monkeypatch.setattr(GoogleBusinessClient, "patch_location", _patch)
    monkeypatch.setattr(GoogleBusinessClient, "resolve_category_id", _resolve)
    client = GoogleBusinessClient("tok", None)
    try:
        report = await client.push_profile(
            "loc-1",
            categories={
                "primary": "Software company",
                "additional": ["Cafe", "Not a category"],
            },
        )
    finally:
        await client.close()

    assert report["pushed"] == ["categories"]
    assert captured["mask"] == "categories"
    assert captured["body"]["categories"]["primaryCategory"]["name"] == (
        "categories/gcid:software_company"
    )
    assert captured["body"]["categories"]["additionalCategories"] == [
        {"name": "categories/gcid:cafe"}
    ]
    assert "Not a category" in report["skipped"]["categories.additional"]


def _native_channel(db, user_id, listing_id="loc-google-1"):
    import json as _json

    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token

    db.add(Channel(
        id="ch-native-1", user_id=user_id, platform="google_reviews",
        platform_user_id=listing_id, display_name="Native",
        access_token=encrypt_token("at"), refresh_token=encrypt_token("rt"),
        status="active",
        metadata_json=_json.dumps({"location_id": listing_id}),
    ))


@pytest.mark.asyncio
async def test_native_locations_no_channel_saves_locally(db, user_id):
    """No native channel: local save lands, google_synced stays empty."""
    from app.modules.locations import service as locations

    out = await locations.update_profile(
        db, user_id, "loc-1", description="Hello",
        categories=None, hours=None, service_area=None, attributes=None,
    )
    assert out["description"] == "Hello"
    assert out["google_synced"] == []


@pytest.mark.asyncio
async def test_native_locations_pushes_via_google_client(monkeypatch, db, user_id):
    from app.modules.channels import google_business as gb
    from app.modules.locations import service as locations

    _native_channel(db, user_id)
    await db.commit()
    seen = {}

    async def _push(self, location_id, **kw):
        seen["location_id"] = location_id
        seen["kw"] = kw
        return {"pushed": ["description", "categories"], "skipped": {}}

    monkeypatch.setattr(gb.GoogleBusinessClient, "push_profile", _push)
    out = await locations.update_profile(
        db, user_id, "loc-google-1", description="Hello",
        categories={"primary": "Software company"}, hours=None,
        service_area=None, attributes=None,
    )
    assert seen["location_id"] == "loc-google-1"
    assert seen["kw"]["description"] == "Hello"
    assert out["google_pushed"] == ["description", "categories"]
    assert {"description", "categories"} <= set(out["google_synced"])


@pytest.mark.asyncio
async def test_opening_date_round_trip(db, user_id):
    from app.modules.locations import service as locations

    out = await locations.update_profile(
        db, user_id, "loc-1", description=None, categories=None, hours=None,
        service_area=None, attributes=None, opening_date="2020-05-17",
    )
    assert out["opening_date"] == "2020-05-17"
    again = await locations.get_profile(db, user_id, "loc-1")
    assert again["opening_date"] == "2020-05-17"
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        await locations.update_profile(
            db, user_id, "loc-1", description=None, categories=None,
            hours=None, service_area=None, attributes=None,
            opening_date="17-05-2020",
        )


@pytest.mark.asyncio
async def test_push_profile_skips_incomplete_regular_hours(monkeypatch):
    """Open days without open/close times must not be pushed as empty periods."""
    from app.modules.channels.google_business import GoogleBusinessClient

    calls = []

    async def _patch(self, location_id, body, mask):
        calls.append((mask, body))
        return {}

    monkeypatch.setattr(GoogleBusinessClient, "patch_location", _patch)
    client = GoogleBusinessClient("tok", None)
    try:
        report = await client.push_profile(
            "loc-1",
            hours={
                "regular": {
                    "Monday": {"open": "", "close": "", "closed": False},
                    "Tuesday": {"open": "09:00", "close": "17:00", "closed": False},
                }
            },
        )
    finally:
        await client.close()

    assert calls == []
    assert "hours.regular" not in report["pushed"]
    assert "Open days are missing open/close times" in report["skipped"]["hours.regular"]
    assert "Monday" in report["skipped"]["hours.regular"]
