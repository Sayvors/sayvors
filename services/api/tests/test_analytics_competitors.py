"""External benchmark peer set: dormant without a key, medians when seeded."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.analytics.competitors import (
    get_external_peer_set,
    list_competitor_changes,
    places_configured,
    refresh_external_peers,
)
from app.modules.analytics.models import (
    CompetitorChange,
    CompetitorSnapshot,
    CompetitorSnapshotHistory,
)


@pytest.mark.asyncio
async def test_external_peers_dormant_without_key(db, user_id, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "")
    assert places_configured() is False
    out = await get_external_peer_set(db, user_id)
    assert out["configured"] is False
    assert out["available"] is False
    refreshed = await refresh_external_peers(db, user_id, name="X", address="Riyadh", category="Cafe")
    assert refreshed["configured"] is False
    assert refreshed["inserted"] == 0


@pytest.mark.asyncio
async def test_external_peers_medians_when_seeded(db, user_id, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")
    now = datetime.now(timezone.utc)
    for i, (rating, reviews) in enumerate(((4.8, 300), (4.5, 180), (4.1, 90))):
        db.add(CompetitorSnapshot(
            id=f"snap-{i}", user_id=user_id, place_id=f"place-{i}",
            name=f"Competitor {i}", rating=rating, review_count=reviews,
            source="google_places", query_radius_m=5000, query_category="Cafe",
            fetched_at=now,
        ))
    await db.commit()

    out = await get_external_peer_set(db, user_id)
    assert out["configured"] is True
    assert out["available"] is True
    assert out["count"] == 3
    assert out["median_rating"] == 4.5
    assert out["median_reviews"] == 180
    assert out["source"] == "google_places"
    assert out["radius_m"] == 5000


@pytest.mark.asyncio
async def test_external_peers_include_30_day_deltas(db, user_id, monkeypatch):
    from datetime import timedelta

    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")
    now = datetime.now(timezone.utc)
    current_period = now.date().replace(day=1)
    prior_period = (current_period - timedelta(days=1)).replace(day=1)

    for i, (old_rating, old_reviews, new_rating, new_reviews) in enumerate((
        (4.0, 100, 4.2, 110),
        (4.2, 200, 4.4, 205),
        (4.4, 300, 4.6, 315),
    )):
        db.add(CompetitorSnapshot(
            id=f"snap-{i}", user_id=user_id, place_id=f"place-{i}",
            name=f"Competitor {i}", rating=new_rating, review_count=new_reviews,
            source="google_places", query_radius_m=5000, query_category="Cafe",
            fetched_at=now,
        ))
        db.add(CompetitorSnapshotHistory(
            id=f"history-{i}", user_id=user_id, place_id=f"place-{i}",
            name=f"Competitor {i}", rating=old_rating, review_count=old_reviews,
            source="google_places", query_radius_m=5000, query_category="Cafe",
            period_start=prior_period, fetched_at=now - timedelta(days=45),
        ))
    await db.commit()

    out = await get_external_peer_set(db, user_id)

    assert out["delta_window_days"] >= 28
    assert out["median_rating_delta"] == 0.2
    assert out["median_reviews_delta"] == 10
    peer = next(p for p in out["peers"] if p["place_id"] == "place-0")
    assert peer["rating_delta"] == 0.2
    assert peer["reviews_delta"] == 10
    assert peer["baseline_days"] >= 28


@pytest.mark.asyncio
async def test_refresh_upserts_one_history_row_per_month(db, user_id, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")

    async def _fake_search(_query, _max_results):
        return [
            {"place_id": "place-1", "name": "A", "category": "Cafe", "address": "Riyadh", "rating": 4.4, "review_count": 120},
            {"place_id": "place-2", "name": "B", "category": "Cafe", "address": "Riyadh", "rating": 4.2, "review_count": 80},
            {"place_id": "place-3", "name": "C", "category": "Cafe", "address": "Riyadh", "rating": 4.0, "review_count": 40},
        ]

    monkeypatch.setattr("app.modules.analytics.competitors._search_text", _fake_search)
    await refresh_external_peers(db, user_id, name="Me", address="Riyadh", category="Cafe")
    await refresh_external_peers(db, user_id, name="Me", address="Riyadh", category="Cafe")

    rows = (await db.execute(
        select(CompetitorSnapshotHistory).where(
            CompetitorSnapshotHistory.user_id == user_id
        )
    )).scalars().all()
    assert len(rows) == 3
    expected_period = datetime.now(timezone.utc).date().replace(day=1)
    assert {r.period_start for r in rows} == {expected_period}


@pytest.mark.asyncio
async def test_refresh_detects_competitor_changes_and_notifies(
    db, user_id, monkeypatch
):
    from app.config import settings
    from app.modules.notifications.models import Notification
    from app.modules.users.models import User

    db.add(
        User(
            id=user_id,
            email="competitor-watch@example.com",
            first_name="Owner",
            last_name="User",
            password_hash="x",
            tenant_id=user_id,
        )
    )
    await db.commit()
    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")

    payload = [
        {
            "place_id": "place-1",
            "name": "A",
            "category": "Cafe",
            "address": "Riyadh",
            "rating": 4.2,
            "review_count": 100,
        }
    ]

    async def _search(_query, _max_results):
        return [dict(item) for item in payload]

    monkeypatch.setattr("app.modules.analytics.competitors._search_text", _search)
    await refresh_external_peers(db, user_id, name="Me", address="Riyadh", category="Cafe")
    assert (await list_competitor_changes(db, user_id))[1] == 0

    payload[0].update(
        {
            "rating": 4.5,
            "review_count": 124,
            "name": "A Renamed",
            "address": "Jeddah",
        }
    )
    refreshed = await refresh_external_peers(
        db, user_id, name="Me", address="Riyadh", category="Cafe"
    )
    assert refreshed["changes"] == 4
    rows, total = await list_competitor_changes(db, user_id)
    assert total == 4
    by_field = {row.field: row for row in rows}
    assert by_field["rating"].old_value == 4.2
    assert by_field["rating"].new_value == 4.5
    assert by_field["review_count"].old_value == 100
    assert by_field["review_count"].new_value == 124
    assert by_field["name"].old_value == "A"
    assert by_field["name"].new_value == "A Renamed"
    assert by_field["address"].new_value == "Jeddah"
    notes = (
        await db.execute(
            select(Notification).where(
                Notification.user_id == user_id,
                Notification.type == "competitor_change",
            )
        )
    ).scalars().all()
    assert len(notes) == 1
    assert "Rating: 4.20★ → 4.50★" in (notes[0].body or "")
    assert "Reviews: 100 → 124" in (notes[0].body or "")
    assert notes[0].href == "/dashboard/guard"

    # Refreshing with unchanged values creates no duplicate change rows.
    again = await refresh_external_peers(
        db, user_id, name="Me", address="Riyadh", category="Cafe"
    )
    assert again["changes"] == 0
    assert (await list_competitor_changes(db, user_id))[1] == 4


@pytest.mark.asyncio
async def test_competitor_changes_are_tenant_scoped_and_fenced_by_days(
    db, user_id, other_user_id
):
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    db.add_all(
        [
            CompetitorChange(
                id="cc-own-recent",
                tenant_id=user_id,
                place_id="place-1",
                competitor_name="A",
                field="rating",
                label="Rating",
                old_value=4.1,
                new_value=4.2,
                detected_at=now - timedelta(days=2),
            ),
            CompetitorChange(
                id="cc-own-old",
                tenant_id=user_id,
                place_id="place-1",
                competitor_name="A",
                field="rating",
                label="Rating",
                old_value=4.0,
                new_value=4.1,
                detected_at=now - timedelta(days=45),
            ),
            CompetitorChange(
                id="cc-other",
                tenant_id=other_user_id,
                place_id="place-2",
                competitor_name="B",
                field="rating",
                label="Rating",
                old_value=4.0,
                new_value=4.9,
                detected_at=now - timedelta(days=1),
            ),
        ]
    )
    await db.commit()
    rows, total = await list_competitor_changes(db, user_id, days=30)
    assert total == 1
    assert rows[0].id == "cc-own-recent"
    rows_place, total_place = await list_competitor_changes(
        db, user_id, place_id="place-2", days=30
    )
    assert total_place == 0 and rows_place == []
    _, total_90 = await list_competitor_changes(db, user_id, days=90)
    assert total_90 == 2


@pytest.mark.asyncio
async def test_guard_competitor_changes_endpoint_is_tenant_scoped(
    client, db, user_id, other_user_id
):
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    db.add_all(
        [
            CompetitorChange(
                id="cc-api-own",
                tenant_id=user_id,
                place_id="place-1",
                competitor_name="Rival Coffee",
                field="rating",
                label="Rating",
                old_value=4.2,
                new_value=4.4,
                detected_at=now,
            ),
            CompetitorChange(
                id="cc-api-other",
                tenant_id=other_user_id,
                place_id="place-2",
                competitor_name="Hidden",
                field="rating",
                label="Rating",
                old_value=4.0,
                new_value=4.5,
                detected_at=now,
            ),
        ]
    )
    await db.commit()

    listed = client.get("/api/v1/guard/competitor-changes?days=30")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    assert body["items"][0]["competitor_name"] == "Rival Coffee"
    assert body["items"][0]["old_value"] == 4.2
    filtered = client.get(
        "/api/v1/guard/competitor-changes?days=30&place_id=place-2"
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 0
