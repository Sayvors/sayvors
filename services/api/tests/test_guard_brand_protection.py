"""Sayvors Guard brand protection: whitelist, fake listing scan, alerts."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.modules.channels.models import Channel
from app.modules.email.models import EmailOutbox
from app.modules.guard import brand_protection as bp
from app.modules.guard import brand_worker, service as guard_service
from app.modules.guard import website_discovery as wd
from app.modules.guard import website_evidence as we
from app.modules.guard import website_protection as wp
from app.modules.guard.models import (
    GuardAlert,
    GuardBrand,
    GuardBrandKeyword,
    GuardBrandScan,
    GuardState,
    GuardWhitelistLocation,
)
from app.modules.notifications.models import Notification
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _no_live_website_scans_by_default(monkeypatch):
    """Existing listing tests must never make live web-search/CT requests.

    Website-protection tests opt back in and inject all network seams.
    """
    monkeypatch.setattr(
        "app.modules.guard.website_protection.website_scan_enabled",
        lambda: False,
    )


def _place(
    place_id: str,
    name: str,
    *,
    phone: str | None = None,
    website: str | None = None,
    address: str | None = "King Fahd Rd, Riyadh",
    maps: str | None = None,
) -> dict:
    return {
        "place_id": place_id,
        "name": name,
        "address": address,
        "phone": phone,
        "website": website,
        "google_maps_uri": maps or f"https://maps.google.com/?cid={place_id}",
        "latitude": 24.7136,
        "longitude": 46.6753,
    }


async def _seed_official(
    db,
    user_id: str,
    *,
    channel_id: str = "guard-brand-ch",
    place_id: str = "ChIJ-official-1",
    name: str = "Tamkeen HR",
    phone: str = "+966500000001",
    website: str = "https://tamkeen.example",
):
    if await db.get(User, user_id) is None:
        db.add(
            User(
                id=user_id,
                email="brand-owner@example.com",
                first_name="Brand",
                last_name="Owner",
                password_hash="x",
                business_name=name,
            )
        )
    channel = Channel(
        id=channel_id,
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="accounts/1",
        listing_key="locations/1",
        display_name=name,
        status="active",
        metadata_json=json.dumps({
            "location_id": "locations/1",
            "place_id": place_id,
            "maps_url": f"https://maps.google.com/?cid={place_id}",
        }),
    )
    db.add(channel)
    db.add(
        GuardState(
            id=str(uuid.uuid4()),
            tenant_id=user_id,
            channel_id=channel_id,
            location_id="locations/1",
            monitor_enabled=True,
            fields={
                "place_id": place_id,
                "title": name,
                "phone_primary": phone,
                "website": website,
                "maps_url": f"https://maps.google.com/?cid={place_id}",
                "address_lines": ["King Fahd Rd"],
                "locality": "Riyadh",
                "region_code": "SA",
                "latitude": 24.7136,
                "longitude": 46.6753,
            },
        )
    )
    await db.commit()
    return channel


async def _seed_extra_location(db, user_id, *, channel_id, place_id, country, website):
    db.add(
        Channel(
            id=channel_id,
            user_id=user_id,
            platform="google_reviews",
            platform_user_id="accounts/2",
            listing_key=f"locations/{channel_id}",
            display_name="Tamkeen HR Dubai",
            status="active",
            metadata_json=json.dumps({
                "location_id": f"locations/{channel_id}",
                "place_id": place_id,
                "country": country,
                "region_code": country,
                "website": website,
            }),
        )
    )
    db.add(
        GuardState(
            id=str(uuid.uuid4()),
            tenant_id=user_id,
            channel_id=channel_id,
            location_id=f"locations/{channel_id}",
            monitor_enabled=True,
            fields={
                "place_id": place_id,
                "title": "Tamkeen HR Dubai",
                "website": website,
                "region_code": country,
                "address_lines": ["Sheikh Zayed Rd"],
                "locality": "Dubai",
            },
        )
    )
    await db.commit()


async def test_brand_defaults_follow_location_countries_and_websites(client, db, user_id):
    """Multi-country locations auto-select every country and official website."""
    await _seed_official(db, user_id)
    await _seed_extra_location(
        db, user_id,
        channel_id="guard-brand-ch-ae",
        place_id="ChIJ-official-2",
        country="AE",
        website="https://dubai.tamkeen.example/",
    )

    res = client.get("/api/v1/guard/brand")
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body["brand"]["region_codes"]) == {"SA", "AE"}
    assert set(body["brand"]["official_domains"]) == {
        "tamkeen.example", "dubai.tamkeen.example"
    }
    assert body["brand"]["region_codes_auto"] is True
    assert body["brand"]["official_domains_auto"] is True
    assert set(body["detected"]["region_codes"]) == {"SA", "AE"}
    assert set(body["detected"]["official_domains"]) == {
        "tamkeen.example", "dubai.tamkeen.example"
    }
    assert body["brand"]["region_code"] in {"SA", "AE"}

    # Explicit operator choices are not overwritten by later location syncs.
    res = client.put(
        "/api/v1/guard/brand",
        json={"region_codes": ["AE"], "official_domains": ["manual.example"]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["brand"]["region_codes_auto"] is False
    assert res.json()["brand"]["official_domains_auto"] is False
    await _seed_extra_location(
        db, user_id,
        channel_id="guard-brand-ch-us",
        place_id="ChIJ-official-3",
        country="US",
        website="https://us.tamkeen.example",
    )
    after = client.get("/api/v1/guard/brand").json()
    assert after["brand"]["region_codes"] == ["AE"]
    assert after["brand"]["official_domains"] == ["manual.example"]
    assert set(after["detected"]["region_codes"]) == {"SA", "AE", "US"}


# ── pure normalization / matching ───────────────────────────────────────────


async def test_normalization_phone_website_and_brand_matching():
    assert bp.normalize_name("  TAMKEEN   HR ") == "tamkeen hr"
    # Arabic alef/ya/ta-marbuta variants normalize together.
    assert bp.normalize_name("تمكين للموارد") == bp.normalize_name("تَمْكِين لِلموارد")
    assert bp.phones_match("+966500000001", "0500000001")
    assert not bp.phones_match("+966500000001", "+966500000099")
    assert bp.website_host("https://www.Tamkeen.example/path") == "tamkeen.example"
    assert bp.host_matches_official("branch.tamkeen.example", {"tamkeen.example"})
    assert not bp.host_matches_official("tamkeen-scam.example", {"tamkeen.example"})

    aliases = [("tamkeen hr", "Tamkeen HR"), ("تمكين", "تمكين")]
    assert bp.match_brand_name("Tamkeen HR Riyadh", aliases)[1] >= 0.9
    assert bp.match_brand_name("Tamkeen HR - Olaya", aliases)[1] >= 0.9
    assert bp.match_brand_name("Tamkeen Restaurant", aliases)[0] is None
    # Small typo still matches; unrelated word does not.
    assert bp.match_brand_name("Tamkean HR", aliases)[1] >= bp.BRAND_MATCH_THRESHOLD
    assert bp.match_brand_name("Coffee House", aliases)[0] is None


# ── API: brand settings, whitelist, keywords, alerts ────────────────────────


async def test_brand_api_auto_whitelists_connected_channel_and_manages_settings(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    monkeypatch.setattr(bp, "places_configured", lambda: True)
    # Legacy rows: the brand name itself and a connected branch name as
    # keywords must be pruned; keywords are extra aliases only.
    brand = await bp.ensure_brand(db, user_id)
    db.add(
        GuardBrandKeyword(
            id="stale-brand-keyword",
            brand_id=brand.id,
            keyword="Tamkeen HR",
            normalized_keyword="tamkeen hr",
        )
    )
    db.add(
        GuardBrandKeyword(
            id="stale-branch-keyword",
            brand_id=brand.id,
            keyword="Tamkeen HR Riyadh",
            normalized_keyword="tamkeen hr riyadh",
        )
    )
    await db.commit()

    res = client.get("/api/v1/guard/brand")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["brand"]["name"] == "Tamkeen HR"
    assert body["brand"]["places_configured"] is True
    assert body["whitelist"] == [
        {
            "id": body["whitelist"][0]["id"],
            "place_id": "ChIJ-official-1",
            "channel_id": "guard-brand-ch",
            "official_name": "Tamkeen HR",
            "official_phone": "+966500000001",
            "official_website": "https://tamkeen.example",
            "address": "King Fahd Rd, Riyadh, SA",
            "lat": 24.7136,
            "lng": 46.6753,
            "source": "google_channel",
            "is_active": True,
            "validation_status": "unchecked",
            "last_validated_at": None,
            "removable": False,
        }
    ]
    assert body["keywords"] == []
    assert body["scans"] == []

    # Update settings + add an Arabic alias.
    res = client.put(
        "/api/v1/guard/brand",
        json={
            "alert_email": "security@tamkeen.example",
            "scan_interval_hours": 6,
            "official_domains": ["https://www.Tamkeen.example"],
        },
    )
    assert res.status_code == 200, res.text
    updated = res.json()["brand"]
    assert updated["alert_email"] == "security@tamkeen.example"
    assert updated["scan_interval_hours"] == 6
    assert updated["official_domains"] == ["tamkeen.example"]
    # Auto-derived from the connected Riyadh location; explicit edits below opt out.
    assert updated["region_codes"] == ["SA"]
    assert updated["region_codes_auto"] is True
    assert updated["official_domains_auto"] is False

    # Multi-country scope is saved and validated.
    res = client.put(
        "/api/v1/guard/brand",
        json={"region_codes": ["sa", "AE", "SA"]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["brand"]["region_codes"] == ["SA", "AE"]
    bad_country = client.put(
        "/api/v1/guard/brand",
        json={"region_codes": ["SA", "not-a-country"]},
    )
    assert bad_country.status_code == 400
    # Reset to worldwide for the rest of this test.
    assert client.put(
        "/api/v1/guard/brand", json={"region_codes": []}
    ).status_code == 200

    res = client.post(
        "/api/v1/guard/brand/keywords",
        json={"keyword": "تمكين", "language": "ar"},
    )
    assert res.status_code == 201, res.text
    keywords = res.json()["keywords"]
    assert [kw["keyword"] for kw in keywords] == ["تمكين"]
    arabic_id = keywords[0]["id"]
    # Duplicate alias and aliases already covered by the brand name are rejected.
    assert client.post(
        "/api/v1/guard/brand/keywords", json={"keyword": "تمكين"}
    ).status_code == 400
    assert client.post(
        "/api/v1/guard/brand/keywords", json={"keyword": "TAMKEEN HR"}
    ).status_code == 400

    # Manual official branch can be added and removed; connected branch cannot.
    res = client.post(
        "/api/v1/guard/brand/whitelist",
        json={
            "place_id": "ChIJ-manual-1",
            "official_name": "Tamkeen HR Jeddah",
            "official_phone": "0500000002",
            "official_website": "https://tamkeen.example",
        },
    )
    assert res.status_code == 201, res.text
    whitelist = res.json()["whitelist"]
    manual = next(row for row in whitelist if row["place_id"] == "ChIJ-manual-1")
    assert manual["official_phone"] == "+966500000002"
    assert manual["removable"] is True
    connected = next(row for row in whitelist if row["place_id"] == "ChIJ-official-1")
    assert client.delete(
        f"/api/v1/guard/brand/whitelist/{connected['id']}"
    ).status_code == 400
    assert client.delete(
        f"/api/v1/guard/brand/whitelist/{manual['id']}"
    ).status_code == 200
    assert client.delete(
        f"/api/v1/guard/brand/keywords/{arabic_id}"
    ).status_code == 200


async def test_consumer_view_detects_deviations_and_pending_edits():
    class FakeClient:
        async def get_google_updated(self, location_id, read_mask):
            assert location_id == "loc-1"
            return {
                "location": {
                    "title": "Sayvors Fake",
                    "phoneNumbers": {"primaryPhone": "+966500000009"},
                    "websiteUri": "https://www.sayvors.com/",
                },
                "diffMask": "title,websiteUri",
                "pendingMask": "phoneNumbers",
            }

        async def get_extended_location(self, location_id):
            raise RuntimeError("alpha not enabled")

    merchant = {
        "title": "Sayvors",
        "phone_primary": "+966500000001",
        "website": "https://sayvors.com",
        "description": "Official site",
    }
    info = await guard_service.fetch_consumer_view(
        FakeClient(), "loc-1", merchant_fields=merchant
    )
    assert info["available"] is True
    assert "google_updated" in info["sources"]
    assert info["diff_fields"] == ["title", "website"]
    assert info["pending_fields"] == ["phone_primary"]
    assert info["deadline_at"]
    by_field = {item["field"]: item for item in info["deviations"]}
    assert by_field["title"]["origin"] == "consumer_view"
    assert by_field["phone_primary"]["origin"] == "consumer_view"
    # Website is reported by Google's diffMask even though our normalized
    # value (host) matches; the mask itself is the evidence.
    assert by_field["website"]["origin"] == "diff_mask"
    assert "extended:RuntimeError" in str(info["error"])


async def test_capture_records_consumer_view_tamper_with_deadline(
    db, user_id, monkeypatch
):
    channel = await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.alert_email = "owner@example.com"
    state = (
        await db.execute(select(GuardState).where(GuardState.channel_id == channel.id))
    ).scalar_one()
    state.fields = {}
    await db.commit()
    merchant = {
        "title": "Tamkeen HR",
        "phone_primary": "+966500000001",
        "website": "https://tamkeen.example",
        "place_id": "ChIJ-official-1",
        "region_code": "SA",
    }

    async def fake_snapshot(client, location_id, *, previous_fields=None):
        return dict(merchant)

    async def fake_consumer(client, location_id, *, merchant_fields=None):
        return {
            "available": True,
            "sources": ["google_updated"],
            "diff_fields": ["title"],
            "pending_fields": ["phone_primary"],
            "edit_status": {"phone_primary": "pending"},
            "deviations": [
                {
                    "field": "title",
                    "label": "Business name",
                    "merchant": "Tamkeen HR",
                    "consumer": "Tamkeen HR Scam",
                    "origin": "consumer_view",
                }
            ],
            "deadline_at": "2026-12-28T00:00:00+00:00",
            "error": None,
        }

    async def fake_perf(client, location_id):
        return None

    async def empty_consumer(client, location_id, *, merchant_fields=None):
        return {
            "available": False,
            "sources": [],
            "diff_fields": [],
            "pending_fields": [],
            "edit_status": {},
            "deviations": [],
            "deadline_at": None,
            "error": None,
        }

    monkeypatch.setattr(guard_service, "fetch_live_snapshot", fake_snapshot)
    monkeypatch.setattr(guard_service, "fetch_consumer_view", empty_consumer)
    monkeypatch.setattr(guard_service, "fetch_performance_summary", fake_perf)
    await guard_service.capture_channel(
        db, channel, client=object(), source="scheduled"
    )
    monkeypatch.setattr(guard_service, "fetch_consumer_view", fake_consumer)
    changed = await guard_service.capture_channel(
        db, channel, client=object(), source="scheduled"
    )
    assert changed["changed"] == 0
    assert len(changed["alert_ids"]) == 1
    assert changed["pending_fields"] == ["phone_primary"]
    alert = await db.get(GuardAlert, changed["alert_ids"][0])
    assert alert is not None
    assert alert.alert_type == "DATA_TAMPERED"
    assert alert.severity == "high"
    detected = alert.detected_value
    assert detected["origin"] == "consumer_view"
    assert detected["pending_fields"] == ["phone_primary"]
    assert detected["deadline_at"] == "2026-12-28T00:00:00+00:00"
    assert detected["changes"][0]["field"] == "title"

    emails = (
        await db.execute(select(EmailOutbox).where(EmailOutbox.tenant_id == user_id))
    ).scalars().all()
    assert emails
    assert any("Act before Google" in (email.html or "") for email in emails)
    assert any("2026-12-28" in (email.html or "") for email in emails)
    assert any("not legal advice" in (email.html or "") for email in emails)


async def test_tamper_alert_severity_for_non_identity_fields(db, user_id):
    channel = await _seed_official(db, user_id)

    class ChangeRow:
        id = "change-hours-1"
        field = "regular_hours"
        label = "Regular hours"
        old_value = {"mon": {"open": "09:00", "close": "17:00"}}
        new_value = {"mon": {"open": "10:00", "close": "16:00"}}
        source = "scheduled"

    alerts = await bp.record_tamper_alerts(
        db,
        channel,
        previous_fields={"place_id": "ChIJ-official-1", "regular_hours": ChangeRow.old_value},
        new_fields={"place_id": "ChIJ-official-1", "regular_hours": ChangeRow.new_value},
        change_rows=[ChangeRow()],
        source="scheduled",
        now=NOW,
    )
    assert len(alerts) == 1
    assert alerts[0].alert_type == "DATA_TAMPERED"
    assert alerts[0].severity == "medium"


async def test_duplicate_listing_detected_by_official_phone(db, user_id):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)

    async def fake_search(query, **kwargs):
        return [
            _place(
                "ChIJ-dup-1",
                "Tamkeen HR Riyadh",
                phone="+966500000001",
            )
        ]

    result = await bp.scan_brand(
        db, brand, source="manual", now=NOW, search_fn=fake_search
    )
    assert result["alerts_created"] == 1
    alert = (
        await db.execute(
            select(GuardAlert).where(GuardAlert.place_id == "ChIJ-dup-1")
        )
    ).scalars().one()
    assert alert.alert_type == "DUPLICATE_LISTING"
    assert alert.severity == "medium"
    assert alert.detected_value["duplicate_of_place_id"] == "ChIJ-official-1"
    assert "duplicate_of_official_branch" in alert.detected_value["reasons"]
    assert bp.serialize_alert(alert)["report_url"].startswith(
        "https://www.google.com/maps/place/?q=place_id:"
    )


async def test_scan_uses_arabic_language_for_arabic_markets_and_phone_query(
    db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.region_codes = ["SA"]
    db.add(
        GuardBrandKeyword(
            brand_id=brand.id,
            keyword="تمكين",
            normalized_keyword="تمكين",
            language=None,
            enabled=True,
        )
    )
    await db.commit()
    calls: list[dict] = []

    async def fake_search(query, **kwargs):
        calls.append({"query": query, **kwargs})
        return []

    await bp.scan_brand(db, brand, source="manual", now=NOW, search_fn=fake_search)
    pairs = [(call["query"], call["language"]) for call in calls]
    assert ("تمكين", "ar") in pairs
    # English brand name is searched in Arabic for an Arabic market when the
    # brand has Arabic script somewhere.
    assert ("Tamkeen HR", "ar") in pairs
    assert any(call["query"] == "+966500000001" for call in calls)


async def test_whitelist_add_validates_place_and_rejects_not_found(
    db, user_id, monkeypatch
):
    async def fake_lookup(place_id):
        if place_id == "ChIJ-dead":
            return {"checked": True, "found": False}
        return {
            "checked": True,
            "found": True,
            "place_id": "ChIJ-new",
            "name": "Tamkeen Branch",
            "address": "Olaya, Riyadh",
            "latitude": 24.7,
            "longitude": 46.67,
            "moved_place_id": "ChIJ-new",
        }

    monkeypatch.setattr(bp, "lookup_place_for_whitelist", fake_lookup)
    with pytest.raises(ValueError):
        await bp.add_whitelist_location(db, user_id, {"place_id": "ChIJ-dead"})
    row = await bp.add_whitelist_location(db, user_id, {"place_id": "ChIJ-old"})
    assert row.place_id == "ChIJ-new"
    assert row.validation_status == "moved"
    assert row.official_name == "Tamkeen Branch"
    assert row.address == "Olaya, Riyadh"


async def test_whitelist_add_without_places_key_stays_unchecked(
    db, user_id, monkeypatch
):
    monkeypatch.setattr(bp.settings, "GOOGLE_PLACES_API_KEY", "")
    row = await bp.add_whitelist_location(db, user_id, {"place_id": "ChIJ-any-1"})
    assert row.validation_status == "unchecked"
    assert row.last_validated_at is None


async def test_validate_whitelist_flags_not_found(db, user_id, monkeypatch):
    monkeypatch.setattr(bp.settings, "GOOGLE_PLACES_API_KEY", "")
    row = await bp.add_whitelist_location(
        db, user_id, {"place_id": "ChIJ-dead-2", "official_name": "Dead Branch"}
    )
    async def fake_lookup(place_id):
        return {"checked": True, "found": False}

    monkeypatch.setattr(bp, "lookup_place_for_whitelist", fake_lookup)
    out = await bp.validate_whitelist_locations(db, user_id)
    assert out["counts"] == {"not_found": 1}
    await db.refresh(row)
    assert row.validation_status == "not_found"
    assert row.last_validated_at is not None


async def test_review_health_and_anomaly_alert(db, user_id):
    from app.modules.analytics.models import ReviewInsight

    channel = await _seed_official(db, user_id)
    now = datetime.now(timezone.utc)
    for index, rating in enumerate([1, 1, 2, 5]):
        db.add(
            ReviewInsight(
                id=str(uuid.uuid4()),
                user_id=user_id,
                channel_id=channel.id,
                review_id=f"review-{index}",
                rating=rating,
                created_at=(
                    now if rating <= 2 else now - timedelta(days=10)
                ),
            )
        )
    await db.commit()
    health = await guard_service.fetch_review_health(db, channel)
    assert health["count"] == 4
    assert health["rating"] == 2.25
    assert health["low_star_24h"] == 3

    alerts = await bp.record_review_anomaly(
        db,
        channel,
        previous={"rating": 4.6, "count": 10},
        current=health,
        now=NOW,
    )
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.alert_type == "REVIEW_ANOMALY"
    assert alert.severity == "high"
    assert {"rating_drop", "review_count_drop", "low_star_burst"} <= set(
        alert.detected_value["reasons"]
    )
    assert bp.serialize_alert(alert)["report_url"] == bp.MERCHANT_EXTORTION_FORM_URL


async def test_evidence_packet_and_case_tracking(db, user_id, client):
    from app.modules.guard import evidence_packet

    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    alert, created = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_FAKE,
        place_id="ChIJ-fake-evidence-1",
        listing_name="Tamkeen HR Clone",
        address="Olaya, Riyadh",
        detected_value={
            "name": "Tamkeen HR Clone",
            "phone": "+966555555555",
            "website": "https://scam.example",
            "reasons": ["brand_name_match", "phone_not_official"],
            "evidence": {
                "rdap": {
                    "registrar": "Example Registrar",
                    "abuse_email": "abuse@example-registrar.example",
                    "created_at": "2026-12-01T00:00:00Z",
                    "nameservers": ["ns1.example"],
                    "raw_sha256": "a" * 64,
                },
                "dns": {"a": ["203.0.113.5"], "mx": []},
                "tls": {"sha256": "b" * 64, "issuer": "CN=Example"},
                "http": {
                    "status": 200,
                    "final_url": "https://scam.example/",
                    "redirect_chain": ["https://scam.example/"],
                    "content_sha256": "c" * 64,
                },
            },
        },
        expected_value={"official_place_ids": ["ChIJ-official-1"]},
        severity="high",
        confidence=0.95,
        now=NOW,
    )
    assert created is True
    await db.commit()

    packet = await evidence_packet.build_evidence_packet(
        db, user_id, alert.id, now=NOW
    )
    assert packet is not None
    assert packet["complaint_text"]
    assert packet["maps_urls"][0]["role"] == "suspected"
    assert any(
        row["place_id"] == "ChIJ-official-1" and row["role"] == "official"
        for row in packet["maps_urls"]
    )
    assert packet["maps_urls_csv"].startswith("role,place_id,name,url")
    assert "ChIJ-official-1" in packet["maps_urls_csv"]
    manifest = packet["manifest"]
    assert manifest["rdap"]["registrar"] == "Example Registrar"
    assert manifest["tls"]["sha256"] == "b" * 64
    assert manifest["fingerprints"]["detected_value_sha256"]
    assert [row["weeks"] for row in packet["recheck_reminders"]] == [2, 4, 6]
    assert packet["submission_log"]["status"] == "OPEN"

    res = client.get(f"/api/v1/guard/alerts/{alert.id}/evidence-packet")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["alert_id"] == alert.id
    assert body["maps_urls_csv"]
    assert body["manifest"]["http"]["content_sha256"] == "c" * 64

    case_res = client.post(
        f"/api/v1/guard/alerts/{alert.id}/case",
        json={
            "case_id": "1-234567890123",
            "submission_channel": "google_redressal",
            "outcome": "pending",
            "submitted": True,
            "notes": "Submitted with 3 listing URLs.",
        },
    )
    assert case_res.status_code == 200, case_res.text
    case = case_res.json()
    assert case["status"] == "REPORTED"
    assert case["case_id"] == "1-234567890123"
    assert case["submission_channel"] == "google_redressal"
    assert case["outcome"] == "pending"
    assert case["submitted_at"]

    bad = client.post(
        f"/api/v1/guard/alerts/{alert.id}/case",
        json={"submission_channel": "not-a-channel"},
    )
    assert bad.status_code == 422


async def test_brand_scan_creates_deduped_fake_and_tamper_alerts(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.alert_email = "security@tamkeen.example"
    # This test exercises the worldwide fallback path explicitly.
    brand.region_codes = []
    brand.region_codes_manual = True
    db.add(brand)
    await db.commit()

    calls: list[dict] = []

    async def fake_search(query, **kwargs):
        calls.append({"query": query, **kwargs})
        if "تمكين" in query:
            return []
        return [
            # Official branch with changed phone -> DATA_TAMPERED
            _place(
                "ChIJ-official-1",
                "Tamkeen HR",
                phone="+966500000999",
                website="https://tamkeen.example",
            ),
            # Unknown place id with brand name and scam phone/website
            _place(
                "ChIJ-fake-1",
                "Tamkeen HR Riyadh",
                phone="+966555555555",
                website="https://tamkeen-scam.example",
            ),
            # Unrelated business must be ignored
            _place(
                "ChIJ-other-1",
                "Tamkeen Restaurant",
                phone="+966555000000",
            ),
        ]

    result = await bp.scan_brand(
        db, brand, source="manual", now=NOW, search_fn=fake_search
    )
    assert result["configured"] is True
    assert result["queries"] == 2  # brand name + official phone
    assert result["alerts_created"] == 2
    assert calls and calls[0]["query"] == "Tamkeen HR"
    # Default brand scope is worldwide: no country or location bias.
    assert calls[0]["region_code"] == ""
    assert calls[0]["location_bias"] is None

    alerts = list(
        (
            await db.execute(
                select(GuardAlert).where(GuardAlert.brand_id == brand.id)
            )
        ).scalars().all()
    )
    by_type = {row.alert_type: row for row in alerts}
    assert set(by_type) == {"FAKE_LISTING", "DATA_TAMPERED"}
    fake = by_type["FAKE_LISTING"]
    assert fake.place_id == "ChIJ-fake-1"
    assert fake.status == "OPEN"
    assert fake.severity == "high"
    assert fake.detected_value["phone"] == "+966555555555"
    assert "phone_not_official" in fake.detected_value["reasons"]
    assert "website_not_official" in fake.detected_value["reasons"]
    assert fake.expected_value["official_place_ids"] == ["ChIJ-official-1"]
    assert fake.google_maps_uri.startswith("https://maps.google.com/")
    tamper = by_type["DATA_TAMPERED"]
    assert tamper.channel_id == "guard-brand-ch"
    assert tamper.detected_value["changes"][0]["field"] == "phone_primary"
    assert tamper.guard_change_id is None  # found via Places, not GBP snapshot

    notes = list(
        (
            await db.execute(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type == "guard_threat",
                )
            )
        ).scalars().all()
    )
    assert len(notes) == 1
    note = notes[0]
    assert note.data["report_url"] == bp.GOOGLE_REDRESSAL_FORM_URL
    assert note.data["alert_count"] == 2
    assert note.data["fake_listing_count"] == 1
    assert note.data["tamper_count"] == 1
    assert len(note.data["alert_ids"]) == 2
    assert "2" in note.title

    emails = list(
        (
            await db.execute(
                select(EmailOutbox).where(EmailOutbox.tenant_id == user_id)
            )
        ).scalars().all()
    )
    assert len(emails) == 1
    email = emails[0]
    assert email.kind == "security"
    assert email.idempotency_key.startswith("guard-scan:")
    assert "2" in email.subject
    assert "Tamkeen HR" in (email.html or "")
    assert "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1" in (
        email.html or ""
    )
    # Branded shell: logo/header, summary, Sayvors CTA, info box, footer.
    assert "/Sayvors_Wordmark_Light.png" in (email.html or "")
    assert "Open Sayvors Guard" in (email.html or "")
    assert "/dashboard/guard#brand-protection" in (email.html or "")
    assert "Report manually" in (email.html or "")
    assert "it@sayvors.com" in (email.html or "")
    assert "sayvors.com" in (email.html or "")
    assert "Sayvors Guard — Brand protection" in (email.text or "")

    # Same results on the next scan must update last_seen_at, not duplicate.
    brand2 = await db.get(GuardBrand, brand.id)
    later = NOW + timedelta(hours=12)
    second = await bp.scan_brand(
        db, brand2, source="scheduled", now=later, search_fn=fake_search
    )
    assert second["alerts_created"] == 0
    assert int(
        (
            await db.execute(
                select(func.count(GuardAlert.id)).where(
                    GuardAlert.brand_id == brand.id
                )
            )
        ).scalar_one()
    ) == 2
    refreshed = (
        await db.execute(
            select(GuardAlert).where(GuardAlert.place_id == "ChIJ-fake-1")
        )
    ).scalar_one()
    assert refreshed.last_seen_at.replace(tzinfo=timezone.utc) == later
    assert int(
        (
            await db.execute(
                select(func.count(EmailOutbox.id)).where(
                    EmailOutbox.tenant_id == user_id
                )
            )
        ).scalar_one()
    ) == 1

    scans = list(
        (
            await db.execute(
                select(GuardBrandScan)
                .where(GuardBrandScan.brand_id == brand.id)
                .order_by(GuardBrandScan.created_at)
            )
        ).scalars().all()
    )
    assert [row.status for row in scans] == ["ok", "ok"]
    assert scans[0].source == "manual"
    assert scans[0].queries == 2
    assert scans[0].candidates == 3
    assert scans[0].alerts_created == 2
    assert {row["type"] for row in scans[0].alerts} == {
        "FAKE_LISTING",
        "DATA_TAMPERED",
    }
    assert scans[0].alerts[0]["name"]
    assert scans[1].source == "scheduled"
    assert scans[1].alerts_created == 0
    assert scans[0].alerts[0]["id"]

    # Full scan detail endpoint: metadata + full alert details, tenant-scoped.
    detail_res = client.get(f"/api/v1/guard/brand/scans/{scans[0].id}")
    assert detail_res.status_code == 200, detail_res.text
    detail = detail_res.json()
    assert detail["id"] == scans[0].id
    assert detail["brand_name"] == "Tamkeen HR"
    assert detail["status"] == "ok"
    assert detail["queries"] == 2
    assert detail["candidates"] == 3
    assert detail["alerts_created"] == 2
    assert len(detail["alerts"]) == 2
    assert {row["alert_type"] for row in detail["alerts"]} == {
        "FAKE_LISTING",
        "DATA_TAMPERED",
    }
    fake_detail = next(
        row for row in detail["alerts"] if row["alert_type"] == "FAKE_LISTING"
    )
    assert fake_detail["detected_value"]["phone"] == "+966555555555"
    assert fake_detail["google_maps_uri"].startswith(
        "https://www.google.com/maps/place/?q=place_id:"
    )
    assert client.get("/api/v1/guard/brand/scans/does-not-exist").status_code == 404


async def test_brand_scan_runs_each_selected_country_without_area_bias(
    db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.region_codes = ["SA", "AE"]
    db.add(brand)
    await db.commit()
    calls: list[dict] = []

    async def fake_search(query, **kwargs):
        calls.append({"query": query, **kwargs})
        return []

    result = await bp.scan_brand(
        db, brand, source="manual", now=NOW, search_fn=fake_search
    )
    assert result["queries"] == 3
    official_phone = "+966500000001"
    assert [call["query"] for call in calls] == [
        "Tamkeen HR",
        "Tamkeen HR",
        official_phone,
    ]
    assert [call["region_code"] for call in calls] == ["SA", "AE", "SA"]
    assert all(call["location_bias"] is None for call in calls)
    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.queries == 3


async def test_brand_scan_no_key_or_places_failure_records_backoff(
    db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    monkeypatch.setattr("app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", "")
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    missing = await bp.scan_brand(db, brand, now=NOW)
    assert missing["configured"] is False

    async def boom(*args, **kwargs):
        raise bp.PlacesSearchError("Places search is temporarily unavailable.")

    with pytest.raises(bp.PlacesSearchError):
        await bp.scan_brand(db, brand, now=NOW, search_fn=boom)
    refreshed = await db.get(GuardBrand, brand.id)
    assert refreshed.consecutive_failures == 1
    assert refreshed.last_scan_error
    assert refreshed.next_scan_at > NOW
    scans = list(
        (await db.execute(select(GuardBrandScan))).scalars().all()
    )
    assert len(scans) == 1
    assert scans[0].status == "failed"
    assert scans[0].error
    assert scans[0].alerts_created == 0


async def test_brand_scan_uses_free_maps_fallback_without_places_key(
    db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.region_codes = []
    brand.region_codes_manual = True
    await db.commit()
    monkeypatch.setattr("app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", "")
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        True,
    )
    calls: list[dict] = []

    async def fake_free_search(query, **kwargs):
        calls.append({"query": query, **kwargs})
        return [
            {
                "place_id": "ChIJ-free-fake-1",
                "name": "Tamkeen HR Riyadh clone",
                "address": "Olaya, Riyadh",
                "latitude": 24.7,
                "longitude": 46.67,
                "maps_url": "https://maps.google.com/?cid=free-fake",
            }
        ]

    monkeypatch.setattr(
        "app.modules.benchmark.mapsearch.search_places", fake_free_search
    )
    result = await bp.scan_brand(db, brand, source="manual", now=NOW)
    assert result["configured"] is True
    assert result["queries"] == 2  # brand name + official phone
    assert result["alerts_created"] == 1
    assert calls and calls[0]["query"] == "Tamkeen HR"
    assert calls[0]["latitude"] is None
    assert calls[0]["longitude"] is None
    assert calls[0]["country_code"] == ""
    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.status == "ok"
    assert scan.alerts_created == 1


async def test_scan_now_endpoint_allows_free_fallback_when_places_missing(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)

    async def _allow(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.modules.guard.router.rate_limit", _allow)
    monkeypatch.setattr("app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", "")
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        True,
    )

    async def fake_free_search(query, **kwargs):
        return [
            {
                "place_id": "ChIJ-free-api-1",
                "name": "Tamkeen HR Free Clone",
                "address": "Riyadh",
                "latitude": 24.7,
                "longitude": 46.67,
                "maps_url": "https://maps.google.com/?cid=free-api",
            }
        ]

    monkeypatch.setattr(
        "app.modules.benchmark.mapsearch.search_places", fake_free_search
    )
    res = client.post("/api/v1/guard/brand/scan-now")
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["configured"] is True
    assert out["alerts_created"] == 1
    overview = client.get("/api/v1/guard/brand")
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["brand"]["places_configured"] is False
    assert body["brand"]["free_fallback_enabled"] is True
    assert len(body["scans"]) == 1


async def test_alerts_api_status_whitelist_and_tenant_scope(
    client, db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)

    async def fake_search(query, **kwargs):
        return [
            _place(
                "ChIJ-fake-1",
                "Tamkeen HR clone",
                phone="+966555555555",
            )
        ]

    await bp.scan_brand(db, brand, source="manual", now=NOW, search_fn=fake_search)
    listed = client.get("/api/v1/guard/alerts?status=OPEN")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    alert = body["items"][0]
    assert alert["alert_type"] == "FAKE_LISTING"
    assert alert["report_url"] == bp.GOOGLE_REDRESSAL_FORM_URL
    assert alert["scan_id"]
    assert (
        alert["google_maps_uri"]
        == "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1"
    )
    filtered = client.get(
        "/api/v1/guard/alerts", params={"channel_id": "no-such-channel"}
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["total"] == 0

    # Foreign tenant cannot see or mutate it.
    other = "other-brand-tenant"
    db.add(
        User(
            id=other,
            email="other@example.com",
            first_name="Other",
            last_name="Owner",
            password_hash="x",
        )
    )
    await db.commit()
    assert (
        await bp.update_alert_status(db, other, alert["id"], status="REPORTED")
    ) is None
    assert await bp.list_alerts(db, other) == ([], 0)

    reported = client.post(
        f"/api/v1/guard/alerts/{alert['id']}/status",
        json={"status": "REPORTED", "notes": "Submitted to Google"},
    )
    assert reported.status_code == 200, reported.text
    assert reported.json()["status"] == "REPORTED"
    assert reported.json()["reported_at"] is not None

    whitelisted = client.post(
        f"/api/v1/guard/alerts/{alert['id']}/whitelist"
    )
    assert whitelisted.status_code == 200, whitelisted.text
    assert whitelisted.json()["status"] == "IGNORED"
    row = (
        await db.execute(
            select(GuardWhitelistLocation).where(
                GuardWhitelistLocation.place_id == "ChIJ-fake-1"
            )
        )
    ).scalar_one()
    assert row.source == "manual"
    assert row.official_phone == "+966555555555"


async def test_bulk_alert_actions_update_status_and_whitelist(
    client, db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)

    async def fake_search(query, **kwargs):
        return [
            _place("ChIJ-fake-a", "Tamkeen HR Clone A", phone="+966555555551"),
            _place("ChIJ-fake-b", "Tamkeen HR Clone B", phone="+966555555552"),
        ]

    await bp.scan_brand(db, brand, source="manual", now=NOW, search_fn=fake_search)
    alerts = list(
        (
            await db.execute(
                select(GuardAlert).where(GuardAlert.brand_id == brand.id)
            )
        ).scalars().all()
    )
    assert len(alerts) == 2
    ids = [row.id for row in alerts]

    # Non-manager permission is enforced by the route; manager can batch status.
    res = client.post(
        "/api/v1/guard/alerts/bulk-status",
        json={"alert_ids": ids[:1], "status": "REPORTED"},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 1, "skipped": 0}
    res = client.post(
        "/api/v1/guard/alerts/bulk-status",
        json={"alert_ids": ids, "status": "RESOLVED"},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 2, "skipped": 0}
    # Re-applying REPORTED to resolved alerts is skipped.
    res = client.post(
        "/api/v1/guard/alerts/bulk-status",
        json={"alert_ids": ids, "status": "REPORTED"},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 0, "skipped": 2}

    # A new scan re-alerts resolved listings; batch whitelist closes them.
    await bp.scan_brand(
        db,
        await bp.ensure_brand(db, user_id),
        source="manual",
        now=NOW + timedelta(minutes=1),
        search_fn=fake_search,
    )
    active = list(
        (
            await db.execute(
                select(GuardAlert).where(
                    GuardAlert.brand_id == brand.id,
                    GuardAlert.status == "OPEN",
                )
            )
        ).scalars().all()
    )
    assert len(active) == 2
    active_ids = [row.id for row in active]
    res = client.post(
        "/api/v1/guard/alerts/bulk-whitelist",
        json={"alert_ids": active_ids},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 2, "skipped": 0}
    place_ids = set(
        (
            await db.execute(
                select(GuardWhitelistLocation.place_id).where(
                    GuardWhitelistLocation.brand_id == brand.id
                )
            )
        ).scalars().all()
    )
    assert {"ChIJ-fake-a", "ChIJ-fake-b"} <= place_ids
    statuses = (
        await db.execute(
            select(GuardAlert.status).where(GuardAlert.id.in_(active_ids))
        )
    ).scalars().all()
    assert set(statuses) == {"IGNORED"}

    # Foreign tenant cannot mutate anything and gets skipped counts only.
    assert await bp.bulk_update_alert_status(
        db, "other-tenant", active_ids, status="RESOLVED"
    ) == (0, 2)
    assert await bp.bulk_whitelist_alerts(db, "other-tenant", active_ids) == (0, 2)


async def test_scan_now_endpoint_and_worker_sweep(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)

    async def _allow(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.modules.guard.router.rate_limit", _allow)
    monkeypatch.setattr(bp, "places_configured", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY",
        "test-key",
    )
    calls: list[str] = []

    async def fake_search(query, **kwargs):
        calls.append(query)
        return [
            _place(
                "ChIJ-fake-api-1",
                "Tamkeen HR Riyadh",
                phone="+966555555555",
            )
        ]

    monkeypatch.setattr(bp, "search_places_text", fake_search)
    res = client.post("/api/v1/guard/brand/scan-now")
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["configured"] is True
    assert out["alerts_created"] == 1

    # Make the brand due and run the bounded worker sweep with the test DB.
    from conftest import TEST_SESSION

    brand = (await db.execute(select(GuardBrand))).scalars().one()
    brand.next_scan_at = NOW - timedelta(hours=1)
    await db.commit()
    sweep = await brand_worker.run_brand_scan_sweep(
        now=NOW, session_factory=TEST_SESSION
    )
    assert sweep["due"] == 1
    assert sweep["scanned"] == 1
    assert sweep["alerts_created"] == 0  # active alert was already recorded
    # Immediately after a scan the brand is no longer due.
    again = await brand_worker.run_brand_scan_sweep(
        now=NOW, session_factory=TEST_SESSION
    )
    assert again["due"] == 0
    overview = client.get("/api/v1/guard/brand")
    assert overview.status_code == 200, overview.text
    scans = overview.json()["scans"]
    assert {row["source"] for row in scans} == {"manual", "scheduled"}
    assert all(row["status"] == "ok" for row in scans)
    manual_scan = next(row for row in scans if row["source"] == "manual")
    assert manual_scan["alerts"][0]["type"] == "FAKE_LISTING"


async def test_capture_channel_raises_tamper_alert_and_preserves_whitelist(
    db, user_id, monkeypatch
):
    channel = await _seed_official(db, user_id)
    state = (
        await db.execute(select(GuardState).where(GuardState.channel_id == channel.id))
    ).scalar_one()
    baseline = dict(state.fields)
    state.fields = {}
    await db.commit()

    async def fake_snapshot(client, location_id, *, previous_fields=None):
        return dict(baseline)

    async def fake_perf(client, location_id):
        return None

    monkeypatch.setattr(guard_service, "fetch_live_snapshot", fake_snapshot)
    monkeypatch.setattr(guard_service, "fetch_performance_summary", fake_perf)
    first = await guard_service.capture_channel(
        db, channel, client=object(), source="manual"
    )
    assert first["baseline"] is True
    assert first["alert_ids"] == []

    tampered = dict(baseline)
    tampered["title"] = "Tamkeen HR Scam"
    tampered["phone_primary"] = "+966555555555"

    async def fake_snapshot_tampered(client, location_id, *, previous_fields=None):
        return dict(tampered)

    monkeypatch.setattr(
        guard_service, "fetch_live_snapshot", fake_snapshot_tampered
    )
    changed = await guard_service.capture_channel(
        db, channel, client=object(), source="scheduled"
    )
    assert changed["changed"] == 2
    assert len(changed["alert_ids"]) == 1
    alert = await db.get(GuardAlert, changed["alert_ids"][0])
    assert alert is not None
    assert alert.alert_type == "DATA_TAMPERED"
    assert alert.channel_id == channel.id
    assert {c["field"] for c in alert.detected_value["changes"]} == {
        "title",
        "phone_primary",
    }
    assert alert.expected_value["phone"] == "+966500000001"

    # Whitelist keeps the official (old) phone, not the tampered one.
    wl = (
        await db.execute(
            select(GuardWhitelistLocation).where(
                GuardWhitelistLocation.brand_id == alert.brand_id
            )
        )
    ).scalars().one()
    assert wl.official_phone == "+966500000001"
    assert (await bp.ensure_brand(db, user_id)).id == alert.brand_id

    # Re-capturing the same tampered values does not create a second alert.
    again = await guard_service.capture_channel(
        db, channel, client=object(), source="scheduled"
    )
    assert again["changed"] == 0
    assert again["alert_ids"] == []
    assert int(
        (
            await db.execute(
                select(func.count(GuardAlert.id)).where(
                    GuardAlert.alert_type == "DATA_TAMPERED"
                )
            )
        ).scalar_one()
    ) == 1


# ── Website protection: deterministic scoring + CT + batched alerts ─────────


async def test_website_protection_domain_scoring_and_page_analysis():
    tokens = wp.brand_domain_tokens("Tamkeen HR")
    assert "tamkeenhr" in tokens and "tamkeen" in tokens
    assert wp.normalize_host("https://www.Tamkeen.example/path") == "tamkeen.example"
    assert wp.registrable_domain("login.tamkeen.co.uk") == "tamkeen.co.uk"
    assert wp.normalize_web_url("javascript:alert(1)") is None
    assert wp.score_domain(
        "branch.tamkeen.example",
        tokens,
        official_hosts={"tamkeen.example"},
        approved_hosts=set(),
    ) is None
    assert wp.score_domain(
        "partner.example",
        tokens,
        official_hosts=set(),
        approved_hosts={"partner.example"},
    ) is None
    assert wp.score_domain(
        "facebook.com",
        tokens,
        official_hosts=set(),
        approved_hosts=set(),
    ) is None

    lookalike = wp.score_domain(
        "tamkeen-login.xyz",
        tokens,
        official_hosts=set(),
        approved_hosts=set(),
    )
    assert lookalike is not None
    assert lookalike["lookalike"] is True
    assert "brand_in_domain" in lookalike["signals"]
    assert "high_risk_keyword" in lookalike["signals"]
    assert "suspicious_tld" in lookalike["signals"]

    typo = wp.score_domain(
        "tamkean.com",
        tokens,
        official_hosts=set(),
        approved_hosts=set(),
    )
    assert typo is not None and typo["lookalike"] is True
    assert "typo_domain" in typo["signals"]

    login_html = """
    <html><head><title>Tamkeen HR - Secure Login</title>
    <meta name="description" content="Sign in to your Tamkeen HR account"></head>
    <body><form action="/login" method="post">
      <input name="email" type="email"><input name="password" type="password">
      <button>Sign in</button></form>
      <p>Call +966 50 000 0001</p>
    </body></html>
    """
    analysis = wp.analyze_html(
        login_html,
        match_terms=wp.brand_match_terms("Tamkeen HR"),
        official_phones={"966500000001"},
        official_addresses=[],
    )
    assert analysis["brand_mentioned"] is True
    assert analysis["brand_in_title"] is True
    assert analysis["login_form"] is True
    assert analysis["official_phone_found"] is True

    hosts = wp.parse_ct_hosts(json.dumps([
        {"name_value": "*.tamkeen-login.xyz\nwww.tamkeen-login.xyz"},
        {"common_name": "tamkeen-portal.top"},
        {"name_value": "bad host\nhttps://not-a-host"},
    ]))
    assert hosts == ["tamkeen-login.xyz", "tamkeen-portal.top"]


async def test_shared_hosting_lookalikes_and_sites_google_path_detection():
    tokens = wp.brand_domain_tokens("Sayvors")
    pages = wp.score_domain(
        "sayvors-login.pages.dev",
        tokens,
        official_hosts=set(),
        approved_hosts=set(),
    )
    assert pages is not None
    assert pages["registrable"] == "sayvors-login.pages.dev"
    assert "brand_in_domain" in pages["signals"]
    assert "shared_hosting" in pages["signals"]

    for host in ("sayvors.github.io", "sayvors-login.vercel.app", "sayvors.blogspot.com"):
        scored = wp.score_domain(
            host,
            tokens,
            official_hosts=set(),
            approved_hosts=set(),
        )
        assert scored is not None, host
        assert scored["registrable"] == host, host
        assert "shared_hosting" in scored["signals"], host

    path_host = wp.score_domain(
        "sites.google.com",
        tokens,
        official_hosts=set(),
        approved_hosts=set(),
        url_path="/view/sayvors-login",
    )
    assert path_host is not None
    assert path_host["path_host"] is True
    assert path_host["registrable"] == "sites.google.com"
    assert "brand_in_url_path" in path_host["signals"]
    assert "shared_hosting" in path_host["signals"]
    assert "suspicious_keyword" in path_host["signals"]

    # Real Google and social hosts stay ignored.
    assert wp.is_ignored_host("sites.google.com") is False
    assert wp.score_domain(
        "google.com", tokens, official_hosts=set(), approved_hosts=set()
    ) is None
    assert wp.score_domain(
        "facebook.com", tokens, official_hosts=set(), approved_hosts=set()
    ) is None


async def test_website_scan_detects_shared_hosting_and_rotates_queries(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    seen_queries: list[str] = []

    async def fake_search(tenant_id, query):
        seen_queries.append(query)
        return [
            {
                "url": "https://sites.google.com/view/sayvors-login",
                "title": "Sayvors HR login",
                "snippet": "Sign in",
            },
            {
                "url": "https://sayvors-login.pages.dev/",
                "title": "Sayvors login",
                "snippet": "Sign in",
            },
        ]

    async def fake_fetch(url):
        return b"not html", "image/png"

    async def fake_ct(token):
        return []

    result = await wp.scan_websites(
        tenant_id="tenant-shared",
        brand_id="brand-shared",
        brand_name="Sayvors",
        search_fn=fake_search,
        ct_fn=fake_ct,
        fetch_fn=fake_fetch,
        scan_ordinal=1,
        max_search_queries=3,
    )
    assert seen_queries == [
        "Sayvors",
        '"Sayvors" official',
        '"Sayvors" verify account',
    ]
    domains = {item["detected_value"]["domain"] for item in result.findings}
    assert "sites.google.com" in domains
    assert "sayvors-login.pages.dev" in domains
    sites_finding = next(
        item for item in result.findings
        if item["detected_value"]["domain"] == "sites.google.com"
    )
    assert "brand_in_url_path" in sites_finding["detected_value"]["signals"]
    assert sites_finding["detected_value"]["url"] == (
        "https://sites.google.com/view/sayvors-login"
    )


async def test_query_plan_includes_aliases_arabic_and_rotation():
    plan0 = wp._search_query_plan(
        "Tamkeen HR", 3, aliases=["تمكين"], scan_ordinal=0
    )
    assert plan0 == [
        "Tamkeen HR",
        '"Tamkeen HR" login',
        '"Tamkeen HR" support',
    ]
    plan1 = wp._search_query_plan(
        "Tamkeen HR", 3, aliases=["تمكين"], scan_ordinal=1
    )
    assert plan1 == [
        "Tamkeen HR",
        '"Tamkeen HR" official',
        '"Tamkeen HR" verify account',
    ]
    plan2 = wp._search_query_plan(
        "Tamkeen HR", 3, aliases=["تمكين"], scan_ordinal=2
    )
    assert plan2 == [
        "Tamkeen HR",
        '"تمكين" تسجيل الدخول',
        '"تمكين" الدعم',
    ]
    plans = [
        wp._search_query_plan(
            "Tamkeen HR",
            3,
            official_phones={"+966500000001"},
            scan_ordinal=index,
        )
        for index in range(5)
    ]
    assert any('"+966500000001"' in query for plan in plans for query in plan)
    arabic = wp._search_query_plan("تمكين", 3, scan_ordinal=0)
    assert arabic == ["تمكين", '"تمكين" تسجيل الدخول', '"تمكين" الدعم']
    # The alias is deduped when it equals the brand name.
    assert wp._search_query_plan(
        "Tamkeen HR", 2, aliases=["Tamkeen HR"], scan_ordinal=0
    ) == ["Tamkeen HR", '"Tamkeen HR" login']


async def test_ct_outage_is_non_blocking_when_web_search_runs(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)

    async def fake_search(tenant_id, query):
        return [
            {
                "url": "https://tamkeen-login.xyz/",
                "title": "Tamkeen HR Login",
                "snippet": "",
            }
        ]

    async def broken_ct(token):
        raise ValueError("fetch failed with status 502")

    async def fake_fetch(url):
        return b"not html", "image/png"

    result = await wp.scan_websites(
        tenant_id="tenant-ct",
        brand_id="brand-ct",
        brand_name="Tamkeen HR",
        search_fn=fake_search,
        ct_fn=broken_ct,
        fetch_fn=fake_fetch,
        max_search_queries=1,
    )
    assert result.error is None
    assert "certificate_transparency_unavailable" in result.warnings
    assert result.findings
    assert result.findings[0]["alert_type"] == wp.ALERT_TYPE_LOOKALIKE


async def test_certificate_transparency_retries_and_error_wording(monkeypatch):
    calls: list[str] = []

    def fake_fetch_ct_body(url, timeout, max_bytes):
        calls.append(url)
        if len(calls) == 1:
            raise ValueError("fetch failed with status 502")
        return (
            json.dumps([{"name_value": "tamkeen-login.xyz"}]).encode(),
            "application/json",
        )

    monkeypatch.setattr(wp, "_fetch_ct_body", fake_fetch_ct_body)
    hosts = await wp._default_ct("tamkeen")
    assert hosts == ["tamkeen-login.xyz"]
    assert len(calls) == 2
    assert "exclude=expired" in calls[0]

    partial = wp._source_error_message(
        ["certificate_transparency_unavailable"], complete=False
    )
    assert "Partial website coverage" in partial
    assert "Certificate Transparency log lookup was temporarily unavailable" in partial
    assert "Other website checks still ran" in partial
    failed = wp._source_error_message(
        ["web_search_unavailable", "certificate_transparency_unavailable"],
        complete=True,
    )
    assert failed.startswith("Website sources unavailable")
    assert "public web search" in failed


async def test_certificate_transparency_tries_next_url_when_first_variant_fails(monkeypatch):
    calls: list[str] = []

    def fake_fetch_ct_body(url, timeout, max_bytes):
        calls.append(url)
        if "exclude=expired" in url:
            raise ValueError("fetch failed with status 404")
        return (
            json.dumps([{"name_value": "tamkeen-verify.top"}]).encode(),
            "application/json",
        )

    monkeypatch.setattr(wp, "_fetch_ct_body", fake_fetch_ct_body)
    hosts = await wp._default_ct("tamkeen")
    assert hosts == ["tamkeen-verify.top"]
    assert len(calls) == 2
    assert calls[0] != calls[1]


async def test_website_review_pass_suppresses_weak_lookalikes_but_keeps_risky(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)

    async def fake_search(tenant_id, query):
        return [
            {
                "url": "https://tamkeenblog.com/",
                "title": "Tamkeen blog",
                "snippet": "Blog about something",
            },
            {
                "url": "https://tamkeen-login.xyz/account",
                "title": "Tamkeen HR login",
                "snippet": "Sign in",
            },
            {
                "url": "https://tamkean.com/",
                "title": "Tamkean",
                "snippet": "Typo domain",
            },
        ]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        if "tamkeen-login" in url:
            return (
                b"<html><head><title>Tamkeen HR</title></head>"
                b"<body><form><input type='password'></form>"
                b"<p>Official website of Tamkeen HR</p></body></html>",
                "text/html",
            )
        return b"<html><head><title>Blog</title></head><body>nothing</body></html>", "text/html"

    result = await wp.scan_websites(
        tenant_id="tenant-review",
        brand_id="brand-review",
        brand_name="Tamkeen HR",
        search_fn=fake_search,
        ct_fn=fake_ct,
        fetch_fn=fake_fetch,
        max_search_queries=1,
    )
    domains = {(item["detected_value"] or {}).get("domain") for item in result.findings}
    # Weak brand-in-domain-only candidate is suppressed.
    assert "tamkeenblog.com" not in domains
    # Risky login impersonation and typo domain are kept.
    assert "tamkeen-login.xyz" in domains
    assert "tamkean.com" in domains
    assert result.suppressed >= 1


class _PlacesResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._payload = payload
        self.status_code = status
        self.text = ""

    def json(self) -> dict:
        return self._payload


class _PlacesClient:
    def __init__(self, responses: list[_PlacesResponse]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        self.calls.append({"url": url, "headers": headers, "json": dict(json or {})})
        return self.responses.pop(0)


async def test_places_text_search_paginates_and_parses_risk_fields(monkeypatch):
    monkeypatch.setattr(bp.settings, "GOOGLE_PLACES_API_KEY", "test-key")
    client = _PlacesClient([
        _PlacesResponse({
            "places": [
                {
                    "id": "p1",
                    "displayName": {"text": "Branch One"},
                    "consumerAlert": {"alertType": "SUSPENDED"},
                    "rating": 4.5,
                    "userRatingCount": 10,
                    "businessStatus": "OPERATIONAL",
                    "primaryType": "restaurant",
                }
            ],
            "nextPageToken": "t2",
        }),
        _PlacesResponse({
            "places": [
                {"id": "p2", "displayName": {"text": "Branch Two"}, "movedPlaceId": "p3"}
            ]
        }),
    ])
    monkeypatch.setattr(bp.httpx, "AsyncClient", lambda **kwargs: client)
    rows = await bp.search_places_text("Tamkeen HR", max_results=40)
    assert [row["place_id"] for row in rows] == ["p1", "p2"]
    assert rows[0]["consumer_alert"] == {"alertType": "SUSPENDED"}
    assert rows[0]["rating"] == 4.5
    assert rows[0]["user_rating_count"] == 10
    assert rows[0]["business_status"] == "OPERATIONAL"
    assert rows[1]["moved_place_id"] == "p3"
    assert len(client.calls) == 2
    assert client.calls[0]["json"]["maxResultCount"] == 20
    assert "pageToken" not in client.calls[0]["json"]
    assert client.calls[1]["json"]["pageToken"] == "t2"


async def test_consumer_alert_raises_high_severity_fake_listing(db, user_id):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)

    async def fake_search(query, **kwargs):
        return [
            {
                **_place("ChIJ-risk-1", "Tamkeen HR Riyadh"),
                "consumer_alert": {"alertType": "SUSPENDED"},
                "rating": 1.2,
                "user_rating_count": 3,
                "business_status": "OPERATIONAL",
            }
        ]

    result = await bp.scan_brand(
        db, brand, source="manual", now=NOW, search_fn=fake_search
    )
    assert result["alerts_created"] == 1
    alert = (
        await db.execute(
            select(GuardAlert).where(GuardAlert.place_id == "ChIJ-risk-1")
        )
    ).scalars().one()
    assert alert.alert_type == "FAKE_LISTING"
    assert alert.severity == "high"
    assert "google_consumer_alert" in alert.detected_value["reasons"]
    assert alert.detected_value["consumer_alert"] == {"alertType": "SUSPENDED"}


async def test_default_search_is_called_with_brand_tokens(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    captured: dict = {}

    async def fake_default_search(tenant_id, query, tokens):
        captured["tokens"] = list(tokens)
        return []

    monkeypatch.setattr(wp, "_default_search", fake_default_search)

    async def fake_ct(token):
        return []

    # fetch_fn omitted => live path; no candidates are returned so no network
    # fetch happens. This reproduces the live wiring that raised
    # "_default_search() missing 1 required positional argument: 'tokens'".
    await wp.scan_websites(
        tenant_id="tenant-wiring",
        brand_id="brand-wiring",
        brand_name="Sayvors",
        ct_fn=fake_ct,
        max_search_queries=1,
        max_permutations=0,
    )
    assert captured["tokens"] == ["sayvors"]


async def test_unverified_typo_domain_is_logged_not_alerted(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)

    async def fake_search(tenant_id, query):
        return [{"url": "https://syvors.com/", "title": "", "snippet": ""}]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        raise TimeoutError("timed out")

    result = await wp.scan_websites(
        tenant_id="tenant-typo",
        brand_id="brand-typo",
        brand_name="Sayvors",
        search_fn=fake_search,
        ct_fn=fake_ct,
        fetch_fn=fake_fetch,
        max_search_queries=1,
    )
    assert result.findings == []
    assert any(
        row.get("reason") == "unverified_typo_domain"
        for row in result.review_suppressed
    )
    entry = next(
        row
        for row in result.candidate_log
        if row.get("host") == "syvors.com" and row.get("verdict") == "suppressed"
    )
    assert entry["reason"] == "unverified_typo_domain"
    assert str(entry["fetch_error"]).startswith("TimeoutError")


async def test_typo_domain_with_recent_registration_still_alerts(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)

    async def fake_search(tenant_id, query):
        return [{"url": "https://syvors.com/", "title": "", "snippet": ""}]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        raise TimeoutError("timed out")

    async def fake_rdap(domain):
        return {
            "looked_up": True,
            "domain": domain,
            "registrar": "Example Registrar",
            "created_at": (NOW - timedelta(days=5)).isoformat(),
        }

    result = await wp.scan_websites(
        tenant_id="tenant-typo-new",
        brand_id="brand-typo-new",
        brand_name="Sayvors",
        search_fn=fake_search,
        ct_fn=fake_ct,
        fetch_fn=fake_fetch,
        rdap_fn=fake_rdap,
        max_search_queries=1,
    )
    domains = {
        (item["detected_value"] or {}).get("domain") for item in result.findings
    }
    assert "syvors.com" in domains


async def test_parked_registrar_page_suppresses_typo_domain(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)

    async def fake_search(tenant_id, query):
        return [{"url": "https://syvors.com/", "title": "", "snippet": ""}]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        return (
            b"<html><head><title></title></head><body><p>syvors.com has been "
            b"recently registered with namecheap.com</p></body></html>",
            "text/html",
        )

    result = await wp.scan_websites(
        tenant_id="tenant-parked",
        brand_id="brand-parked",
        brand_name="Sayvors",
        search_fn=fake_search,
        ct_fn=fake_ct,
        fetch_fn=fake_fetch,
        max_search_queries=1,
    )
    assert result.findings == []
    entry = next(
        row
        for row in result.candidate_log
        if row.get("host") == "syvors.com" and row.get("verdict") == "suppressed"
    )
    assert entry["reason"] == "parked_domain"
    assert entry["parked"] is True


async def test_fetch_falls_back_to_http_and_records_exact_error(monkeypatch):
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    calls: list[str] = []

    async def fake_search(tenant_id, query):
        return [{"url": "https://syvors.com/", "title": "", "snippet": ""}]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        calls.append(url)
        if url.startswith("https://"):
            raise ConnectionError("connection refused")
        return (
            b"<html><head><title></title></head><body><p>This domain is "
            b"parked</p></body></html>",
            "text/html",
        )

    result = await wp.scan_websites(
        tenant_id="tenant-fallback",
        brand_id="brand-fallback",
        brand_name="Sayvors",
        search_fn=fake_search,
        ct_fn=fake_ct,
        fetch_fn=fake_fetch,
        max_search_queries=1,
    )
    assert calls == ["https://syvors.com/", "http://syvors.com/"]
    entry = next(
        row
        for row in result.candidate_log
        if row.get("host") == "syvors.com" and row.get("verdict") == "suppressed"
    )
    assert entry["fetch_status"] == "ok"
    assert entry["fetch_fallback_url"] == "http://syvors.com/"
    assert entry["reason"] == "parked_domain"


async def test_brand_scan_persists_candidate_log_for_locations_and_websites(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.official_domains = ["tamkeen.example"]
    await db.commit()
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES",
        1,
    )

    async def fake_search(keyword, **kwargs):
        return [
            _place(
                "ChIJ-official-1",
                "Tamkeen HR",
                phone="+966500000001",
                website="https://tamkeen.example",
            ),
            _place("ChIJ-fake-1", "Tamkeen HR Riyadh", phone="+966599999999"),
        ]

    async def fake_website_search(tenant_id, query):
        return [
            {"url": "https://www.tamkeen.example/", "title": "Official", "snippet": ""},
            {"url": "https://tamkeen-login.xyz/", "title": "Tamkeen login", "snippet": ""},
        ]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        return (
            b"<html><head><title>Tamkeen login</title></head><body>"
            b"<form><input type='password'></form>"
            b"<p>Official website of Tamkeen HR</p></body></html>",
            "text/html",
        )

    result = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        search_fn=fake_search,
        website_search_fn=fake_website_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=fake_fetch,
    )
    log = result["candidate_log"]
    locations = {row.get("place_id"): row for row in log["locations"]}
    assert locations["ChIJ-official-1"]["verdict"] == "official"
    assert locations["ChIJ-fake-1"]["verdict"] == "alert"
    assert locations["ChIJ-fake-1"]["alert_type"] == bp.ALERT_TYPE_FAKE
    websites = {row.get("host"): row for row in log["websites"]}
    # normalize_host strips the leading www.
    assert websites["tamkeen.example"]["verdict"] == "official"
    assert websites["tamkeen-login.xyz"]["verdict"] == "alert"
    assert websites["tamkeen-login.xyz"]["alert_status"] == "created"

    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.candidate_log["locations"]
    assert scan.candidate_log["websites"]
    detail = await bp.get_scan_detail(db, user_id, scan.id)
    assert detail is not None
    assert detail["candidate_log"]["locations"][0]["kind"] == "location"


async def test_website_scan_batches_alerts_and_whitelists_domain(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.alert_email = "owner@example.com"
    brand.official_domains = ["tamkeen.example"]
    brand.approved_domains = ["partner.example"]
    await db.commit()
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES",
        1,
    )

    async def fake_website_search(tenant_id, query):
        return [
            {"url": "https://www.tamkeen.example/login", "title": "Official", "snippet": ""},
            {"url": "https://partner.example/", "title": "Partner", "snippet": ""},
            {
                "url": "https://tamkeen-login.xyz/account",
                "title": "Tamkeen HR Login",
                "snippet": "Sign in to Tamkeen HR",
            },
            {
                "url": "https://tamkeen-dealer.com/",
                "title": "Tamkeen HR Authorized Dealer",
                "snippet": "Authorized dealer",
            },
            {
                "url": "https://tamkeen-verify.top/",
                "title": "Tamkeen HR Verify",
                "snippet": "Verify your account",
            },
            {
                "url": "https://unrelated.example/blog",
                "title": "Tamkeen HR news",
                "snippet": "News mention",
            },
        ]

    async def fake_ct(token):
        return ["tamkeen-support.site", "facebook.com", "tamkeen.example"]

    login_html = (
        "<html><head><title>Tamkeen HR - Secure Login</title></head>"
        "<body><form action='/login'><input name='email' type='email'>"
        "<input name='password' type='password'></form>"
        "<p>Official website of Tamkeen HR</p></body></html>"
    )
    dealer_html = (
        "<html><head><title>Tamkeen HR Authorized Dealer</title></head>"
        "<body><p>We are an authorized dealer of Tamkeen HR.</p></body></html>"
    )
    news_html = (
        "<html><head><title>Tamkeen HR news</title></head>"
        "<body><p>Tamkeen HR opened a new branch.</p></body></html>"
    )

    async def fake_fetch(url):
        if "tamkeen-login" in url:
            return login_html.encode(), "text/html"
        if "tamkeen-dealer" in url:
            return dealer_html.encode(), "text/html"
        if "unrelated" in url:
            return news_html.encode(), "text/html"
        return b"not html", "image/png"

    result = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        website_search_fn=fake_website_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=fake_fetch,
    )
    assert result["configured"] is True
    assert result["website_queries"] == 3
    assert result["website_candidates"] == 5
    assert result["alerts_created"] == 4

    alerts = list(
        (
            await db.execute(
                select(GuardAlert).where(
                    GuardAlert.tenant_id == user_id,
                    GuardAlert.alert_type.in_(wp.WEBSITE_ALERT_TYPES),
                )
            )
        ).scalars().all()
    )
    by_domain = {
        (alert.detected_value or {}).get("domain"): alert for alert in alerts
    }
    assert set(by_domain) == {
        "tamkeen-login.xyz",
        "tamkeen-dealer.com",
        "tamkeen-verify.top",
        "tamkeen-support.site",
    }
    assert by_domain["tamkeen-login.xyz"].alert_type == wp.ALERT_TYPE_IMPERSONATION
    assert by_domain["tamkeen-login.xyz"].severity == "high"
    assert "login_form" in by_domain["tamkeen-login.xyz"].detected_value["signals"]
    serialized = bp.serialize_alert(by_domain["tamkeen-login.xyz"])
    assert serialized["report_url"] == bp.SAFE_BROWSING_REPORT_URL
    assert serialized["google_maps_uri"] is None
    assert serialized["website_url"] == "https://tamkeen-login.xyz/account"
    assert by_domain["tamkeen-dealer.com"].alert_type == wp.ALERT_TYPE_AGENT
    assert by_domain["tamkeen-verify.top"].alert_type == wp.ALERT_TYPE_LOOKALIKE

    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.status == "ok"
    assert scan.website_queries == 3
    assert scan.website_candidates == 5
    assert scan.alerts_created == 4
    assert scan.error is None

    notes = list(
        (
            await db.execute(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type == "guard_threat",
                )
            )
        ).scalars().all()
    )
    # One summary notification, not one per suspicious domain.
    assert len(notes) == 1
    assert notes[0].data["website_count"] == 4
    assert len(notes[0].data["alert_ids"]) == 4
    # Website-only batches point at Safe Browsing, not the Google Maps form.
    assert notes[0].data["report_url"] == bp.SAFE_BROWSING_REPORT_URL

    emails = list(
        (
            await db.execute(
                select(EmailOutbox).where(EmailOutbox.tenant_id == user_id)
            )
        ).scalars().all()
    )
    assert len(emails) == 1
    assert "tamkeen-login.xyz" in (emails[0].html or "")
    assert "Report to Google Safe Browsing" in (emails[0].html or "")
    assert "Open website" in (emails[0].html or "")
    assert "4 suspicious websites" in (emails[0].text or "")

    # Same results on the next scan update existing alerts, no duplicate batch.
    second = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW + timedelta(hours=1),
        website_search_fn=fake_website_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=fake_fetch,
    )
    assert second["alerts_created"] == 0
    assert len(
        list(
            (
                await db.execute(
                    select(GuardAlert).where(
                        GuardAlert.tenant_id == user_id,
                        GuardAlert.alert_type.in_(wp.WEBSITE_ALERT_TYPES),
                    )
                )
            ).scalars().all()
        )
    ) == 4
    assert int(
        (
            await db.execute(
                select(func.count(EmailOutbox.id)).where(
                    EmailOutbox.tenant_id == user_id
                )
            )
        ).scalar_one()
    ) == 1

    # Owner confirms a suspicious website is official/partner: add to approved
    # domains and ignore the alert. Also test bulk whitelist on a second one.
    login_alert = by_domain["tamkeen-login.xyz"]
    res = client.post(f"/api/v1/guard/alerts/{login_alert.id}/whitelist")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "IGNORED"
    await db.refresh(brand)
    assert "tamkeen-login.xyz" in brand.approved_domains

    dealer_alert = by_domain["tamkeen-dealer.com"]
    bulk = client.post(
        "/api/v1/guard/alerts/bulk-whitelist",
        json={"alert_ids": [dealer_alert.id]},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["updated"] == 1
    await db.refresh(brand)
    assert "tamkeen-dealer.com" in brand.approved_domains

    # Settings API persists partner domains and the website toggle.
    settings_res = client.put(
        "/api/v1/guard/brand",
        json={
            "approved_domains": ["Partner.Example", "tamkeen-login.xyz"],
            "website_scan_enabled": False,
        },
    )
    assert settings_res.status_code == 200, settings_res.text
    body = settings_res.json()["brand"]
    assert body["approved_domains"] == ["partner.example", "tamkeen-login.xyz"]
    assert body["website_scan_enabled"] is False
    assert body["region_codes"] == ["SA"]


async def test_scan_now_endpoint_runs_website_only_when_places_off(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)

    async def _allow(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.modules.guard.router.rate_limit", _allow)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)

    async def fake_scan_websites(**kwargs):
        return wp.WebsiteScanResult(
            queries=1,
            candidates=1,
            findings=[{
                "alert_type": wp.ALERT_TYPE_LOOKALIKE,
                "place_id": "web:tamkeen-login.xyz",
                "listing_name": "Tamkeen HR login",
                "address": "tamkeen-login.xyz",
                "detected_value": {
                    "domain": "tamkeen-login.xyz",
                    "url": "https://tamkeen-login.xyz/",
                    "signals": ["brand_in_domain"],
                },
                "expected_value": {"official_domains": ["tamkeen.example"]},
                "severity": "medium",
                "confidence": 0.7,
                "source_keyword": "Tamkeen HR",
            }],
        )

    monkeypatch.setattr(wp, "scan_websites", fake_scan_websites)
    res = client.post("/api/v1/guard/brand/scan-now")
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["configured"] is True
    assert out["queries"] == 1
    assert out["website_queries"] == 1
    assert out["alerts_created"] == 1
    assert out["alerts"][0]["type"] == wp.ALERT_TYPE_LOOKALIKE


async def test_report_guide_builds_copy_ready_google_complaint_for_fake_listing(
    client, db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    alert, _created = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_FAKE,
        place_id="ChIJ-guide-fake",
        listing_name="Tamkeen HR Riyadh clone",
        address="Olaya, Riyadh",
        google_maps_uri="https://maps.google.com/?cid=guide-fake",
        detected_value={
            "name": "Tamkeen HR Riyadh clone",
            "phone": "+966555555555",
            "website": "https://tamkeen-scam.example",
            "address": "Olaya, Riyadh",
            "reasons": [
                "brand_name_match",
                "unknown_place_id",
                "phone_not_official",
                "website_not_official",
            ],
        },
        expected_value={
            "official_names": ["Tamkeen HR Riyadh"],
            "official_phones": ["+966500000001"],
            "official_websites": ["tamkeen.example"],
        },
        severity="high",
        confidence=0.95,
        now=NOW,
    )
    await db.commit()

    res = client.get(f"/api/v1/guard/alerts/{alert.id}/report-guide")
    assert res.status_code == 200, res.text
    guide = res.json()
    assert guide["category"] == "Website"
    assert guide["form_url"] == bp.GOOGLE_REDRESSAL_FORM_URL
    assert (
        guide["maps_url"]
        == "https://www.google.com/maps/place/?q=place_id:ChIJ-guide-fake"
    )
    fields = {field["key"]: field for field in guide["fields"]}
    assert fields["full_name"]["value"] == "Test User"
    assert fields["contact_email"]["value"] == "test@sayvors.com"
    assert fields["organisation"]["value"] == "Tamkeen HR"
    assert fields["public_url"]["value"] == guide["maps_url"]
    assert fields["explanation"]["multiline"] is True
    explanation = guide["explanation"]
    assert '"Tamkeen HR Riyadh clone"' in explanation
    assert '"https://tamkeen-scam.example"' in explanation
    assert '"tamkeen.example"' in explanation
    assert '"Olaya, Riyadh"' in explanation
    assert "without permission" in explanation
    assert "I hope this message finds you well" not in explanation
    assert any('choose "Website"' in item for item in guide["checklist"])
    assert any("10 to 100 URLs" in item for item in guide["notes"])
    # The category recommendation explains why and mentions other evidence.
    assert "not one of your official domains" in guide["category_reason"]


async def test_report_guide_for_tampered_branch_quotes_old_and_new_values(
    client, db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    alert, _created = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_TAMPER,
        place_id="ChIJ-official-1",
        listing_name="Tamkeen HR",
        address="King Fahd Rd, Riyadh, SA",
        detected_value={
            "changes": [
                {
                    "field": "phone_primary",
                    "label": "Phone",
                    "old": "+966500000001",
                    "new": "+966555555555",
                },
                {
                    "field": "title",
                    "label": "Title",
                    "old": "Tamkeen HR",
                    "new": "Tamkeen HR Scam",
                },
            ],
            "name": "Tamkeen HR Scam",
            "phone": "+966555555555",
        },
        expected_value={
            "name": "Tamkeen HR",
            "phone": "+966500000001",
        },
        severity="high",
        confidence=1.0,
        now=NOW,
    )
    await db.commit()

    res = client.get(f"/api/v1/guard/alerts/{alert.id}/report-guide")
    assert res.status_code == 200, res.text
    guide = res.json()
    assert guide["category"] == "Phone number"
    assert "also quotes the title changes" in guide["category_reason"]
    explanation = guide["explanation"]
    assert 'changed from "+966500000001" to "+966555555555"' in explanation
    assert 'changed from "Tamkeen HR" to "Tamkeen HR Scam"' in explanation
    assert "did not request or approve" in explanation
    assert "edit history" in explanation


async def test_report_guide_website_alert_builds_safe_browsing_and_registrar_guide(
    client, db, user_id
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    alert, _created = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_LOOKALIKE,
        place_id="web:tamkeen-login.xyz",
        listing_name="Tamkeen HR Login",
        address="tamkeen-login.xyz",
        detected_value={
            "domain": "tamkeen-login.xyz",
            "url": "https://tamkeen-login.xyz/",
            "registrar": "Example Registrar, Inc.",
            "abuse_email": "abuse@example-registrar.example",
            "domain_created_at": "2026-12-01T00:00:00Z",
            "signals": ["brand_in_domain", "login_form"],
            "signal_labels": [
                "Brand name appears in the domain",
                "Page contains a login form or password field",
            ],
            "evidence": {
                "rdap": {
                    "registrar": "Example Registrar, Inc.",
                    "abuse_email": "abuse@example-registrar.example",
                    "created_at": "2026-12-01T00:00:00Z",
                }
            },
        },
        expected_value={"official_domains": ["tamkeen.example"]},
        severity="medium",
        confidence=0.7,
        now=NOW,
    )
    await db.commit()

    res = client.get(f"/api/v1/guard/alerts/{alert.id}/report-guide")
    assert res.status_code == 200, res.text
    guide = res.json()
    assert guide["form_url"] == bp.SAFE_BROWSING_REPORT_URL
    assert guide["maps_url"] is None
    assert "website impersonation alert" in guide["category_reason"]
    fields = {field["key"]: field for field in guide["fields"]}
    assert fields["domain"]["value"] == "tamkeen-login.xyz"
    assert fields["website_url"]["value"] == "https://tamkeen-login.xyz/"
    assert fields["safe_browsing_url"]["value"] == bp.SAFE_BROWSING_REPORT_URL
    assert "Example Registrar, Inc." in fields["registrar_contact"]["value"]
    assert "abuse@example-registrar.example" in fields["registrar_contact"]["value"]
    assert fields["domain_created_at"]["value"] == "2026-12-01T00:00:00Z"
    assert (
        fields["registrar_lookup_url"]["value"]
        == "https://lookup.icann.org/en/lookup?q=tamkeen-login.xyz"
    )
    english = fields["abuse_report_en"]["value"]
    assert "Tamkeen HR" in english
    assert "https://tamkeen-login.xyz/" in english
    assert "tamkeen.example" in english
    assert "without permission" in english
    assert "I hope this message finds you well" not in english
    arabic = fields["abuse_report_ar"]["value"]
    assert "Tamkeen HR" in arabic
    assert "tamkeen-login.xyz" in arabic
    assert "دون إذن" in arabic
    assert any("Safe Browsing" in item for item in guide["checklist"])
    assert any("UDRP" in item for item in guide["notes"])
    assert (
        client.get("/api/v1/guard/alerts/does-not-exist/report-guide").status_code
        == 404
    )


async def test_website_only_complete_source_failure_marks_scan_failed(
    db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )

    async def fake_scan_websites(**kwargs):
        return wp.WebsiteScanResult(
            error="Website sources unavailable: web_search_unavailable, "
            "certificate_transparency_unavailable",
            warnings=["web_search_unavailable"],
        )

    monkeypatch.setattr(wp, "scan_websites", fake_scan_websites)
    with pytest.raises(RuntimeError, match="Website sources unavailable"):
        await bp.scan_brand(
            db,
            brand,
            source="scheduled",
            now=NOW,
            website_search_fn=lambda tenant_id, query: (_ for _ in ()).throw(
                AssertionError("not used")
            ),
        )
    refreshed = await db.get(GuardBrand, brand.id)
    assert refreshed.consecutive_failures == 1
    assert "Website sources unavailable" in (refreshed.last_scan_error or "")
    scans = list(
        (await db.execute(select(GuardBrandScan))).scalars().all()
    )
    assert len(scans) == 1 and scans[0].status == "failed"


async def test_scan_brand_uses_prior_scan_count_for_website_query_rotation(
    db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    db.add(
        GuardBrandScan(
            id="prior-scan-1",
            tenant_id=user_id,
            brand_id=brand.id,
            source="manual",
            status="ok",
            created_at=NOW - timedelta(hours=1),
        )
    )
    await db.commit()
    seen: list[str] = []

    async def fake_search(tenant_id, query):
        seen.append(query)
        return []

    async def fake_ct(token):
        return []

    await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        website_search_fn=fake_search,
        website_ct_fn=fake_ct,
    )
    assert seen == [
        brand.name,
        f'"{brand.name}" official',
        f'"{brand.name}" verify account',
    ]


async def test_website_alert_escalation_notifies_owner(db, user_id, monkeypatch):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.alert_email = "owner@example.com"
    brand.official_domains = ["tamkeen.example"]
    await db.commit()
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES",
        1,
    )

    async def fake_search(tenant_id, query):
        return [
            {
                "url": "https://tamkeen-login.xyz/",
                "title": "Tamkeen HR",
                "snippet": "",
            }
        ]

    async def fake_ct(token):
        return []

    async def unavailable(url):
        return b"not html", "image/png"

    async def phishing(url):
        html = (
            "<html><head><title>Tamkeen HR Login</title></head>"
            "<body><form action='/login'><input name='email' type='email'>"
            "<input name='password' type='password'></form></body></html>"
        )
        return html.encode(), "text/html"

    first = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        website_search_fn=fake_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=unavailable,
    )
    assert first["alerts_created"] == 1
    assert first["alerts_escalated"] == 0
    alert_id = first["alerts"][0]["id"]

    second = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW + timedelta(hours=1),
        website_search_fn=fake_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=phishing,
    )
    assert second["alerts_created"] == 0
    assert second["alerts_escalated"] == 1

    alerts = list(
        (
            await db.execute(
                select(GuardAlert).where(
                    GuardAlert.tenant_id == user_id,
                    GuardAlert.alert_type.in_(wp.WEBSITE_ALERT_TYPES),
                )
            )
        ).scalars().all()
    )
    assert len(alerts) == 1
    assert alerts[0].id == alert_id
    assert alerts[0].alert_type == wp.ALERT_TYPE_IMPERSONATION
    assert alerts[0].severity == "high"

    notes = list(
        (
            await db.execute(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type == "guard_threat",
                )
            )
        ).scalars().all()
    )
    # One notification per scan: the escalation triggers a second one.
    assert len(notes) == 2
    assert any(
        "impersonation website" in (note.title or "").lower() for note in notes
    )
    assert any(
        alert_id in ((note.data or {}).get("alert_ids") or [])
        for note in notes
    )
    emails = list(
        (
            await db.execute(
                select(EmailOutbox).where(EmailOutbox.tenant_id == user_id)
            )
        ).scalars().all()
    )
    assert len(emails) == 2


async def test_guard_alert_and_scan_retention_prunes_only_terminal_old_rows(
    db, user_id, monkeypatch
):
    from conftest import TEST_SESSION

    from app.modules import retention
    from app.modules.guard.models import GuardAlert, GuardBrandScan as ScanRow

    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    old = NOW - timedelta(days=400)
    recent = NOW - timedelta(days=5)
    db.add_all([
        GuardAlert(
            id="ret-open-old",
            tenant_id=user_id,
            brand_id=brand.id,
            alert_type=bp.ALERT_TYPE_FAKE,
            status=bp.STATUS_OPEN,
            place_id="ChIJ-ret-open",
            severity="high",
            source="manual",
            first_seen_at=old,
            last_seen_at=old,
            created_at=old,
            updated_at=old,
        ),
        GuardAlert(
            id="ret-resolved-old",
            tenant_id=user_id,
            brand_id=brand.id,
            alert_type=bp.ALERT_TYPE_FAKE,
            status=bp.STATUS_RESOLVED,
            place_id="ChIJ-ret-resolved",
            severity="high",
            source="manual",
            first_seen_at=old,
            last_seen_at=old,
            resolved_at=old,
            created_at=old,
            updated_at=old,
        ),
        GuardAlert(
            id="ret-ignored-recent",
            tenant_id=user_id,
            brand_id=brand.id,
            alert_type=bp.ALERT_TYPE_LOOKALIKE,
            status=bp.STATUS_IGNORED,
            place_id="web:ret-recent.example",
            severity="medium",
            source="manual",
            first_seen_at=recent,
            last_seen_at=recent,
            resolved_at=recent,
            created_at=recent,
            updated_at=recent,
        ),
        ScanRow(
            id="ret-scan-old",
            tenant_id=user_id,
            brand_id=brand.id,
            source="manual",
            status="ok",
            created_at=old,
        ),
        ScanRow(
            id="ret-scan-recent",
            tenant_id=user_id,
            brand_id=brand.id,
            source="manual",
            status="ok",
            created_at=recent,
        ),
    ])
    await db.commit()
    monkeypatch.setattr(retention, "async_session", TEST_SESSION)

    assert await retention.cleanup_guard_alerts() == 1
    assert await retention.cleanup_guard_scans() == 1
    db.expire_all()
    remaining_alerts = set(
        (
            await db.execute(
                select(GuardAlert.id).where(GuardAlert.id.like("ret-%"))
            )
        ).scalars().all()
    )
    assert remaining_alerts == {"ret-open-old", "ret-ignored-recent"}
    remaining_scans = set(
        (
            await db.execute(
                select(ScanRow.id).where(ScanRow.id.like("ret-scan-%"))
            )
        ).scalars().all()
    )
    assert remaining_scans == {"ret-scan-recent"}


# ── Phase 1: evidence-grade website protection ─────────────────────────────


async def test_website_idn_homoglyph_permutations_and_ct_parsers():
    assert wd.idn_skeleton("xn--mnich-kva.com") == ("munich.com", True)
    assert wd.idn_skeleton("sayvors.com") == ("sayvors.com", False)
    assert wd.idn_skeleton("sayv0rs.com") == ("sayvors.com", True)

    cyrillic_host = wp.normalize_host("sаyvors.com")  # Cyrillic 'а'
    assert cyrillic_host is not None and cyrillic_host.startswith("xn--")
    skeleton, changed = wd.idn_skeleton(cyrillic_host)
    assert changed is True
    assert "sayvors" in skeleton
    scored = wp.score_domain(
        cyrillic_host,
        ["sayvors"],
        official_hosts=set(),
        approved_hosts=set(),
    )
    assert scored is not None
    assert scored["lookalike"] is True
    assert "homoglyph_domain" in scored["signals"]

    perms = wd.generate_domain_permutations(
        "Tamkeen HR", ["tamkeenhr", "tamkeen"], max_domains=200
    )
    assert len(perms) == 200
    assert "tamkeen-login.com" in perms
    assert "tamkeenhr-login.com" in perms
    assert "tamkeen.xyz" in perms
    assert (
        len(
            wd.generate_domain_permutations(
                "Tamkeen HR", ["tamkeenhr"], max_domains=5
            )
        )
        == 5
    )

    ct_hosts = wd.parse_certspotter_hosts(
        json.dumps(
            [
                {
                    "dns_names": ["*.tamkeen.example", "login.tamkeen.example"],
                    "not_before": "2026-12-20T00:00:00Z",
                },
                {
                    "dns_names": ["login.tamkeen.example", "api.tamkeen.example"],
                    "not_before": "2026-12-10T00:00:00Z",
                },
            ]
        )
    )
    assert ct_hosts[0] == {
        "host": "login.tamkeen.example",
        "first_seen": "2026-12-10T00:00:00Z",
    }
    assert {row["host"] for row in ct_hosts} == {
        "login.tamkeen.example",
        "api.tamkeen.example",
    }
    assert wd.parse_ctlogs_hosts(
        json.dumps(
            {
                "hosts": [
                    {
                        "host": "secure.tamkeen.example",
                        "first_seen": "2026-12-21T00:00:00Z",
                    },
                    {"host": "*.tamkeen.example", "first_seen": "2026-12-21T00:00:00Z"},
                ]
            }
        )
    ) == [
        {
            "host": "secure.tamkeen.example",
            "first_seen": "2026-12-21T00:00:00Z",
        }
    ]
    assert wd.parse_ctlogs_org_hosts(
        json.dumps(
            {
                "rows": [
                    {
                        "domains": ["tamkeen-login.xyz"],
                        "subject_cn": "ignored.example",
                    }
                ]
            }
        )
    ) == ["tamkeen-login.xyz", "ignored.example"]


async def test_official_ct_falls_back_from_ctlogs_to_certspotter(monkeypatch):
    calls: list[str] = []

    async def fake_fetch(url, headers=None):
        calls.append(url)
        if "ctlogs.dev" in url:
            raise ValueError("fetch failed with status 503")
        return (
            json.dumps(
                [
                    {
                        "dns_names": ["login.tamkeen.example"],
                        "not_before": "2026-12-21T00:00:00Z",
                    }
                ]
            ).encode(),
            "application/json",
        )

    monkeypatch.setattr(wd, "_fetch_ct_json", fake_fetch)
    rows = await wd.lookup_official_ct("tamkeen.example")
    assert rows == [
        {"host": "login.tamkeen.example", "first_seen": "2026-12-21T00:00:00Z"}
    ]
    assert any("api.ctlogs.dev/v1/hosts/tamkeen.example" in call for call in calls)
    assert any("api.certspotter.com/v1/issuances" in call for call in calls)


async def test_website_evidence_rdap_dns_parked_and_web_risk():
    rdap_payload = {
        "ldhName": "tamkeen-login.xyz",
        "status": ["client transfer prohibited"],
        "events": [
            {"eventAction": "registration", "eventDate": "2026-12-01T00:00:00Z"},
            {"eventAction": "expiration", "eventDate": "2027-12-01T00:00:00Z"},
        ],
        "nameservers": [
            {"ldhName": "ns1.example"},
            {"ldhName": "ns2.example"},
        ],
        "entities": [
            {
                "roles": ["registrar"],
                "vcardArray": [
                    "vcard",
                    [
                        ["version", {}, "text", "4.0"],
                        ["fn", {}, "text", "Example Registrar"],
                        ["email", {}, "text", "support@example-registrar.example"],
                    ],
                ],
            },
            {
                "roles": ["abuse"],
                "vcardArray": [
                    "vcard",
                    [
                        ["fn", {}, "text", "Abuse Desk"],
                        ["email", {}, "text", "abuse@example-registrar.example"],
                    ],
                ],
            },
        ],
    }
    summary = we.extract_rdap_summary(rdap_payload, "tamkeen-login.xyz")
    assert summary["looked_up"] is True
    assert summary["registrar"] == "Example Registrar"
    assert summary["abuse_email"] == "abuse@example-registrar.example"
    assert summary["created_at"] == "2026-12-01T00:00:00Z"
    assert summary["expires_at"] == "2027-12-01T00:00:00Z"
    assert summary["nameservers"] == ["ns1.example", "ns2.example"]
    assert len(summary["raw_sha256"]) == 64
    assert we.domain_age_days("2026-12-01T00:00:00Z", NOW) is not None

    async def fake_rdap_fetch(url, headers):
        assert url == "https://rdap.org/domain/tamkeen-login.xyz"
        return rdap_payload

    via_lookup = await we.lookup_rdap(
        "tamkeen-login.xyz", fetch_fn=fake_rdap_fetch
    )
    assert via_lookup["registrar"] == "Example Registrar"
    assert via_lookup["raw_sha256"] == summary["raw_sha256"]

    async def fake_resolver(host):
        return {"a": ["203.0.113.5"], "mx": [], "ns": ["ns1.example"]}

    dns = await we.lookup_dns("login.tamkeen.example", resolver=fake_resolver)
    assert dns["looked_up"] is True
    assert dns["a"] == ["203.0.113.5"]
    assert dns["mx"] == []

    assert we.is_parked_domain(
        {"nameservers": ["ns1.sedoparking.com"]}, None, None
    ) is True
    assert we.is_parked_domain(
        None, None, {"title": "This domain is for sale"}
    ) is True
    assert we.is_parked_domain(
        {"nameservers": ["ns1.cloudflare.com"]},
        {"mx": []},
        {"title": "Tamkeen HR"},
    ) is False

    async def fake_webrisk(url, headers):
        assert headers == {"X-Goog-Api-Key": "test-key"}
        return {"threat": {"threatTypes": ["SOCIAL_ENGINEERING"]}}

    risk = await we.web_risk_lookup(
        "https://tamkeen-login.xyz/",
        api_key="test-key",
        fetch_fn=fake_webrisk,
    )
    assert risk == {
        "checked": True,
        "flagged": True,
        "threat_types": ["SOCIAL_ENGINEERING"],
    }
    assert (
        await we.web_risk_lookup("https://x.example/", api_key="")
    )["checked"] is False


async def test_website_scan_collects_rdap_dns_tls_web_risk_and_rules(monkeypatch):
    from app.core.pinned_http import PinnedFetchResult

    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    shared_words = (
        "welcome to tamkeen human resources official portal for saudi arabia payroll services "
        "and employee management with fast online onboarding support and secure electronic "
        "invoices for every company branch in riyadh and jeddah and dammam"
    )
    official_html = (
        f"<html><head><title>Tamkeen HR</title></head>"
        f"<body><p>{shared_words}</p></body></html>"
    )
    login_html = (
        f"<html><head><title>Tamkeen HR Secure Login</title></head>"
        f"<body><p>{shared_words}</p>"
        "<form action='/login'><input name='email' type='email'>"
        "<input name='password' type='password'></form>"
        "<p>Official website of Tamkeen HR</p></body></html>"
    )
    created = (NOW - timedelta(days=10)).isoformat()

    async def fake_search(tenant_id, query):
        return [
            {
                "url": "https://tamkeen-login.xyz/account",
                "title": "Tamkeen HR Secure Login",
                "snippet": "Sign in",
            }
        ]

    async def fake_ct(token):
        return []

    async def fake_official_ct(root):
        return []

    async def fake_resolve(host):
        return False

    async def fake_fetch(url):
        if url == "https://tamkeen.example/":
            return PinnedFetchResult(
                status=200,
                headers={"server": "official-server", "content-type": "text/html"},
                body=official_html.encode(),
                content_type="text/html",
                final_url=url,
                redirect_chain=[url],
            )
        return PinnedFetchResult(
            status=200,
            headers={"server": "nginx/1.27", "content-type": "text/html"},
            body=login_html.encode(),
            content_type="text/html",
            final_url="https://tamkeen-login.xyz/account",
            redirect_chain=[
                "https://tamkeen-login.xyz/",
                "https://tamkeen-login.xyz/account",
            ],
        )

    async def fake_rdap(domain):
        return {
            "looked_up": True,
            "domain": domain,
            "registrar": "Example Registrar",
            "abuse_email": "abuse@example-registrar.example",
            "created_at": created,
            "expires_at": (NOW + timedelta(days=300)).isoformat(),
            "statuses": ["client transfer prohibited"],
            "nameservers": ["ns1.example"],
            "raw_sha256": "a" * 64,
            "error": None,
        }

    async def fake_dns(host):
        return {
            "looked_up": True,
            "host": host,
            "a": ["203.0.113.10"],
            "aaaa": [],
            "mx": [],
            "ns": ["ns1.example"],
            "txt": [],
            "error": None,
        }

    async def fake_tls(host):
        return {"available": True, "sha256": "b" * 64, "issuer": "CN=Test CA"}

    async def fake_web_risk(url):
        return {
            "checked": True,
            "flagged": True,
            "threat_types": ["SOCIAL_ENGINEERING"],
        }

    async def fake_favicon(host):
        return "favicon-hash"

    result = await wp.scan_websites(
        tenant_id="tenant-evidence",
        brand_id="brand-evidence",
        brand_name="Tamkeen HR",
        official_hosts={"tamkeen.example"},
        search_fn=fake_search,
        ct_fn=fake_ct,
        official_ct_fn=fake_official_ct,
        fetch_fn=fake_fetch,
        resolve_fn=fake_resolve,
        rdap_fn=fake_rdap,
        dns_fn=fake_dns,
        tls_fn=fake_tls,
        web_risk_fn=fake_web_risk,
        favicon_fn=fake_favicon,
        max_search_queries=1,
        now=NOW,
    )
    assert result.candidates == 1
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding["alert_type"] == wp.ALERT_TYPE_IMPERSONATION
    assert finding["severity"] == "high"
    detected = finding["detected_value"]
    assert detected["rule_version"] == wp.RULE_VERSION
    assert detected["score"] == sum(rule["weight"] for rule in detected["rules"])
    rule_ids = {rule["rule_id"]: rule["weight"] for rule in detected["rules"]}
    assert rule_ids["login_form"] == 25
    assert rule_ids["newly_registered_domain"] == 15
    assert rule_ids["web_risk_flagged"] == 30
    assert detected["registrar"] == "Example Registrar"
    assert detected["abuse_email"] == "abuse@example-registrar.example"
    assert detected["domain_age_days"] == 10
    assert detected["web_risk_flagged"] is True
    assert detected["favicon_matches_official"] is True
    assert detected["page_cloned_from_official"] is True
    assert detected["review_pass"] == "accepted"
    assert detected["http_status"] == 200
    assert detected["final_url"] == "https://tamkeen-login.xyz/account"
    assert detected["redirect_chain"] == [
        "https://tamkeen-login.xyz/",
        "https://tamkeen-login.xyz/account",
    ]
    assert detected["server"] == "nginx/1.27"
    evidence = detected["evidence"]
    assert evidence["rdap"]["registrar"] == "Example Registrar"
    assert evidence["dns"]["a"] == ["203.0.113.10"]
    assert evidence["tls"]["sha256"] == "b" * 64
    assert evidence["web_risk"]["flagged"] is True
    assert evidence["http"]["status"] == 200
    assert evidence["http"]["content_sha256"]
    assert evidence["clone_similarity"] >= 0.4


async def test_brand_scan_flags_new_official_subdomain_from_ct(
    db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.official_domains = ["tamkeen.example"]
    brand.created_at = NOW - timedelta(days=30)
    await db.commit()
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES",
        1,
    )

    async def empty_search(tenant_id, query):
        return []

    async def empty_ct(token):
        return []

    async def official_ct(root):
        assert root == "tamkeen.example"
        return [
            {
                "host": "login.tamkeen.example",
                "first_seen": (NOW - timedelta(days=1)).isoformat(),
            },
            {
                "host": "staging.tamkeen.example",
                "first_seen": (NOW - timedelta(days=1)).isoformat(),
            },
            {
                "host": "secure.tamkeen.example",
                "first_seen": (NOW - timedelta(days=60)).isoformat(),
            },
            {"host": "unknown.tamkeen.example", "first_seen": None},
        ]

    async def fake_fetch(url):
        if url == "https://tamkeen.example/":
            return b"not html", "image/png"
        html = (
            "<html><head><title>Tamkeen HR Login</title></head>"
            "<body><form action='/login'><input name='password' type='password'></form>"
            "<p>Sign in to Tamkeen HR</p></body></html>"
        )
        return html.encode(), "text/html"

    result = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        website_search_fn=empty_search,
        website_ct_fn=empty_ct,
        website_official_ct_fn=official_ct,
        website_fetch_fn=fake_fetch,
    )
    assert result["alerts_created"] == 1
    alert = (await db.execute(select(GuardAlert))).scalars().one()
    assert alert.alert_type == wp.ALERT_TYPE_SUBDOMAIN
    assert alert.place_id == "web:login.tamkeen.example"
    assert alert.detected_value["official_root"] == "tamkeen.example"
    assert alert.detected_value["subdomain_label"] == "login"
    assert alert.detected_value["ct_first_seen"]
    assert alert.severity == "high"
    notes = list(
        (
            await db.execute(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type == "guard_threat",
                )
            )
        ).scalars().all()
    )
    assert len(notes) == 1
    assert "subdomain" in (notes[0].title or "").lower()


async def test_website_scan_shadow_mode_records_review_without_alerts(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_SHADOW",
        True,
    )
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES",
        1,
    )

    async def fake_search(tenant_id, query):
        return [
            {
                "url": "https://tamkeen-login.xyz/",
                "title": "Tamkeen HR Login",
                "snippet": "",
            }
        ]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        return b"not html", "image/png"

    result = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        website_search_fn=fake_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=fake_fetch,
    )
    assert result["alerts_created"] == 0
    assert result["website_review"][0]["reason"] == "shadow_mode"
    assert result["website_review"][0]["domain"] == "tamkeen-login.xyz"
    assert "Shadow mode" in (result["website_error"] or "")
    assert int(
        (await db.execute(select(func.count(GuardAlert.id)))).scalar_one()
    ) == 0
    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.website_review
    assert scan.website_review[0]["reason"] == "shadow_mode"
    detail = client.get(f"/api/v1/guard/brand/scans/{scan.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["website_review"][0]["reason"] == "shadow_mode"
    overview = client.get("/api/v1/guard/brand")
    assert overview.status_code == 200, overview.text
    assert overview.json()["scans"][0]["website_review"][0]["reason"] == "shadow_mode"


async def test_website_scan_low_severity_is_dashboard_only(
    db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.alert_email = "owner@example.com"
    await db.commit()
    monkeypatch.setattr(wp, "website_scan_enabled", lambda: True)
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GOOGLE_PLACES_API_KEY", ""
    )
    monkeypatch.setattr(
        "app.modules.guard.brand_protection.settings.GUARD_BRAND_FREE_MAPS_FALLBACK",
        False,
    )
    monkeypatch.setattr(
        "app.modules.guard.website_protection.settings.GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES",
        1,
    )

    async def fake_search(tenant_id, query):
        return [
            {
                "url": "https://tamkean.com/",
                "title": "Tamkean",
                "snippet": "Blog",
            }
        ]

    async def fake_ct(token):
        return []

    async def fake_fetch(url):
        # Reachable page with no impersonation content: the typo finding is
        # kept but stays low severity and dashboard-only.
        return (
            b"<html><head><title>Tamkean</title></head><body>hello</body></html>",
            "text/html",
        )

    result = await bp.scan_brand(
        db,
        brand,
        source="manual",
        now=NOW,
        website_search_fn=fake_search,
        website_ct_fn=fake_ct,
        website_fetch_fn=fake_fetch,
    )
    assert result["alerts_created"] == 1
    alert = (await db.execute(select(GuardAlert))).scalars().one()
    assert alert.alert_type == wp.ALERT_TYPE_LOOKALIKE
    assert alert.severity == "low"
    assert int(
        (
            await db.execute(
                select(func.count(Notification.id)).where(
                    Notification.type == "guard_threat"
                )
            )
        ).scalar_one()
    ) == 0
    assert int(
        (await db.execute(select(func.count(EmailOutbox.id)))).scalar_one()
    ) == 0


async def test_pending_edit_without_value_change_is_not_tampering(db, user_id):
    channel = await _seed_official(db, user_id)
    consumer = {
        "available": True,
        "sources": ["google_updated", "extended"],
        "diff_fields": [],
        "pending_fields": ["title", "address_lines"],
        "edit_status": {"title": "draft", "address_lines": "draft"},
        "deviations": [
            {
                "field": "title",
                "label": "Business name",
                "merchant": "Tamkeen HR",
                "consumer": "Tamkeen HR",
                "origin": "pending_edit",
            },
            {
                "field": "address_lines",
                "label": "Address lines",
                "merchant": ["Riyadh"],
                "consumer": ["Riyadh"],
                "origin": "pending_edit",
            },
        ],
        "deadline_at": "2027-01-03T00:00:00+00:00",
        "error": None,
    }
    alerts = await bp.record_tamper_alerts(
        db,
        channel,
        previous_fields={"place_id": "ChIJ-official-1", "title": "Tamkeen HR"},
        new_fields={"place_id": "ChIJ-official-1", "title": "Tamkeen HR"},
        change_rows=[],
        consumer_view=consumer,
        source="scheduled",
        now=NOW,
    )
    assert alerts == []


async def test_stale_pending_edit_false_positive_is_resolved(db, user_id):
    channel = await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    stale = GuardAlert(
        id="stale-pending-edit",
        tenant_id=user_id,
        brand_id=brand.id,
        alert_type="DATA_TAMPERED",
        status="OPEN",
        place_id="ChIJ-official-1",
        channel_id=channel.id,
        listing_name="Tamkeen HR",
        detected_value={
            "origin": "pending_edit",
            "diff_fields": [],
            "changes": [
                {
                    "field": "title",
                    "origin": "pending_edit",
                    "old": "Tamkeen HR",
                    "new": "Tamkeen HR",
                }
            ],
        },
        expected_value={"title": "Tamkeen HR"},
        severity="high",
        confidence=0.9,
        source="scheduled",
    )
    db.add(stale)
    await db.commit()

    clean_consumer = {
        "available": True,
        "sources": ["google_updated"],
        "diff_fields": [],
        "pending_fields": [],
        "edit_status": {},
        "deviations": [],
        "deadline_at": None,
        "error": None,
    }
    alerts = await bp.record_tamper_alerts(
        db,
        channel,
        previous_fields={"place_id": "ChIJ-official-1", "title": "Tamkeen HR"},
        new_fields={"place_id": "ChIJ-official-1", "title": "Tamkeen HR"},
        change_rows=[],
        consumer_view=clean_consumer,
        source="scheduled",
        now=NOW,
    )
    assert alerts == []
    await db.refresh(stale)
    assert stale.status == "RESOLVED"
    assert stale.resolved_at is not None
