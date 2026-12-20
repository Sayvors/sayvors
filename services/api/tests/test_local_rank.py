"""Geo-grid rank tracking: grid math, ranking, cap and tenant scoping."""
import json

import pytest

from app.modules.channels.models import Channel
from app.modules.local_rank import service
from app.modules.local_rank.models import LocalRankRun

TENANT = "rank-tenant-1"
OWN_PLACE = "own-place-1"


def _channel(db, *, user_id=TENANT, channel_id="rank-ch", place="own-place-1") -> Channel:
    channel = Channel(
        id=channel_id, user_id=user_id, platform="google_reviews",
        platform_user_id="acc-1", listing_key=f"loc-{channel_id}", status="active",
        display_name="Jubail Branch",
        metadata_json=json.dumps({
            "place_id": place,
            "rank_center": {"lat": 27.0, "lng": 49.65},
            "country": "SA",
        }),
    )
    db.add(channel)
    return channel


def test_grid_points_are_centred_north_up_and_counted():
    points = service.grid_points(27.0, 49.65, 5, radius_m=4000)

    assert len(points) == 25
    center = next(p for p in points if p["row"] == 2 and p["col"] == 2)
    assert center["lat"] == pytest.approx(27.0)
    assert center["lng"] == pytest.approx(49.65)
    # Row 0 is north, col 0 is west.
    north_west = points[0]
    assert north_west["lat"] > 27.0 and north_west["lng"] < 49.65


@pytest.mark.asyncio
async def test_a_run_ranks_every_point_and_summarises(db, monkeypatch):
    from app.modules.analytics.models import CompetitorSnapshot

    channel = _channel(db)
    db.add_all(
        [
            CompetitorSnapshot(
                user_id=TENANT,
                place_id="comp-1",
                name="Rival Coffee",
                source="google_places",
                rating=4.5,
                review_count=100,
            ),
            CompetitorSnapshot(
                user_id="other-tenant",
                place_id="comp-other",
                name="Other Tenant Rival",
                source="google_places",
                rating=4.8,
                review_count=500,
            ),
        ]
    )
    await db.commit()

    async def fake_search(lat, lng, keyword, radius_m, country):
        return ["a", "comp-1", OWN_PLACE, "comp-other", "b"], "places"

    monkeypatch.setattr(service.providers, "search_point", fake_search)

    run = await service.run_grid(db, TENANT, channel, "coffee shop", grid_size=3)

    assert run.status == "done"
    assert run.cost_requests == 9
    assert run.avg_rank == 3.0
    assert run.top3_share == 1.0
    assert run.found_share == 1.0
    assert run.source == "places"
    assert all(p["rank"] == 3 for p in run.points)
    assert run.competitors == [
        {
            "place_id": "comp-1",
            "name": "Rival Coffee",
            "category": None,
        }
    ]
    assert all(p["competitor_ranks"] == {"comp-1": 2} for p in run.points)
    serialized = service.serialize(run)
    assert serialized["competitors"][0]["name"] == "Rival Coffee"


@pytest.mark.asyncio
async def test_not_found_and_failed_points_are_honest(db, monkeypatch):
    channel = _channel(db)
    await db.commit()
    calls = {"n": 0}

    async def fake_search(lat, lng, keyword, radius_m, country):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("blocked")
        return ["a", "b"], "boq"  # the business is absent

    monkeypatch.setattr(service.providers, "search_point", fake_search)

    run = await service.run_grid(db, TENANT, channel, "coffee", grid_size=3)

    assert run.status == "partial"  # one point failed, the rest answered
    assert run.cost_requests == 8
    assert run.found_share == 0.0
    assert run.avg_rank is None
    failed = [p for p in run.points if p.get("error")]
    assert len(failed) == 1


@pytest.mark.asyncio
async def test_the_monthly_request_cap_refuses_before_spending(db, monkeypatch):
    from app.config import settings

    channel = _channel(db)
    await db.commit()
    monkeypatch.setattr(settings, "LOCAL_RANK_MONTHLY_REQUESTS", 4)

    with pytest.raises(ValueError, match="limit"):
        await service.run_grid(db, TENANT, channel, "coffee", grid_size=3)


@pytest.mark.asyncio
async def test_missing_place_id_is_a_clear_error(db):
    channel = _channel(db, place="")
    channel.metadata_json = json.dumps({"rank_center": {"lat": 27.0, "lng": 49.65}})
    await db.commit()

    with pytest.raises(ValueError, match="place id"):
        await service.run_grid(db, TENANT, channel, "coffee")


@pytest.mark.asyncio
async def test_rank_endpoints_are_tenant_scoped(client, db, user_id, other_user_id, monkeypatch):
    own = _channel(db, user_id=user_id, channel_id="rank-own")
    _channel(db, user_id=other_user_id, channel_id="rank-other")
    await db.commit()

    async def fake_search(lat, lng, keyword, radius_m, country):
        return [OWN_PLACE], "places"

    monkeypatch.setattr(service.providers, "search_point", fake_search)

    created = client.post(
        "/api/v1/local-rank/runs",
        json={"channel_id": "rank-own", "keyword": "coffee shop", "grid_size": 3},
    )
    assert created.status_code == 200, created.text
    assert created.json()["avg_rank"] == 1.0
    assert created.json()["month_requests"] == 9

    listed = client.get("/api/v1/local-rank/runs?channel_id=rank-own")
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    # Another tenant's channel is a 404, never a silent run.
    foreign = client.post(
        "/api/v1/local-rank/runs",
        json={"channel_id": "rank-other", "keyword": "coffee", "grid_size": 3},
    )
    assert foreign.status_code == 404
    assert client.get(
        "/api/v1/local-rank/runs?channel_id=rank-other"
    ).status_code == 404
