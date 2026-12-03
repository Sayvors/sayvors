"""Focused keyword radar: selection, dedupe, cap and aggregation (no network)."""
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.modules.benchmark import focused_keywords, service


async def _set_topics(db, tenant_id: str, place_id: str, topics: list[dict]) -> None:
    await service.save_place(db, tenant_id, place_id=place_id, label=place_id)
    row = await service.get_saved(db, tenant_id, place_id)
    assert row is not None
    row.review_topics = topics
    await db.commit()


@pytest.mark.asyncio
async def test_add_list_dedupe_and_remove(db, user_id):
    added = await focused_keywords.add_keyword(db, user_id, "Parking")
    assert added["keyword"] == "Parking"

    # Case-insensitive duplicate.
    with pytest.raises(focused_keywords.FocusedKeywordError):
        await focused_keywords.add_keyword(db, user_id, "parking")

    # Arabic variants normalize to the same key (ة -> ه).
    await focused_keywords.add_keyword(db, user_id, "خدمة")
    with pytest.raises(focused_keywords.FocusedKeywordError):
        await focused_keywords.add_keyword(db, user_id, "خدمه")

    rows = await focused_keywords.list_keywords(db, user_id)
    assert [row["keyword"] for row in rows] == ["Parking", "خدمة"]

    assert await focused_keywords.remove_keyword(db, user_id, rows[0]["id"]) is True
    assert await focused_keywords.remove_keyword(db, user_id, rows[0]["id"]) is False
    assert len(await focused_keywords.list_keywords(db, user_id)) == 1


@pytest.mark.asyncio
async def test_cap_is_ten(db, user_id):
    for i in range(focused_keywords.MAX_FOCUSED_KEYWORDS):
        await focused_keywords.add_keyword(db, user_id, f"topic {i}")
    with pytest.raises(focused_keywords.FocusedKeywordError, match="radar"):
        await focused_keywords.add_keyword(db, user_id, "one more")


@pytest.mark.asyncio
async def test_insights_aggregate_across_locations(db, user_id):
    await _set_topics(
        db,
        user_id,
        "focused-a",
        [
            {
                "id": "t1",
                "keyword": "parking",
                "total": 10,
                "positive": 7,
                "neutral": 2,
                "negative": 1,
                "classified": "model",
            },
            {
                "id": "t2",
                "keyword": "service",
                "total": 4,
                "positive": 1,
                "neutral": 1,
                "negative": 2,
                "classified": "model",
            },
        ],
    )
    await _set_topics(
        db,
        user_id,
        "focused-b",
        [
            {
                "id": "t3",
                "keyword": "parking",
                "total": 5,
                "positive": 2,
                "neutral": 2,
                "negative": 1,
                "classified": "model",
            }
        ],
    )

    await focused_keywords.add_keyword(db, user_id, "parking")
    await focused_keywords.add_keyword(db, user_id, "service")

    rows = {row["keyword"]: row for row in await focused_keywords.insights(db, user_id)}
    assert rows["parking"]["total"] == 15
    assert rows["parking"]["positive"] == 9
    assert rows["parking"]["neutral"] == 4
    assert rows["parking"]["negative"] == 2
    assert rows["parking"]["locations"] == 2
    assert rows["service"]["total"] == 4
    assert rows["service"]["locations"] == 1


@pytest.mark.asyncio
async def test_insights_ignores_sentinel_and_other_tenants(db, user_id, other_user_id):
    # The worker writes this sentinel for a place with no matched topics.
    await _set_topics(
        db,
        user_id,
        "focused-empty",
        [{"classified": "model", "_sentinel": "no_matches"}],
    )
    await _set_topics(
        db,
        other_user_id,
        "focused-other",
        [
            {
                "id": "t9",
                "keyword": "parking",
                "total": 99,
                "positive": 99,
                "neutral": 0,
                "negative": 0,
                "classified": "model",
            }
        ],
    )

    await focused_keywords.add_keyword(db, user_id, "parking")
    rows = await focused_keywords.insights(db, user_id)
    assert rows[0]["total"] == 0
    assert rows[0]["locations"] == 0


@pytest.mark.asyncio
async def test_insights_without_keywords_is_empty(db, user_id):
    assert await focused_keywords.insights(db, user_id) == []


# -- HTTP surface -------------------------------------------------------------

@pytest.mark.asyncio
async def test_focused_keywords_http_surface(client, db, user_id):
    # The client acts as the user_id tenant.
    res = client.post("/api/v1/benchmark/focused-keywords", json={"keyword": "parking"})
    assert res.status_code == 201, res.text
    keyword_id = res.json()["id"]

    res = client.get("/api/v1/benchmark/focused-keywords")
    assert res.status_code == 200
    assert [row["keyword"] for row in res.json()] == ["parking"]

    # A second identical keyword is rejected rather than silently duplicated.
    res = client.post("/api/v1/benchmark/focused-keywords", json={"keyword": "Parking"})
    assert res.status_code == 422

    # One character fails request validation before the service runs.
    res = client.post("/api/v1/benchmark/focused-keywords", json={"keyword": "x"})
    assert res.status_code == 422

    res = client.get("/api/v1/benchmark/focused-keywords/insights")
    assert res.status_code == 200
    assert res.json()[0]["keyword"] == "parking"

    res = client.get("/api/v1/benchmark/focused-keywords/available")
    assert res.status_code == 200
    assert isinstance(res.json(), list)

    res = client.delete(f"/api/v1/benchmark/focused-keywords/{keyword_id}")
    assert res.status_code == 200
    assert res.json()["deleted"] is True

    res = client.delete(f"/api/v1/benchmark/focused-keywords/{keyword_id}")
    assert res.status_code == 404
