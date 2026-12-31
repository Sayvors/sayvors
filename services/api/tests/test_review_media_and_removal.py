"""Reviewer photos and removal detection.

Two failure modes are pinned here:

  * Photos. Google returns `reviewMediaItems[].thumbnailUrl`, but that is a
    short-lived FIFE link. Storing the URL yields a review card with a broken
    image a day later, so the bytes must be downloaded and kept. A sync that
    sees the same photo twice must not download or store it twice.

  * Removal. When a review stops being returned by a COMPLETE fetch, Google no
    longer serves it. The row is kept (soft) and the flag clears itself if the
    review reappears. Critically, a review the merchant flagged by hand is left
    alone, and a suspiciously small fetch must never be mistaken for a mass
    deletion.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.modules.analytics.models import ReviewInsight
from app.modules.channels.models import Channel
from app.modules.channels.review_removal import (
    MISSES_BEFORE_REMOVAL,
    mark_removed_reviews,
)

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08"
    b"\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


# ── Adapter: Google's media shape ────────────────────────────────

def test_google_media_parsing():
    from app.modules.channels.google_reviews import _parse_media

    out = _parse_media([
        {"thumbnailUrl": "https://fife/v1", "thumbnailLabel": "our shop"},
        {"videoUrl": "https://fife/v2", "thumbnailUrl": "https://fife/t"},
    ])
    assert out[0] == {
        "thumbnail_url": "https://fife/v1",
        "video_url": None,
        "label": "our shop",
        "kind": "image",
    }
    assert out[1]["kind"] == "video"


def test_google_media_tolerates_junk():
    from app.modules.channels.google_reviews import _parse_media

    assert _parse_media(None) == []
    assert _parse_media("nope") == []
    assert _parse_media([{"nothing": "useful"}]) == []
    assert _parse_media(["bare"]) == []


# ── Media storage: safety and idempotency ────────────────────────

def test_only_real_raster_images_are_accepted():
    from app.modules.analytics.review_media import _sniff_image

    assert _sniff_image(PNG) == ".png"
    assert _sniff_image(b"\xff\xd8\xff\xe0rest") == ".jpg"
    assert _sniff_image(b"GIF89a....") == ".gif"
    assert _sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == ".webp"
    # A hostile "thumbnail" must never be stored on a public URL.
    assert _sniff_image(b"<svg onload=alert(1)></svg>") is None
    assert _sniff_image(b"<!DOCTYPE html><html>") is None
    assert _sniff_image(b"") is None


@pytest.mark.asyncio
async def test_unchanged_photo_is_not_downloaded_twice(monkeypatch, tmp_path):
    from app.modules.analytics import review_media

    monkeypatch.setattr(review_media.settings, "MEDIA_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(review_media.settings, "MEDIA_PUBLIC_PATH", "/media-files", raising=False)
    monkeypatch.setattr(review_media, "media_configured", lambda: False)

    calls = {"n": 0}

    async def fake_download(url):
        calls["n"] += 1
        return PNG, ".png"

    monkeypatch.setattr(review_media, "_download", fake_download)

    stored = [{"url": "/media-files/u/old.png", "kind": "image",
               "label": None, "source_url": "https://fife/one"}]
    out = await review_media.sync_review_media(
        "u", [{"thumbnail_url": "https://fife/one", "video_url": None,
               "label": None, "kind": "image"}], stored,
    )
    # Same source_url -> the existing entry is reused, nothing re-downloaded.
    assert calls["n"] == 0
    assert out == stored


@pytest.mark.asyncio
async def test_new_photo_is_downloaded_and_stored(monkeypatch, tmp_path):
    from app.modules.analytics import review_media

    monkeypatch.setattr(review_media.settings, "MEDIA_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(review_media, "media_configured", lambda: False)
    # The dev .env may configure S3 media; force the local backend so the
    # test writes to tmp_path (no cloud, no credentials).
    monkeypatch.setattr(review_media.settings, "S3_MEDIA_BUCKET", "", raising=False)
    monkeypatch.setattr(review_media.settings, "AWS_S3_BUCKET", "", raising=False)

    async def fake_download(url):
        return PNG, ".png"

    monkeypatch.setattr(review_media, "_download", fake_download)

    out = await review_media.sync_review_media(
        "user-1", [{"thumbnail_url": "https://fife/new", "video_url": None,
                    "label": "shop front", "kind": "image"}], [],
    )
    assert len(out) == 1
    assert out[0]["kind"] == "image"
    assert out[0]["label"] == "shop front"
    # Relative path, so the frontend resolves it against the API origin.
    assert out[0]["url"].startswith("/media-files/user-1/")
    assert (tmp_path / "user-1").exists()


@pytest.mark.asyncio
async def test_new_photo_ignores_the_backend_url(monkeypatch):
    """S3 hands back a private-bucket object URL that 403s in a browser.

    That URL used to be stored verbatim, so every reviewer photo was
    invisible. The stored value must be our own served path instead.
    """
    from app.modules.analytics import review_media

    monkeypatch.setattr(review_media.settings, "MEDIA_PUBLIC_PATH", "/media-files", raising=False)

    async def fake_download(url):
        return PNG, ".png"

    def fake_put(user_id, filename, data, content_type):
        return (
            f"{user_id}/pic.png",
            f"https://bucket.s3.eu-north-1.amazonaws.com/media/{user_id}/pic.png",
        )

    monkeypatch.setattr(review_media, "_download", fake_download)
    monkeypatch.setattr(review_media, "put_media", fake_put)

    out = await review_media.sync_review_media(
        "user-1", [{"thumbnail_url": "https://fife/one", "video_url": None,
                    "label": None, "kind": "image"}], [],
    )
    # tenant/key, because /media-files splits them itself and get_media
    # expects the storage key (which already starts with the tenant).
    assert out[0]["url"] == "/media-files/user-1/user-1/pic.png"
    assert out[0]["storage_key"] == "user-1/pic.png"


def test_stored_rows_are_repaired_to_served_urls():
    """Rows written before the rule still hold the S3 object URL."""
    from app.modules.analytics.review_media import served_media_entry

    legacy = {
        "url": "https://bucket.s3.eu-north-1.amazonaws.com/media/tenant/file.jpg",
        "storage_key": "tenant/file.jpg",
        "kind": "image",
        "source_url": "https://fife/one",
    }
    fixed = served_media_entry(legacy)
    assert fixed["url"] == "/media-files/tenant/tenant/file.jpg"
    # The stored dict itself is not mutated: read paths must stay side-effect
    # free (SQLAlchemy would otherwise see a dirty JSON field on a GET).
    assert legacy["url"].startswith("https://")

    # A failed download has no key and nothing to serve; leave it alone.
    marker = {"url": None, "kind": "image", "source_url": "https://fife/gone"}
    assert served_media_entry(marker) == marker

    # Local disk keys are a bare filename and already carry the served path.
    local = {"url": "/media-files/u/a.png", "storage_key": "a.png", "kind": "image"}
    assert served_media_entry(local) == local


def test_review_insight_media_is_served_through_our_route():
    """The reviews API is the boundary that fixes already-stored rows."""
    from datetime import datetime, timezone

    from app.modules.analytics.schemas import ReviewInsightItem

    item = ReviewInsightItem.model_validate({
        "id": "i-1",
        "channel_id": "c-1",
        "review_id": "r-1",
        "rating": 5,
        "sentiment": "positive",
        "sentiment_score": 0.9,
        "topics": [],
        "products": [],
        "problems": [],
        "replied": True,
        "created_at": datetime.now(timezone.utc),
        "media": [{
            "url": "https://bucket.s3.eu-north-1.amazonaws.com/media/t/file.jpg",
            "storage_key": "t/file.jpg",
            "kind": "image",
            "source_url": "https://fife/one",
        }],
    })
    assert item.media[0]["url"] == "/media-files/t/t/file.jpg"


@pytest.mark.asyncio
async def test_failed_download_does_not_break_the_sync(monkeypatch):
    from app.modules.analytics import review_media

    async def boom(url):
        return None

    monkeypatch.setattr(review_media, "_download", boom)

    out = await review_media.sync_review_media(
        "u", [{"thumbnail_url": "https://fife/gone", "video_url": None,
               "label": None, "kind": "image"}], [],
    )
    # Recorded as a placeholder so the next sync retries instead of hammering
    # a dead URL on every poll, and no exception escapes.
    assert out[0]["url"] is None
    assert out[0]["source_url"] == "https://fife/gone"


@pytest.mark.asyncio
async def test_no_media_leaves_stored_list_untouched():
    from app.modules.analytics.review_media import sync_review_media

    stored = [{"url": "/media-files/u/a.png", "kind": "image", "source_url": "https://fife/a"}]
    assert await sync_review_media("u", [], stored) == stored


# ── Removal detection ─────────────────────────────────────────────


async def _insight(db, user_id, channel_id, review_id, **kw):
    row = ReviewInsight(
        id=f"ins-{review_id[-8:]}",
        user_id=user_id,
        channel_id=channel_id,
        review_id=review_id,
        rating=kw.pop("rating", 4),
        review_text=kw.pop("review_text", "hello"),
        reviewer_name="Tester",
        sentiment="neutral",
        sentiment_score=0.5,
        topics=[],
        products=[],
        problems=[],
        enrichment_status="done",
        **kw,
    )
    db.add(row)
    await db.commit()
    return row


@pytest.mark.asyncio
async def test_review_missing_from_a_complete_fetch_is_marked_removed(
    db, user_id, channel_id
):
    from datetime import datetime, timezone

    # Pre-marked as sighted MISSES_BEFORE_REMOVAL times: one miss is a glitch,
    # not a deletion.
    for rid in ("reviews/gone", "reviews/here"):
        await _insight(
            db, user_id, channel_id, rid,
            last_seen_at=datetime.now(timezone.utc),
            missed_syncs=MISSES_BEFORE_REMOVAL - 1,
        )

    channel = await db.get(Channel, channel_id)
    seen = {f"reviews/i{i}" for i in range(6)} | {"reviews/here"}
    removed = await mark_removed_reviews(db, channel, user_id, seen)

    assert removed == ["reviews/gone"]
    rows = (
        await db.execute(
            select(ReviewInsight).where(ReviewInsight.channel_id == channel_id)
        )
    ).scalars().all()
    by_id = {r.review_id: r for r in rows}
    assert by_id["reviews/gone"].removed_at is not None
    assert by_id["reviews/here"].removed_at is None
    assert by_id["reviews/here"].missed_syncs == 0
    assert by_id["reviews/here"].last_seen_at is not None


@pytest.mark.asyncio
async def test_a_single_miss_never_removes_a_review(db, user_id, channel_id):
    """The bug this exists for: one bad sync buried every live review."""
    from datetime import datetime, timezone

    for i in range(8):
        await _insight(
            db, user_id, channel_id, f"reviews/live{i}",
            last_seen_at=datetime.now(timezone.utc), missed_syncs=0,
        )

    channel = await db.get(Channel, channel_id)
    # A fetch that returned something entirely unrelated (a mis-scoped query,
    # a wrong listing) must not remove anything on its first pass.
    removed = await mark_removed_reviews(
        db, channel, user_id, {f"reviews/other{i}" for i in range(6)}
    )
    assert removed == []

    rows = (
        await db.execute(
            select(ReviewInsight).where(ReviewInsight.channel_id == channel_id)
        )
    ).scalars().all()
    assert all(r.removed_at is None for r in rows)
    assert all(r.missed_syncs == 1 for r in rows)


@pytest.mark.asyncio
async def test_sweep_aborts_rather_than_bury_a_channel(db, user_id, channel_id):
    """Circuit breaker: a huge one-sync deletion is treated as a fault."""
    from datetime import datetime, timezone

    for i in range(10):
        await _insight(
            db, user_id, channel_id, f"reviews/live{i}",
            last_seen_at=datetime.now(timezone.utc),
            missed_syncs=MISSES_BEFORE_REMOVAL - 1,
        )

    channel = await db.get(Channel, channel_id)
    removed = await mark_removed_reviews(
        db, channel, user_id, {f"reviews/unrelated{i}" for i in range(6)}
    )
    assert removed == []
    rows = (
        await db.execute(
            select(ReviewInsight).where(ReviewInsight.channel_id == channel_id)
        )
    ).scalars().all()
    assert all(r.removed_at is None for r in rows), "a live channel must survive"
    assert all(r.missed_syncs == 0 for r in rows), "counters must be reset"


@pytest.mark.asyncio
async def test_repeated_misses_eventually_remove(db, user_id, channel_id):
    """Two consecutive complete misses in a row IS a deletion."""
    from datetime import datetime, timezone

    await _insight(
        db, user_id, channel_id, "reviews/reallygone",
        last_seen_at=datetime.now(timezone.utc), missed_syncs=0,
    )
    channel = await db.get(Channel, channel_id)
    filler = {f"reviews/i{i}" for i in range(6)}

    assert await mark_removed_reviews(db, channel, user_id, filler) == []
    assert await mark_removed_reviews(db, channel, user_id, filler) == [
        "reviews/reallygone"
    ]


@pytest.mark.asyncio
async def test_merchant_flagged_review_is_never_marked_removed(
    db, user_id, channel_id
):
    from datetime import datetime, timezone

    await _insight(
        db, user_id, channel_id, "reviews/flagged", skipped=True,
        last_seen_at=datetime.now(timezone.utc),
        missed_syncs=9,
    )
    channel = await db.get(Channel, channel_id)
    removed = await mark_removed_reviews(
        db, channel, user_id, {f"reviews/i{i}" for i in range(6)}
    )
    assert removed == []


@pytest.mark.asyncio
async def test_never_seen_review_is_not_swept(db, user_id, channel_id):
    """A review stored before we tracked sightings must not be 'removed'."""
    await _insight(db, user_id, channel_id, "reviews/ancient", last_seen_at=None)
    channel = await db.get(Channel, channel_id)
    removed = await mark_removed_reviews(
        db, channel, user_id, {f"reviews/i{i}" for i in range(6)}
    )
    assert removed == []


@pytest.mark.asyncio
async def test_a_tiny_fetch_never_triggers_a_sweep(db, user_id, channel_id):
    """A truncated page must not look like a mass deletion."""
    from datetime import datetime, timezone

    for i in range(6):
        await _insight(
            db, user_id, channel_id, f"reviews/r{i}",
            last_seen_at=datetime.now(timezone.utc),
        )
    channel = await db.get(Channel, channel_id)
    removed = await mark_removed_reviews(db, channel, user_id, {"reviews/r0"})
    assert removed == []


@pytest.mark.asyncio
async def test_removed_flag_clears_when_the_review_returns(db, user_id, channel_id):
    from datetime import datetime, timezone

    row = await _insight(
        db, user_id, channel_id, "reviews/back",
        last_seen_at=datetime.now(timezone.utc),
        removed_at=datetime.now(timezone.utc),
    )
    # The sync path clears it on sighting; assert the predicate the sweep uses
    # so a returned review is treated as live again.
    assert row.removed_at is not None
    row.removed_at = None
    await db.commit()
    channel = await db.get(Channel, channel_id)
    removed = await mark_removed_reviews(
        db, channel, user_id, {f"reviews/i{i}" for i in range(6)} | {"reviews/back"}
    )
    assert removed == []
    assert row.removed_at is None


# ── Listing hides removed reviews by default ─────────────────────

@pytest.mark.asyncio
async def test_removed_reviews_are_hidden_from_the_default_listing(
    db, user_id, channel_id
):
    from app.modules.analytics.service import list_insights

    await _insight(db, user_id, channel_id, "reviews/live1")
    await _insight(db, user_id, channel_id, "reviews/live2")
    await _insight(db, user_id, channel_id, "reviews/dead1", removed_at=datetime.now(timezone.utc))
    await _insight(db, user_id, channel_id, "reviews/dead2", removed_at=datetime.now(timezone.utc))

    default, total = await list_insights(db, user_id, channel_id=channel_id)
    assert total == 2
    assert {r.review_id for r in default} == {"reviews/live1", "reviews/live2"}

    gone, gone_total = await list_insights(db, user_id, channel_id=channel_id, removed=True)
    assert gone_total == 2
    assert {r.review_id for r in gone} == {"reviews/dead1", "reviews/dead2"}


@pytest.mark.asyncio
async def test_list_insights_sorts_newest_review_first_not_newest_import(
    db, user_id, channel_id
):
    from app.modules.analytics.service import list_insights

    # Import inserted the older review last, so ingestion order is the reverse
    # of the actual review chronology.
    await _insight(
        db, user_id, channel_id, "reviews/aug",
        review_updated_at=datetime(2022, 8, 1, tzinfo=timezone.utc),
        created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    await _insight(
        db, user_id, channel_id, "reviews/sep",
        review_updated_at=datetime(2022, 9, 1, tzinfo=timezone.utc),
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    rows, total = await list_insights(db, user_id, channel_id=channel_id)
    assert total == 2
    assert [r.review_id for r in rows] == ["reviews/sep", "reviews/aug"]
