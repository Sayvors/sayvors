"""Cross-tenant place cache: one fetch, shared freshness, safe failures.

The cost contract is the point of these tests: two tenants that saved the same
Google place must produce one provider call, and a failed refresh must never
destroy the last good payload.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.benchmark import place_cache, scraper, service
from app.modules.benchmark.models import BenchmarkPlace, BenchmarkPlaceCache

TENANT_A = "11111111-1111-1111-1111-111111111111"
TENANT_B = "22222222-2222-2222-2222-222222222222"


def _details(place_id: str, rating: float = 4.7) -> dict:
    return {
        "place_id": place_id,
        "name": "Shared Cafe",
        "address": "Riyadh",
        "rating": rating,
        "review_count": 321,
        "reviews": [{"rating": 5, "text": "great", "publish_time": None}],
    }


async def _save(db, tenant: str, place_id: str) -> None:
    await service.save_place(db, tenant, place_id=place_id, label=place_id)
    await db.commit()


@pytest.mark.asyncio
async def test_refresh_returns_404_when_saved_row_deleted_mid_fetch(db, monkeypatch):
    """Deleting a saved place while its Sync is in flight must not 500."""
    from types import SimpleNamespace

    from fastapi import HTTPException
    from sqlalchemy import delete

    from app.modules.benchmark import router

    await _save(db, TENANT_A, "shared-delete-race")
    ctx = SimpleNamespace(
        user=SimpleNamespace(id=TENANT_A, tenant_id=None),
        tenant_id=TENANT_A,
    )

    async def _allow(*_args, **_kwargs):
        return None

    async def _bump(*_args, **_kwargs):
        return None

    async def _delete_then_return(_db, **_kwargs):
        await _db.execute(
            delete(BenchmarkPlace).where(
                BenchmarkPlace.tenant_id == TENANT_A,
                BenchmarkPlace.place_id == "shared-delete-race",
            )
        )
        await _db.commit()
        return {}, "fetched"

    monkeypatch.setattr(router, "check_feature", _allow)
    monkeypatch.setattr(router.focused_keywords, "bump_version", _bump)
    monkeypatch.setattr(place_cache, "ensure_details", _delete_then_return)

    with pytest.raises(HTTPException) as exc_info:
        await router.refresh_place("shared-delete-race", ctx, db)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_one_fetch_is_shared_by_every_tenant(db, monkeypatch):
    await _save(db, TENANT_A, "shared-1")
    await _save(db, TENANT_B, "shared-1")
    config = await service.get_config(db)

    calls: list[str] = []

    async def fake(source, place_id, **kwargs):
        calls.append(place_id)
        return _details(place_id)

    monkeypatch.setattr(place_cache.provider, "get_details", fake)

    _, state = await place_cache.ensure_details(
        db, place_id="shared-1", maps_url=None, config=config, force=True
    )
    assert state == "fetched"
    assert calls == ["shared-1"]

    # The second tenant lands inside the manual guard and reuses the payload.
    _, state = await place_cache.ensure_details(
        db, place_id="shared-1", maps_url=None, config=config, force=True
    )
    assert state == "cache"
    assert calls == ["shared-1"]

    rows = (
        await db.execute(
            select(BenchmarkPlace).where(BenchmarkPlace.place_id == "shared-1")
        )
    ).scalars().all()
    assert len(rows) == 2
    assert {row.rating for row in rows} == {4.7}
    assert {row.review_count for row in rows} == {321}
    assert all(row.fetched_at is not None for row in rows)
    assert all(row.last_scrape_error is None for row in rows)


@pytest.mark.asyncio
async def test_worker_fetches_a_shared_place_once_for_all_tenants(db, monkeypatch):
    from app.modules.benchmark import places

    config = await service.get_config(db)
    config.source = "google_places"
    await db.commit()
    monkeypatch.setattr(places, "configured", lambda: True)

    await _save(db, TENANT_A, "shared-2")
    await _save(db, TENANT_B, "shared-2")

    calls: list[str] = []

    async def fake(source, place_id, **kwargs):
        calls.append(place_id)
        return _details(place_id, rating=4.4)

    monkeypatch.setattr(place_cache.provider, "get_details", fake)

    result = await scraper.refresh_due_places()

    assert calls == ["shared-2"]
    assert result["scraped"] == 1
    assert result["due"] == 1
    rows = (
        await db.execute(
            select(BenchmarkPlace).where(BenchmarkPlace.place_id == "shared-2")
        )
    ).scalars().all()
    assert {row.rating for row in rows} == {4.4}


@pytest.mark.asyncio
async def test_failed_refresh_keeps_the_last_good_payload(db, monkeypatch):
    await _save(db, TENANT_A, "shared-3")
    config = await service.get_config(db)
    config.manual_refresh_guard_seconds = 0
    await db.commit()

    source, window, language = place_cache.variant(config)

    async def ok(source_name, place_id, **kwargs):
        return _details(place_id, rating=4.9)

    monkeypatch.setattr(place_cache.provider, "get_details", ok)
    first = datetime.now(timezone.utc)
    await place_cache.ensure_details(
        db, place_id="shared-3", maps_url=None, config=config, force=True, now=first
    )

    async def boom(source_name, place_id, **kwargs):
        from app.modules.benchmark import places

        raise places.PlacesError("provider down", 502)

    monkeypatch.setattr(place_cache.provider, "get_details", boom)
    with pytest.raises(Exception):
        await place_cache.ensure_details(
            db,
            place_id="shared-3",
            maps_url=None,
            config=config,
            force=True,
            now=first + timedelta(seconds=1),
        )

    entry = await place_cache.get_entry(db, "shared-3", source, window, language)
    assert entry is not None
    assert entry.payload is not None
    assert entry.payload["rating"] == 4.9
    assert entry.last_error and "provider down" in entry.last_error


@pytest.mark.asyncio
async def test_unchanged_payload_still_hydrates_a_new_tenant_row(db, monkeypatch):
    await _save(db, TENANT_A, "shared-4")
    config = await service.get_config(db)

    async def fake(source, place_id, **kwargs):
        return _details(place_id, rating=4.3)

    monkeypatch.setattr(place_cache.provider, "get_details", fake)
    await place_cache.ensure_details(
        db, place_id="shared-4", maps_url=None, config=config, force=True
    )

    # A tenant saving the same place later must get the shared payload without
    # another provider call.
    await _save(db, TENANT_B, "shared-4")
    _, state = await place_cache.ensure_details(
        db, place_id="shared-4", maps_url=None, config=config, force=True
    )
    assert state == "cache"

    late = (
        await db.execute(
            select(BenchmarkPlace).where(
                BenchmarkPlace.tenant_id == TENANT_B,
                BenchmarkPlace.place_id == "shared-4",
            )
        )
    ).scalar_one()
    assert late.rating == 4.3
    assert late.fetched_at is not None
