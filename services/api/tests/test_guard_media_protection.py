from __future__ import annotations

import hashlib
import io
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.modules.channels.models import Channel
from app.modules.email.models import EmailOutbox
from app.modules.guard import brand_protection as bp
from app.modules.guard import brand_worker
from app.modules.guard import evidence_packet
from app.modules.guard import media_protection as mp
from app.modules.guard.models import (
    GuardAlert,
    GuardBrand,
    GuardBrandScan,
    GuardMediaItem,
    GuardState,
)
from app.modules.notifications.models import Notification
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio
NOW = datetime.now(timezone.utc)
CHANNEL_ID = "guard-media-ch"
PLACE_ID = "ChIJ-official-1"
BRANCH_NAME = "Tamkeen HR"


@pytest.fixture(autouse=True)
def _offline_defaults(monkeypatch):
    """Never make live website or storage calls from media tests."""
    monkeypatch.setattr(
        "app.modules.guard.website_protection.website_scan_enabled",
        lambda: False,
    )
    stored: list[tuple[str, str]] = []

    def fake_put_media(user_id: str, filename: str, data: bytes, content_type: str | None):
        key = f"media/{user_id}/{uuid.uuid4().hex}.png"
        stored.append((user_id, key))
        return key, ""

    monkeypatch.setattr(mp, "put_media", fake_put_media)
    return stored


