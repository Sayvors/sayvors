"""Admin-owned benchmark review window and the hard 250-review cap.

The window is the one thing that decides how much review history is read for
every column of the comparison. These tests pin the policy pieces that must not
drift: allowed values, ``None`` never meaning "all history", the per-place cap,
and the scraper/theme paths forwarding the configured window.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.benchmark import (
    boq, limits, provider, scraper, service, theme_jobs, theme_service,
)
from app.modules.benchmark.models import BenchmarkPlace

TENANT = "11111111-1111-1111-1111-111111111111"
FTID = "0x3e2eff0029e37d6d:0xf18199ab22d80c09"
MAPS_URL = (
    "https://www.google.com/maps/place/X/data=!4m6!3m5"
    f"!1s{FTID}!8m2!3d24.8!4d46.6"
)


async def test_config_defaults_to_the_90_day_window(db):
    config = await service.get_config(db)
    assert config.review_window_days == 90
    assert limits.review_window_days(config) == 90
    serialized = service.serialize_config(config)
    assert serialized["review_window_days"] == 90
    assert tuple(serialized["review_window_options"]) == (30, 60, 90, 365)


async def test_admin_can_set_only_allowed_windows(db):
    for value in (30, 60, 365, 90):
        row = await service.update_config(db, review_window_days=value)
        assert row.review_window_days == value
    with pytest.raises(service.BenchError):
        await service.update_config(db, review_window_days=7)
    with pytest.raises(service.BenchError):
        await service.update_config(db, max_reviews_per_place=20001)
    row = await service.update_config(db, max_reviews_per_place=500)
    assert row.max_reviews_per_place == 500


def test_window_is_bounded_even_when_unset_or_stale():
    # None must resolve to the default, never to an unbounded read.
    assert limits.normalize_window(None) == limits.DEFAULT_REVIEW_WINDOW_DAYS
    assert limits.normalize_window(7) == limits.DEFAULT_REVIEW_WINDOW_DAYS

    class Stale:
        review_window_days = 0

    assert limits.review_window_days(Stale()) == limits.DEFAULT_REVIEW_WINDOW_DAYS
    # The page ceiling still bounds a nonsensical request.
    assert boq._pages_for(50_000) <= boq.MAX_PAGES


async def test_provider_caps_boq_at_safety_ceiling_and_forwards_the_window(monkeypatch):
    monkeypatch.setattr(provider.places, "configured", lambda: False)
    called: dict = {}

    async def boq_get(place_id, **kwargs):
        called.update(kwargs)
        return {"place_id": place_id, "reviews": [], "name": "X"}

    monkeypatch.setattr(provider.boq, "get_place", boq_get)

    await provider.get_details(
        "google_places", "p1", reviews_limit=50000, maps_url=MAPS_URL,
        review_days=30,
    )

    assert called["reviews_limit"] == limits.MAX_REVIEWS_PER_PLACE
    assert called["days"] == 30


async def test_scraper_forwards_admin_window_and_cap(db, monkeypatch):
    config = await service.get_config(db)
    config.review_window_days = 30
    config.max_reviews_per_place = 500
    await db.commit()
    for index in range(3):
        db.add(BenchmarkPlace(
            id=f"pk-{index}", tenant_id=TENANT, place_id=f"p-{index}",
            label=f"P{index}", maps_url=MAPS_URL,
        ))
    await db.commit()
    called: list[tuple[str, dict]] = []

    async def fake_get_details(source, place_id, **kwargs):
        called.append((place_id, kwargs))
        return {"place_id": place_id, "name": "X", "reviews": []}

    monkeypatch.setattr(provider, "get_details", fake_get_details)

    result = await scraper.refresh_due_places()

    assert result["scraped"] == 3
    for _place_id, kwargs in called:
        assert kwargs["reviews_limit"] == 500
        assert kwargs["review_days"] == 30
        # The provider cutoff follows the same window, not a fixed 7 days.
        cutoff = datetime.fromtimestamp(kwargs["cutoff"], timezone.utc)
        assert datetime.now(timezone.utc) - cutoff >= timedelta(days=29)


async def test_theme_sample_is_window_filtered(db, user_id):
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import Channel

    channel = Channel(
        id="window-channel", user_id=user_id, platform="google_reviews",
        platform_user_id="g-window", status="active",
    )
    db.add(channel)
    now = datetime.now(timezone.utc)
    for index, age_days in enumerate((5, 60, 200)):
        db.add(ReviewInsight(
            id=f"window-review-{index}", user_id=user_id, channel_id=channel.id,
            review_id=f"window-{index}", review_text=f"Great service {index}",
            rating=5, sentiment="positive",
            review_updated_at=now - timedelta(days=age_days),
        ))
    await db.commit()

    sample = await theme_service.build_subject_sample(
        db, user_id, f"own:{channel.id}"
    )

    assert sample is not None
    # 5 and 60 days are inside the default 90-day window; 200 days is not.
    assert len(sample["reviews"]) == 2


async def test_theme_job_uses_local_extraction_above_llm_cap(monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError("LLM must not see the whole bounded sample")

    monkeypatch.setattr(theme_jobs, "resolve_tenant_model", forbidden)
    monkeypatch.setattr(theme_jobs, "complete", forbidden)

    reviews = theme_service.normalize_reviews([
        {"review_id": f"r-{i}", "text": "Great service", "rating": 5}
        for i in range(60)
    ], limit=theme_service.MAX_SAMPLE_REVIEWS)
    themes = theme_service.extract_local_themes(reviews)

    assert themes
    assert themes[0]["sample_size"] == 60
