"""External benchmark peer set: dormant without a key, medians when seeded."""
import json
from datetime import datetime, timezone

import pytest
from conftest import TEST_SESSION
from sqlalchemy import func, select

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


@pytest.mark.asyncio
async def test_refresh_detects_hours_photos_and_added_removed_peers(
    db, user_id, monkeypatch
):
    from app.config import settings
    from app.modules.users.models import User

    if await db.get(User, user_id) is None:
        db.add(
            User(
                id=user_id,
                email="competitor-fields@example.com",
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
            "hours": "Mon 9-5 | Tue 9-5",
            "photos_count": 1,
        },
        {
            "place_id": "place-2",
            "name": "B",
            "category": "Cafe",
            "address": "Riyadh",
            "rating": 4.0,
            "review_count": 60,
            "hours": None,
            "photos_count": 0,
        },
    ]

    async def _search(_query, _max_results):
        return [dict(item) for item in payload]

    monkeypatch.setattr("app.modules.analytics.competitors._search_text", _search)
    first = await refresh_external_peers(
        db, user_id, name="Me", address="Riyadh", category="Cafe"
    )
    assert first["changes"] == 0

    payload[:] = [
        {
            **payload[0],
            "hours": "Mon 10-6 | Tue 9-5",
            "photos_count": 3,
        },
        {
            "place_id": "place-3",
            "name": "C",
            "category": "Cafe",
            "address": "Riyadh",
            "rating": 4.5,
            "review_count": 20,
            "hours": "Daily 8-10",
            "photos_count": 4,
        },
    ]
    second = await refresh_external_peers(
        db, user_id, name="Me", address="Riyadh", category="Cafe"
    )
    assert second["inserted"] == 2
    assert second["changes"] == 4
    rows, total = await list_competitor_changes(db, user_id)
    assert total == 4
    fields = sorted(row.field for row in rows)
    assert fields == ["hours", "photos_count", "presence", "presence"]
    presence = [row for row in rows if row.field == "presence"]
    assert {row.label for row in presence} == {
        "Appeared in nearby results",
        "Removed from nearby results",
    }
    snapshots = (
        await db.execute(
            select(CompetitorSnapshot).where(CompetitorSnapshot.user_id == user_id)
        )
    ).scalars().all()
    assert {row.place_id for row in snapshots} == {"place-1", "place-3"}
    updated = next(row for row in snapshots if row.place_id == "place-1")
    assert updated.hours == "Mon 10-6 | Tue 9-5"
    assert updated.photos_count == 3
    peer_set = await get_external_peer_set(db, user_id)
    peer = next(p for p in peer_set["peers"] if p["place_id"] == "place-1")
    assert peer["hours"] == "Mon 10-6 | Tue 9-5"
    assert peer["photos_count"] == 3

    # An empty Places response must not wipe the saved peer set.
    async def _empty(_query, _max_results):
        return []

    monkeypatch.setattr("app.modules.analytics.competitors._search_text", _empty)
    empty = await refresh_external_peers(
        db, user_id, name="Me", address="Riyadh", category="Cafe"
    )
    assert empty["inserted"] == 0
    remaining = (
        await db.execute(
            select(func.count(CompetitorSnapshot.id)).where(
                CompetitorSnapshot.user_id == user_id
            )
        )
    ).scalar_one()
    assert remaining == 2


async def _competitor_channel(db, user_id: str, channel_id: str, location_id: str):
    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token

    db.add(
        Channel(
            id=channel_id,
            user_id=user_id,
            platform="google_reviews",
            platform_user_id="google-account",
            listing_key=location_id,
            display_name="Sayvors Cafe",
            status="active",
            access_token=encrypt_token("access-token"),
            refresh_token=encrypt_token("refresh-token"),
            metadata_json=json.dumps(
                {
                    "location_id": location_id,
                    "address": "Riyadh",
                    "category": "Cafe",
                }
            ),
        )
    )
    await db.commit()


@pytest.mark.asyncio
async def test_scheduled_competitor_refresh_is_budgeted_and_respects_guard_off(
    db, user_id, other_user_id, monkeypatch
):
    from app.config import settings
    from app.modules.analytics import competitor_refresh_worker as worker
    from app.modules.guard.models import GuardState

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")
    monkeypatch.setattr(worker, "async_session", TEST_SESSION)
    monkeypatch.setattr(worker, "_local_cooldowns", {})
    await _competitor_channel(db, user_id, "comp-ch-own", "loc-own")
    await _competitor_channel(db, other_user_id, "comp-ch-paused", "loc-paused")
    db.add(
        GuardState(
            id="gs-comp-paused",
            tenant_id=other_user_id,
            channel_id="comp-ch-paused",
            location_id="loc-paused",
            monitor_enabled=False,
            fields={},
        )
    )
    await db.commit()

    calls: list[str] = []

    async def _fake_search(query, _max_results):
        calls.append(query)
        return [
            {
                "place_id": "place-1",
                "name": "Rival",
                "category": "Cafe",
                "address": "Riyadh",
                "rating": 4.4,
                "review_count": 120,
            },
            {
                "place_id": "place-2",
                "name": "Other",
                "category": "Cafe",
                "address": "Riyadh",
                "rating": 4.1,
                "review_count": 80,
            },
        ]

    monkeypatch.setattr(
        "app.modules.analytics.competitors._search_text", _fake_search
    )
    now = datetime.now(timezone.utc)
    first = await worker.run_competitor_refresh_sweep(
        now=now, limit=10, concurrency=1
    )
    assert first["tenants"] == 2
    assert first["refreshed"] == 1
    assert first["inserted"] == 2
    assert first["skipped"] == 1
    assert first["errors"] == 0
    assert len(calls) == 1
    assert calls[0] == "Cafe near Riyadh"
    own_snapshots = (
        await db.execute(
            select(func.count(CompetitorSnapshot.id)).where(
                CompetitorSnapshot.user_id == user_id
            )
        )
    ).scalar_one()
    assert own_snapshots == 2

    # Second sweep inside the budget/freshness window makes no Places call.
    second = await worker.run_competitor_refresh_sweep(
        now=now, limit=10, concurrency=1
    )
    assert second["refreshed"] == 0
    assert second["skipped"] == 2
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_guard_competitors_refresh_endpoint_saves_peers(
    client, db, user_id, monkeypatch
):
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")
    await _competitor_channel(db, user_id, "comp-ch-api", "loc-api")

    async def _fake_search(_query, _max_results):
        return [
            {
                "place_id": "place-api-1",
                "name": "Rival API",
                "category": "Cafe",
                "address": "Riyadh",
                "rating": 4.6,
                "review_count": 90,
            }
        ]

    monkeypatch.setattr(
        "app.modules.analytics.competitors._search_text", _fake_search
    )
    refreshed = client.post("/api/v1/guard/competitors/refresh")
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["configured"] is True
    assert body["inserted"] == 1
    assert body["changes"] == 0
    assert body["reason"] is None
    stored = (
        await db.execute(
            select(func.count(CompetitorSnapshot.id)).where(
                CompetitorSnapshot.user_id == user_id
            )
        )
    ).scalar_one()
    assert stored == 1