def _png(color: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _gallery_item(name: str, url: str, *, description: str = "", fmt: str = "PHOTO") -> dict:
    return {
        "name": f"accounts/1/locations/1/media/{name}",
        "mediaFormat": fmt,
        "googleUrl": url,
        "description": description,
        "locationAssociation": {"category": "ADDITIONAL"},
    }


def _review(review_id: str, *, media: list[dict] | None = None, text: str = "", rating: int = 5) -> dict:
    return {
        "review_id": f"accounts/1/locations/1/reviews/{review_id}",
        "rating": rating,
        "text": text,
        "reviewer_name": "Customer",
        "updated_at": NOW,
        "media": media or [],
    }


def _review_media(url: str, *, kind: str = "image", label: str = "photo") -> dict:
    return {
        "thumbnail_url": url,
        "video_url": None,
        "label": label,
        "kind": kind,
    }


class FakeClient:
    def __init__(
        self,
        *,
        gallery: list[dict] | None = None,
        reviews: list[dict] | None = None,
        gallery_error: Exception | None = None,
        reviews_error: Exception | None = None,
    ):
        self.gallery = gallery or []
        self.reviews = reviews or []
        self.gallery_error = gallery_error
        self.reviews_error = reviews_error
        self.delete_error: Exception | None = None
        self.deleted_names: list[str] = []
        self.calls: list[tuple[str, str, str]] = []

    async def list_media(self, account_id: str, location_id: str):
        self.calls.append(("media", account_id, location_id))
        if self.gallery_error:
            raise self.gallery_error
        return {"mediaItems": list(self.gallery), "totalMediaItemCount": len(self.gallery)}

    async def list_reviews(self, account_id: str, location_id: str):
        self.calls.append(("reviews", account_id, location_id))
        if self.reviews_error:
            raise self.reviews_error
        return list(self.reviews)

    async def delete_media(self, name: str):
        if self.delete_error:
            raise self.delete_error
        self.deleted_names.append(name)

    async def close(self):
        return None


def _wire_client(monkeypatch, client: FakeClient):
    monkeypatch.setattr(mp, "_make_client", lambda channel: client)


def _wire_downloads(monkeypatch, mapping: dict[str, bytes | None]):
    async def fake_download(url: str):
        return mapping.get(url)

    monkeypatch.setattr(mp, "_download_media", fake_download)


async def _seed(db, user_id: str, *,
                gallery: list[dict] | None = None,
                reviews: list[dict] | None = None,
                access_token: str | None = "test-access") -> tuple[GuardBrand, Channel]:
    if await db.get(User, user_id) is None:
        db.add(
            User(
                id=user_id,
                email="media-owner@example.com",
                first_name="Media",
                last_name="Owner",
                password_hash="x",
                business_name=BRANCH_NAME,
            )
        )
    channel = Channel(
        id=CHANNEL_ID,
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="accounts/1",
        listing_key="locations/1",
        display_name=BRANCH_NAME,
        status="active",
        access_token=access_token,
        metadata_json=json.dumps({
            "location_id": "locations/1",
            "place_id": PLACE_ID,
            "maps_url": f"https://maps.google.com/?cid={PLACE_ID}",
        }),
    )
    db.add(channel)
    db.add(
        GuardState(
            id=str(uuid.uuid4()),
            tenant_id=user_id,
            channel_id=CHANNEL_ID,
            location_id="locations/1",
            monitor_enabled=True,
            fields={
                "place_id": PLACE_ID,
                "title": BRANCH_NAME,
                "phone_primary": "+966500000001",
                "website": "https://tamkeen.example",
                "maps_url": f"https://maps.google.com/?cid={PLACE_ID}",
                "address_lines": ["King Fahd Rd"],
                "locality": "Riyadh",
                "region_code": "SA",
                "latitude": 24.7136,
                "longitude": 46.6753,
            },
        )
    )
    await db.commit()
    brand = await bp.ensure_brand(db, user_id)
    brand.name = BRANCH_NAME
    brand.normalized_name = bp.normalize_name(BRANCH_NAME)
    brand.alert_email = "owner@example.com"
    brand.official_domains = ["tamkeen.example"]
    brand.website_scan_enabled = False
    await db.commit()
    return brand, channel


async def _scan(db, brand: GuardBrand, now: datetime):
    async def fake_search(query, **kwargs):
        return []

    return await bp.scan_brand(
        db, brand, source="manual", now=now, search_fn=fake_search
    )


# ── pure helpers ────────────────────────────────────────────────────────────


async def test_metadata_signals_flag_contact_and_scam_but_ignore_official_values():
    official = "Contact us at https://tamkeen.example or +966500000001"
    clean = mp.metadata_signals(
        {"description": official},
        BRANCH_NAME,
        official_hosts={"tamkeen.example"},
        official_phone_tails={"500000001"},
    )
    assert clean["suspicious"] is False
    assert clean["signals"] == []

    flagged = mp.metadata_signals(
        {"description": "Quick loan guaranteed profit — WhatsApp +971501234567"},
        BRANCH_NAME,
        official_hosts={"tamkeen.example"},
        official_phone_tails={"500000001"},
    )
    assert flagged["suspicious"] is True
    assert "contact_phone" in flagged["signals"]
    assert "scam_keyword" in flagged["signals"]
    assert "spam_contact" in flagged["categories"]
    assert "scam_fraud" in flagged["categories"]

    arabic = mp.metadata_signals(
        {"review_text": "ربح مضمون عبر واتساب 0551234567"},
        BRANCH_NAME,
    )
    assert arabic["suspicious"] is True
    assert "contact_phone" in arabic["signals"]
    assert "spam_contact" in arabic["categories"]


async def test_parse_vision_verdict_validates_and_bounds_strict_json():
    parsed = mp.parse_vision_verdict({
        "verdict": "suspicious",
        "categories": ["scam_fraud", "made_up"],
        "confidence": 140,
        "summary": "  A fake loan offer.  ",
        "reasons": ["Loan offer text", "Loan offer text", "x" * 400],
    })
    assert parsed["suspicious"] is True
    assert parsed["categories"] == ["scam_fraud"]
    assert parsed["confidence"] == 1.0
    assert parsed["summary"] == "A fake loan offer."
    assert len(parsed["reasons"]) == 2
    assert len(parsed["reasons"][1]) <= mp.MAX_REASON_LENGTH

    clean = mp.parse_vision_verdict({
        "verdict": "suspicious",
        "categories": ["not-a-real-category"],
        "confidence": 90,
    })
    assert clean["suspicious"] is False
    # "unrelated" (non-spammy off-topic photo) is not a violation category.
    unrelated = mp.parse_vision_verdict({
        "verdict": "suspicious",
        "categories": ["unrelated"],
        "confidence": 99,
        "summary": "A random photo unrelated to the business.",
    })
    assert unrelated["suspicious"] is False
    assert unrelated["categories"] == []
    with pytest.raises(ValueError):
        mp.parse_vision_verdict({"verdict": "maybe", "categories": []})


async def test_validate_image_bytes_rejects_html_and_svg():
    assert mp.validate_image_bytes(_png((10, 20, 30))) == ".png"
    with pytest.raises(ValueError):
        mp.validate_image_bytes(b"<html><script>alert(1)</script></html>")
    with pytest.raises(ValueError):
        mp.validate_image_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")


# ── baseline and new-item checks ────────────────────────────────────────────


async def test_first_sync_baselines_old_media_and_later_sync_checks_only_new(
    db, user_id, monkeypatch, _offline_defaults
):
    gallery = [
        _gallery_item("old-g1", "https://lh3.googleusercontent.com/old-g1"),
        _gallery_item("old-g2", "https://lh3.googleusercontent.com/old-g2"),
    ]
    reviews = [
        _review(
            "r1",
            media=[_review_media("https://lh3.googleusercontent.com/old-r1")],
            text="Great service",
        )
    ]
    brand, channel = await _seed(db, user_id)
    client = FakeClient(gallery=gallery, reviews=reviews)
    _wire_client(monkeypatch, client)
    # Baseline pass must never download anything.
    async def no_download(url):
        raise AssertionError("baseline must not download old media")

    monkeypatch.setattr(mp, "_download_media", no_download)

    first = await _scan(db, brand, NOW)
    assert first["configured"] is True
    assert first["media_baselined"] == 3
    assert first["media_checked"] == 0
    assert first["media_flagged"] == 0
    assert first["alerts_created"] == 0
    assert first["media_error"] is None
    assert client.calls == [("media", "1", "1"), ("reviews", "1", "1")]
    rows = list(
        (await db.execute(select(GuardMediaItem))).scalars().all()
    )
    assert len(rows) == 5  # 3 items + gallery marker + review marker
    baselines = [row for row in rows if row.status == mp.STATUS_BASELINE and row.media_kind != "marker"]
    assert {row.source for row in baselines} == {"gallery", "review"}
    assert all(row.content_sha256 is None for row in baselines)
    markers = [row for row in rows if row.media_kind == "marker"]
    assert len(markers) == 2
    assert (await db.execute(select(func.count(GuardAlert.id)))).scalar_one() == 0
    assert (await db.execute(select(func.count(Notification.id)))).scalar_one() == 0
    assert (await db.execute(select(func.count(EmailOutbox.id)))).scalar_one() == 0
    log = first["candidate_log"]["media"]
    assert {entry["verdict"] for entry in log} == {"baseline"}
    assert {entry["source"] for entry in log} == {"gallery", "review"}

    # Later sync: add one bad gallery photo and one clean review photo.
    bad_png = _png((200, 10, 10))
    clean_png = _png((10, 200, 10))
    new_gallery = _gallery_item(
        "new-g3",
        "https://lh3.googleusercontent.com/new-g3",
        description="Quick loan guaranteed profit — WhatsApp +971501234567",
    )
    client.gallery = [*gallery, new_gallery]
    client.reviews = [
        *reviews,
        _review(
            "r2",
            media=[_review_media("https://lh3.googleusercontent.com/new-r2")],
            text="Lovely team, thank you",
            rating=5,
        ),
    ]
    _wire_downloads(
        monkeypatch,
        {
            "https://lh3.googleusercontent.com/new-g3": bad_png,
            "https://lh3.googleusercontent.com/new-r2": clean_png,
        },
    )

    second = await _scan(db, brand, NOW + timedelta(hours=12))
    assert second["media_checked"] == 2
    assert second["media_baselined"] == 0
    assert second["media_flagged"] == 1
    assert second["alerts_created"] == 1
    assert second["media_error"] is None
    assert second["candidate_log"]["truncated"]["media"] is False

    alerts = list((await db.execute(select(GuardAlert))).scalars().all())
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.alert_type == "SUSPICIOUS_MEDIA"
    assert alert.place_id.startswith("media:")
    assert alert.channel_id == CHANNEL_ID
    assert alert.listing_name == BRANCH_NAME
    assert alert.severity == "high"
    assert alert.confidence >= 0.8
    detected = alert.detected_value
    assert detected["media_source"] == "gallery"
    assert detected["branch_place_id"] == PLACE_ID
    assert detected["content_sha256"] == hashlib.sha256(bad_png).hexdigest()
    assert "spam_contact" in detected["categories"]
    assert "scam_fraud" in detected["categories"]
    assert detected["media_url"].startswith(f"/media-files/{user_id}/")
    assert detected["engine"] == "rules"
    # Old baseline rows are still untouched.
    old_rows = [row for row in rows if row.media_kind != "marker"]
    assert all(row.content_sha256 is None for row in old_rows)
    refreshed = list(
        (
            await db.execute(
                select(GuardMediaItem).where(GuardMediaItem.google_name == new_gallery["name"])
            )
        ).scalars().all()
    )
    assert refreshed[0].status == "suspicious"
    assert refreshed[0].alert_id == alert.id

    # One summary notification and one summary email; attacker text never in subject.
    notes = list(
        (await db.execute(select(Notification).where(Notification.type == "guard_threat"))).scalars().all()
    )
    assert len(notes) == 1
    assert "photo" in (notes[0].title or "").lower()
    assert "+971501234567" not in (notes[0].title or "")
    assert notes[0].data["media_alert_count"] == 1
    emails = list((await db.execute(select(EmailOutbox))).scalars().all())
    assert len(emails) == 1
    assert "suspicious photo" in emails[0].subject.lower()
    assert "+971501234567" not in emails[0].subject
    assert "Suspicious photo" in emails[0].html
    assert BRANCH_NAME in emails[0].subject

    # Scan detail + overview expose media counters and candidate log.
    scan = (await db.execute(select(GuardBrandScan).order_by(GuardBrandScan.created_at.desc()))).scalars().first()
    assert scan.media_checked == 2
    assert scan.media_flagged == 1
    assert scan.candidate_log["media"]
    verdicts = {entry["verdict"] for entry in scan.candidate_log["media"]}
    assert {"alert", "clean"} <= verdicts
    detail = await bp.get_scan_detail(db, user_id, scan.id)
    assert detail["media_checked"] == 2
    assert detail["media_flagged"] == 1
    assert detail["candidate_log"]["media"]
    overview = await bp.brand_overview(db, user_id)
    assert overview["alerts_summary"]["open_media"] == 1
    serialized = bp.serialize_alert(alert)
    assert f"place_id:{PLACE_ID}" in serialized["google_maps_uri"]


async def test_media_scan_survives_source_failures_and_records_exact_error(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    client = FakeClient(
        gallery=[_gallery_item("g1", "https://lh3.googleusercontent.com/g1")],
        gallery_error=mp.MediaCheckError("gallery boom"),
        reviews=[],
        reviews_error=RuntimeError("reviews boom"),
    )
    _wire_client(monkeypatch, client)
    result = await _scan(db, brand, NOW)
    assert result["configured"] is True
    assert "gallery media listing failed" in (result["media_error"] or "")
    assert "review media listing failed" in (result["media_error"] or "")
    scan = (await db.execute(select(GuardBrandScan))).scalars().one()
    assert scan.status == "ok"
    assert "gallery media listing failed" in (scan.media_error or "")


# ── vision, dedupe, failures, shadow, ignore, bounds ────────────────────────


async def test_vision_verdict_alerts_new_image_and_dedupes_identical_bytes(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    client = FakeClient(gallery=[], reviews=[])
    _wire_client(monkeypatch, client)
    await _scan(db, brand, NOW)  # baseline markers only

    async def fake_model(db_session):
        return "test-provider:vision-test"

    monkeypatch.setattr(mp, "resolve_vision_model", fake_model)
    png = _png((40, 80, 120))

    async def fake_download(url: str):
        return png

    monkeypatch.setattr(mp, "_download_media", fake_download)
    calls: list[dict] = []

    async def fake_complete(**kwargs):
        calls.append(kwargs)

        class Resp:
            content = json.dumps({
                "verdict": "suspicious",
                "categories": ["scam_fraud", "spam_contact"],
                "confidence": 92,
                "summary": "The photo promotes a fake loan offer.",
                "reasons": ["Loan offer and contact number"],
            })

        return Resp()

    monkeypatch.setattr("app.modules.llm.gateway.complete", fake_complete)
    client.gallery = [
        _gallery_item("g1", "https://lh3.googleusercontent.com/g1"),
        _gallery_item("g2", "https://lh3.googleusercontent.com/g2"),
    ]
    result = await _scan(db, brand, NOW + timedelta(hours=12))
    assert result["media_checked"] == 2
    assert result["media_flagged"] == 2
    assert result["alerts_created"] == 2
    assert len(calls) == 1
    assert calls[0]["purpose"] == "guard.media_verdict"
    assert calls[0]["images"] and calls[0]["images"][0][0] == "image/png"
    vision_prompt = calls[0]["messages"][0].content
    assert "+966500000001" in vision_prompt
    assert "must NOT be treated as spam" in vision_prompt
    assert "storefront sign" in vision_prompt
    assert "unrelated non-spammy photo is OK" in vision_prompt
    assert "Only use these category names" in vision_prompt
    alerts = list((await db.execute(select(GuardAlert).order_by(GuardAlert.first_seen_at))).scalars().all())
    engines = {alert.detected_value["engine"] for alert in alerts}
    assert engines == {"rules+vision", "cached_hash"}
    for alert in alerts:
        assert alert.detected_value["categories"] == ["scam_fraud", "spam_contact"]
        assert alert.confidence == 0.92
        assert alert.detected_value["media_url"].startswith("/media-files/")
        assert alert.severity == "high"

    # An unrelated, non-spammy photo stays clean.
    png2 = _png((120, 80, 40))

    async def fake_download2(url: str):
        return png2

    monkeypatch.setattr(mp, "_download_media", fake_download2)

    async def unrelated_complete(**kwargs):
        class Resp:
            content = json.dumps({
                "verdict": "suspicious",
                "categories": ["unrelated"],
                "confidence": 99,
                "summary": "A random photo unrelated to the business.",
                "reasons": ["Off topic"],
            })

        return Resp()

    monkeypatch.setattr("app.modules.llm.gateway.complete", unrelated_complete)
    client.gallery = [*client.gallery, _gallery_item("g3", "https://lh3.googleusercontent.com/g3")]
    third = await _scan(db, brand, NOW + timedelta(hours=24))
    assert third["media_checked"] == 1
    assert third["media_flagged"] == 0
    assert third["alerts_created"] == 0
    row = (
        await db.execute(
            select(GuardMediaItem).where(GuardMediaItem.google_name == "accounts/1/locations/1/media/g3")
        )
    ).scalar_one()
    assert row.status == "clean"
    assert row.verdict["categories"] == []

    # A concrete violation is reported even with a very low confidence score:
    # there is no arbitrary confidence floor anymore.
    png3 = _png((40, 120, 200))

    async def fake_download3(url: str):
        return png3

    monkeypatch.setattr(mp, "_download_media", fake_download3)

    async def low_confidence_contact_complete(**kwargs):
        class Resp:
            content = json.dumps({
                "verdict": "suspicious",
                "categories": ["spam_contact"],
                "confidence": 10,
                "summary": "A phone number is written on the image.",
                "reasons": ["Phone number visible"],
            })

        return Resp()

    monkeypatch.setattr(
        "app.modules.llm.gateway.complete", low_confidence_contact_complete
    )
    client.gallery = [
        *client.gallery,
        _gallery_item("g4", "https://lh3.googleusercontent.com/g4"),
    ]
    fourth = await _scan(db, brand, NOW + timedelta(hours=36))
    assert fourth["media_checked"] == 1
    assert fourth["media_flagged"] == 1
    assert fourth["alerts_created"] == 1
    row4 = (
        await db.execute(
            select(GuardMediaItem).where(
                GuardMediaItem.google_name == "accounts/1/locations/1/media/g4"
            )
        )
    ).scalar_one()
    assert row4.status == "suspicious"
    assert row4.verdict["categories"] == ["spam_contact"]
    assert row4.verdict["confidence"] == 0.1


async def test_download_failure_retries_then_cleans_and_invalid_bytes_never_alert(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    client = FakeClient(gallery=[], reviews=[])
    _wire_client(monkeypatch, client)
    await _scan(db, brand, NOW)

    item = _gallery_item("g1", "https://lh3.googleusercontent.com/g1")
    client.gallery = [item]

    async def failing_download(url: str):
        return None

    monkeypatch.setattr(mp, "_download_media", failing_download)
    second = await _scan(db, brand, NOW + timedelta(hours=12))
    assert second["media_checked"] == 1
    assert second["media_flagged"] == 0
    assert second["alerts_created"] == 0
    row = (
        await db.execute(select(GuardMediaItem).where(GuardMediaItem.channel_id == CHANNEL_ID, GuardMediaItem.status == "pending"))
    ).scalar_one()
    assert row.attempts == 1
    assert row.verdict["error"] == "download_failed"
    assert any(entry["verdict"] == "pending" and entry["reason"] == "check_failed" for entry in second["candidate_log"]["media"])

    async def good_download(url: str):
        return _png((5, 100, 5))

    monkeypatch.setattr(mp, "_download_media", good_download)
    third = await _scan(db, brand, NOW + timedelta(hours=24))
    assert third["media_checked"] == 1
    assert third["alerts_created"] == 0
    await db.refresh(row)
    assert row.status == "clean"
    assert row.attempts == 2

    # New item returning HTML instead of an image is recorded as a failure, not an alert.
    client.gallery = [item, _gallery_item("g2", "https://lh3.googleusercontent.com/g2")]

    async def html_download(url: str):
        return b"<html>not an image</html>"

    monkeypatch.setattr(mp, "_download_media", html_download)
    fourth = await _scan(db, brand, NOW + timedelta(hours=36))
    assert fourth["alerts_created"] == 0
    failed_row = (
        await db.execute(
            select(GuardMediaItem).where(GuardMediaItem.google_name == "accounts/1/locations/1/media/g2")
        )
    ).scalar_one()
    assert failed_row.status == "pending"
    assert "invalid_image" in failed_row.verdict["error"]


async def test_shadow_mode_records_media_finding_without_alert(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    client = FakeClient(gallery=[], reviews=[])
    _wire_client(monkeypatch, client)
    await _scan(db, brand, NOW)

    monkeypatch.setattr(
        "app.modules.guard.media_protection.settings.GUARD_BRAND_MEDIA_SHADOW", True
    )
    client.gallery = [
        _gallery_item(
            "g1",
            "https://lh3.googleusercontent.com/g1",
            description="Visit scam-site.xyz now, guaranteed profit",
        )
    ]

    async def fake_download(url: str):
        return _png((1, 2, 3))

    monkeypatch.setattr(mp, "_download_media", fake_download)
    result = await _scan(db, brand, NOW + timedelta(hours=12))
    assert result["media_checked"] == 1
    assert result["media_flagged"] == 1
    assert result["alerts_created"] == 0
    assert "Shadow mode: 1 media finding" in (result["media_error"] or "")
    assert result["candidate_log"]["media"][0]["verdict"] == "shadow"
    assert result["candidate_log"]["media"][0]["reason"] == "shadow_mode"
    assert (await db.execute(select(func.count(GuardAlert.id)))).scalar_one() == 0
    assert (await db.execute(select(func.count(Notification.id)))).scalar_one() == 0
    row = (
        await db.execute(select(GuardMediaItem).where(GuardMediaItem.channel_id == CHANNEL_ID, GuardMediaItem.media_kind != "marker"))
    ).scalar_one()
    assert row.status == "shadow"
    assert row.verdict["shadow"] is True


async def test_owner_ignored_media_hash_suppresses_future_identical_content(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    client = FakeClient(gallery=[], reviews=[])
    _wire_client(monkeypatch, client)
    await _scan(db, brand, NOW)

    png = _png((90, 9, 90))

    async def fake_download(url: str):
        return png

    monkeypatch.setattr(mp, "_download_media", fake_download)
    client.gallery = [
        _gallery_item("g1", "https://lh3.googleusercontent.com/g1", description="WhatsApp +971501234567")
    ]
    second = await _scan(db, brand, NOW + timedelta(hours=12))
    assert second["alerts_created"] == 1
    alert = (await db.execute(select(GuardAlert))).scalars().one()
    await bp.update_alert_status(db, user_id, alert.id, status="IGNORED")

    client.gallery = [
        *client.gallery,
        _gallery_item("g2", "https://lh3.googleusercontent.com/g2"),
    ]
    third = await _scan(db, brand, NOW + timedelta(hours=24))
    assert third["alerts_created"] == 0
    assert (await db.execute(select(func.count(GuardAlert.id)))).scalar_one() == 1
    row = (
        await db.execute(
            select(GuardMediaItem).where(
                GuardMediaItem.google_name == "accounts/1/locations/1/media/g2"
            )
        )
    ).scalar_one()
    assert row.status == "clean"
    assert row.verdict["engine"] == "hash_suppressed"
    assert row.verdict["reasons"] == ["owner_ignored_same_content"]


async def test_media_check_cap_leaves_new_items_pending_for_next_scan(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    client = FakeClient(gallery=[], reviews=[])
    _wire_client(monkeypatch, client)
    await _scan(db, brand, NOW)

    monkeypatch.setattr(
        "app.modules.guard.media_protection.settings.GUARD_BRAND_MEDIA_MAX_CHECKS_PER_SCAN",
        1,
    )
    png1 = _png((10, 10, 200))
    png2 = _png((10, 200, 10))
    downloads = {
        "https://lh3.googleusercontent.com/g1": png1,
        "https://lh3.googleusercontent.com/g2": png2,
    }

    async def fake_download(url: str):
        return downloads.get(url)

    monkeypatch.setattr(mp, "_download_media", fake_download)
    client.gallery = [
        _gallery_item("g1", "https://lh3.googleusercontent.com/g1"),
        _gallery_item("g2", "https://lh3.googleusercontent.com/g2"),
    ]
    second = await _scan(db, brand, NOW + timedelta(hours=12))
    assert second["media_checked"] == 1
    assert any(
        entry["verdict"] == "pending" and entry["reason"] == "check_limit_reached"
        for entry in second["candidate_log"]["media"]
    )
    rows = {
        row.google_name: row
        for row in (
            await db.execute(
                select(GuardMediaItem).where(GuardMediaItem.media_kind != "marker")
            )
        ).scalars().all()
    }
    assert rows["accounts/1/locations/1/media/g1"].status == "clean"
    assert rows["accounts/1/locations/1/media/g2"].status == "pending"

    third = await _scan(db, brand, NOW + timedelta(hours=24))
    assert third["media_checked"] == 1
    await db.refresh(rows["accounts/1/locations/1/media/g2"])
    assert rows["accounts/1/locations/1/media/g2"].status == "clean"


# ── media-only scan, report guide, evidence, API, MCP, retention ────────────


async def test_media_only_scan_runs_on_interval_and_worker_selects_it(
    db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    brand.scan_interval_hours = 6
    await db.commit()
    monkeypatch.setattr(bp, "search_available", lambda: False)
    client = FakeClient(
        gallery=[_gallery_item("g1", "https://lh3.googleusercontent.com/g1")],
        reviews=[],
    )
    _wire_client(monkeypatch, client)
    result = await _scan(db, brand, NOW)
    assert result["configured"] is True
    assert result["media_baselined"] == 1
    await db.refresh(brand)
    assert bp._as_aware(brand.next_scan_at) == NOW + timedelta(hours=6)

    # Worker sweep picks a due media-only brand even when Places/website are off.
    brand.next_scan_at = NOW - timedelta(hours=1)
    await db.commit()
    from conftest import TEST_SESSION

    sweep = await brand_worker.run_brand_scan_sweep(
        now=NOW, session_factory=TEST_SESSION
    )
    assert sweep["due"] == 1
    assert sweep["scanned"] == 1
    scans = list(
        (await db.execute(select(GuardBrandScan).order_by(GuardBrandScan.created_at))).scalars().all()
    )
    assert len(scans) == 2
    assert scans[-1].source == "scheduled"


async def test_media_alert_report_guide_evidence_packet_and_api_filter(
    client, db, user_id, monkeypatch
):
    brand, _ = await _seed(db, user_id)
    fake_client = FakeClient(gallery=[], reviews=[])
    _wire_client(monkeypatch, fake_client)
    await _scan(db, brand, NOW)

    png = _png((250, 100, 0))
    fake_client.gallery = [
        _gallery_item(
            "g1",
            "https://lh3.googleusercontent.com/g1",
            description="Casino bonus, WhatsApp +971501234567",
        )
    ]
    fake_client.reviews = [
        _review(
            "r1",
            media=[_review_media("https://lh3.googleusercontent.com/r1")],
            text="Fake review text with link scam-site.xyz",
            rating=1,
        )
    ]

    async def fake_download(url: str):
        return _png((250, 100, 0)) if url.endswith("/g1") else _png((100, 250, 0))

    monkeypatch.setattr(mp, "_download_media", fake_download)
    result = await _scan(db, brand, NOW + timedelta(hours=12))
    assert result["alerts_created"] == 2
    scan_id = result["scan_id"]

    detail = client.get(f"/api/v1/guard/brand/scans/{scan_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["media_checked"] == 2
    assert body["media_flagged"] == 2
    assert body["candidate_log"]["media"]
    assert {alert["alert_type"] for alert in body["alerts"]} == {"SUSPICIOUS_MEDIA"}

    listing = client.get("/api/v1/guard/alerts?alert_type=SUSPICIOUS_MEDIA")
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert len(items) == 2
    by_source = {item["detected_value"]["media_source"]: item for item in items}
    assert set(by_source) == {"gallery", "review"}
    gallery_alert = by_source["gallery"]
    assert gallery_alert["google_maps_uri"].endswith(f"place_id:{PLACE_ID}")
    assert gallery_alert["report_url"].startswith("https://support.google.com/business/")

    guide_res = client.get(f"/api/v1/guard/alerts/{gallery_alert['id']}/report-guide")
    assert guide_res.status_code == 200, guide_res.text
    guide = guide_res.json()
    assert guide["alert_type"] == "SUSPICIOUS_MEDIA"
    assert guide["category"] == "Suspicious media on an official location"
    field_values = {field["key"]: field["value"] for field in guide["fields"]}
    assert field_values["public_url"].endswith(f"place_id:{PLACE_ID}")
    assert "Spam / contact details" in field_values["what_was_found"]
    assert field_values["media_fingerprint"]
    assert BRANCH_NAME in guide["explanation"]
    assert "SHA-256" in guide["explanation"]
    assert any("never deletes" in note.lower() for note in guide["notes"])
    assert any("customer-contributed Maps photos" in note for note in guide["notes"])

    packet_res = client.get(f"/api/v1/guard/alerts/{gallery_alert['id']}/evidence-packet")
    assert packet_res.status_code == 200, packet_res.text
    packet = packet_res.json()
    assert packet["manifest"]["media"]["content_sha256"] == gallery_alert["detected_value"]["content_sha256"]
    assert packet["manifest"]["media"]["source"] == "gallery"
    assert packet["maps_urls"][0]["role"] == "official_branch"
    assert packet["maps_urls"][0]["place_id"] == PLACE_ID

    # Review alert guide mentions the review flow.
    review_alert = by_source["review"]
    review_guide = client.get(f"/api/v1/guard/alerts/{review_alert['id']}/report-guide").json()
    assert "customer review" in review_guide["fields"][1]["value"].lower()
    assert any("Report photo" in step for step in review_guide["checklist"])

    # MCP tooling reads the same media alert with target/evidence/reference.
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.tools import brand_protection as mcp_tools

    @contextmanager
    def _ctx():
        tokens = [
            auth._current_tenant.set(user_id),
            auth._current_scopes.set(frozenset({"sayvors:read", "sayvors:write"})),
            auth._current_channel_scope.set(None),
            auth._current_credential.set(
                auth.McpCredential(kind="pat", credential_id="tok-media-test")
            ),
        ]
        try:
            yield
        finally:
            auth._current_credential.reset(tokens[3])
            auth._current_channel_scope.reset(tokens[2])
            auth._current_scopes.reset(tokens[1])
            auth._current_tenant.reset(tokens[0])

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    with _ctx():
        output = await mcp_tools.sayvors_guard_brand_alerts(alert_type="SUSPICIOUS_MEDIA")
        scan_output = await mcp_tools.sayvors_guard_brand_scan(scan_id)
    assert "SUSPICIOUS_MEDIA" in output
    assert "gallery photo" in output
    assert "Spam / contact details" in output
    assert "SUSPICIOUS_MEDIA" in scan_output
    assert "Media [" in scan_output

    # Explicit owner deletion: gallery media uses the connected Google channel;
    # review photos cannot be deleted through the API (report guide only).
    async def _allow(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.modules.guard.router.rate_limit", _allow)
    deleted = client.post(f"/api/v1/guard/alerts/{gallery_alert['id']}/media/delete")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["status"] == "RESOLVED"
    assert "Deleted from the Google Business Profile gallery" in (
        deleted.json()["notes"] or ""
    )
    assert fake_client.deleted_names == [
        gallery_alert["detected_value"]["google_media_name"]
    ]
    removed_item = (
        await db.execute(
            select(GuardMediaItem).where(GuardMediaItem.alert_id == gallery_alert["id"])
        )
    ).scalar_one()
    assert removed_item.status == "removed"
    assert removed_item.verdict["removed_at"]

    rejected = client.post(f"/api/v1/guard/alerts/{review_alert['id']}/media/delete")
    assert rejected.status_code == 400, rejected.text
    assert "Report review photos to Google" in rejected.json()["detail"]
    assert fake_client.deleted_names == [
        gallery_alert["detected_value"]["google_media_name"]
    ]

    # Google 404 means the photo is already gone: resolve the alert instead of
    # leaving it open forever.
    from app.modules.channels.google_reviews import GoogleReviewsError

    fake_client.delete_error = GoogleReviewsError("delete_media failed", 404)
    already = (
        await bp._upsert_alert(
            db,
            brand,
            alert_type=bp.ALERT_TYPE_MEDIA,
            place_id="media:already-gone",
            channel_id=CHANNEL_ID,
            listing_name=BRANCH_NAME,
            detected_value={
                "media_source": "gallery",
                "google_media_name": "accounts/1/locations/1/media/gone",
            },
            expected_value={},
            severity="medium",
            now=NOW,
        )
    )[0]
    await db.commit()
    gone = client.post(f"/api/v1/guard/alerts/{already.id}/media/delete")
    assert gone.status_code == 200, gone.text
    assert gone.json()["status"] == "RESOLVED"
    assert "already removed" in (gone.json()["notes"] or "")


async def test_cleanup_expired_media_deletes_old_rows_and_files_but_keeps_markers(
    db, user_id, monkeypatch
):
    from app.core import storage

    brand, _ = await _seed(db, user_id)
    old = NOW - timedelta(days=30)
    marker = GuardMediaItem(
        id=str(uuid.uuid4()),
        tenant_id=user_id,
        brand_id=brand.id,
        channel_id=CHANNEL_ID,
        place_id=PLACE_ID,
        source="gallery",
        google_name=mp.BASELINE_MARKER_NAME,
        media_kind="marker",
        status="baseline",
        first_seen_at=old,
        last_seen_at=old,
        created_at=old,
        updated_at=old,
    )
    expired = GuardMediaItem(
        id=str(uuid.uuid4()),
        tenant_id=user_id,
        brand_id=brand.id,
        channel_id=CHANNEL_ID,
        place_id=PLACE_ID,
        source="gallery",
        google_name="accounts/1/locations/1/media/old",
        media_kind="image",
        status="suspicious",
        storage_key="media/test/old.png",
        first_seen_at=old,
        last_seen_at=old,
        created_at=old,
        updated_at=old,
    )
    fresh = GuardMediaItem(
        id=str(uuid.uuid4()),
        tenant_id=user_id,
        brand_id=brand.id,
        channel_id=CHANNEL_ID,
        place_id=PLACE_ID,
        source="gallery",
        google_name="accounts/1/locations/1/media/fresh",
        media_kind="image",
        status="clean",
        first_seen_at=NOW,
        last_seen_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add_all([marker, expired, fresh])
    await db.commit()
    deleted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        storage,
        "delete_media",
        lambda tenant, key: deleted.append((tenant, key)) or {"deleted": True},
    )
    removed = await mp.cleanup_expired_media(db, retention_days=7)
    await db.commit()
    assert removed == 1
    assert deleted == [(user_id, "media/test/old.png")]
    remaining = {
        row.google_name
        for row in (await db.execute(select(GuardMediaItem))).scalars().all()
    }
    assert mp.BASELINE_MARKER_NAME in remaining
    assert "accounts/1/locations/1/media/fresh" in remaining
    assert "accounts/1/locations/1/media/old" not in remaining
    assert brand.id
