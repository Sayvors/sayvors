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
    assert updated["region_codes"] == []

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


async def test_brand_scan_creates_deduped_fake_and_tamper_alerts(
    client, db, user_id, monkeypatch
):
    await _seed_official(db, user_id)
    brand = await bp.ensure_brand(db, user_id)
    brand.alert_email = "security@tamkeen.example"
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
    assert result["queries"] == 1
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
    assert "/Sayvors_Icon.png" in (email.html or "")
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
    assert scans[0].queries == 1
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
    assert detail["queries"] == 1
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
    assert result["queries"] == 2
    assert [call["query"] for call in calls] == ["Tamkeen HR", "Tamkeen HR"]
    assert [call["region_code"] for call in calls] == ["SA", "AE"]
    assert all(call["location_bias"] is None for call in calls)
    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.queries == 2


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
    assert result["queries"] == 1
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
    assert (
        alert["google_maps_uri"]
        == "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1"
    )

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
