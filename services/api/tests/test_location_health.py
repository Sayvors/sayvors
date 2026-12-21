"""Profile health score: deterministic checks, shapes, tenant scoping."""
import pytest

from app.modules.locations import health
from app.modules.locations.health import evaluate

PERFECT = {
    "name": "Sayvors Jubail",
    "address": "King Fahd Rd, Jubail",
    "phone": "+966500000000",
    "website": "https://sayvors.com",
    "description": "x" * 120,
    "categories": {"primary": "Coffee shop", "additional": ["Cafe"]},
    "hours": {"regular": {d: {"open": "09:00", "close": "22:00"} for d in health._DAYS}},
    "services": 4,
    "attributes": {"outdoor_seating": True, "wheelchair": True, "wifi": True},
    "media": 6,
    "recent_posts": 2,
}


def _by_key(result: dict) -> dict:
    return {c["key"]: c for c in result["checks"]}


def test_a_complete_profile_scores_100_excellent():
    result = evaluate("loc-1", PERFECT)
    assert result["score"] == 100
    assert result["grade"] == "excellent"
    assert result["counts"] == {"ok": 11, "warn": 0, "missing": 0}


def test_an_empty_profile_scores_zero_and_lists_the_heaviest_fixes_first():
    result = evaluate("loc-1", {})
    assert result["score"] == 0
    assert result["grade"] == "poor"
    # Missing checks first, heaviest weight first.
    first = result["checks"][0]
    assert first["status"] == "missing"
    assert first["max_points"] == 10
    assert all(c["status"] == "missing" for c in result["checks"])


def test_warnings_earn_half_and_are_reported_honestly():
    facts = {
        **PERFECT,
        "description": "short bio",
        "hours": {"regular": {"Monday": {"open": "09:00", "close": "17:00"}}},
        "services": 1,
        "media": 2,
    }
    result = evaluate("loc-1", facts)
    checks = _by_key(result)
    assert checks["description"]["status"] == "warn"
    assert checks["description"]["points"] == 5
    assert checks["hours"]["status"] == "warn"
    assert checks["hours"]["detail"] == "1/7 days"
    assert checks["services"]["status"] == "warn"
    assert checks["media"]["status"] == "warn"
    assert result["score"] == 100 - 5 - 5 - 4 - 5  # description, hours, services, media


def test_googles_own_shapes_are_understood():
    facts = {
        **PERFECT,
        "categories": {
            "primaryCategory": {"name": "Coffee shop"},
            "additionalCategories": [{"name": "Cafe"}],
        },
        "hours": {
            "regular": [
                {"openDay": day.upper(), "openTime": "0900"} for day in health._DAYS
            ]
        },
    }
    checks = _by_key(evaluate("loc-1", facts))
    assert checks["categories"]["status"] == "ok"
    # Google's uppercase period day names are normalized, not dropped.
    assert checks["hours"]["status"] == "ok"


def test_explicitly_closed_days_count_as_configured_hours():
    hours = {
        "regular": {
            day: (
                {"open": "09:00", "close": "17:00", "closed": False}
                if day not in ("Friday", "Saturday")
                else {"open": "", "close": "", "closed": True}
            )
            for day in health._DAYS
        }
    }
    result = evaluate("loc-1", {**PERFECT, "hours": hours})
    assert _by_key(result)["hours"]["status"] == "ok"


@pytest.mark.asyncio
async def test_health_reads_saved_profile_and_live_google_attributes(
    client, db, user_id, monkeypatch
):
    from app.modules.channels.models import Channel
    from app.modules.locations import google_status
    from app.modules.locations.models import LocationProfile

    db.add(Channel(
        id="ch-health-profile", user_id=user_id, platform="google_reviews",
        platform_user_id="acc-1", listing_key="loc-1", status="active",
        display_name="Saved Branch",
        metadata_json=(
            '{"location_id": "loc-1", "address": "King Fahd Rd", '
            '"phone": "+966500000000", "website": "https://sayvors.com"}'
        ),
    ))
    db.add(LocationProfile(
        user_id=user_id,
        listing_id="loc-1",
        description="x" * 120,
        categories={"primary": "Coffee shop", "additional": ["Cafe"]},
        hours={
            "regular": {
                day: (
                    {"open": "09:00", "close": "17:00", "closed": False}
                    if day not in ("Friday", "Saturday")
                    else {"open": "", "close": "", "closed": True}
                )
                for day in health._DAYS
            }
        },
        attributes={},
    ))

    async def _snap(channel, listing_id, *, force=False):
        return {
            "source": "cache",
            "current": {
                "attributes": {
                    "url_twitter": "http://x.com/sayvors",
                    "url_linkedin": "https://linkedin.com/company/sayvors",
                    "url_facebook": "https://facebook.com/sayvors",
                    "url_instagram": "https://instagram.com/sayvors",
                }
            },
        }

    monkeypatch.setattr(google_status, "snapshot", _snap)
    await db.commit()

    res = client.get("/api/v1/locations/loc-1/health")
    assert res.status_code == 200, res.text
    checks = _by_key(res.json())
    assert checks["attributes"]["status"] == "ok"
    assert checks["attributes"]["points"] == 8
    assert checks["hours"]["status"] == "ok"
    assert checks["categories"]["status"] == "ok"
    assert checks["description"]["status"] == "ok"


@pytest.mark.asyncio
async def test_health_attributes_follow_google_not_local_fallback(
    client, db, user_id, monkeypatch
):
    """Local saved attributes never stand in for what Google actually shows."""
    from app.modules.channels.models import Channel
    from app.modules.locations import google_status
    from app.modules.locations.models import LocationProfile

    db.add(Channel(
        id="ch-health-attr-source", user_id=user_id, platform="google_reviews",
        platform_user_id="acc-1", listing_key="loc-1", status="active",
        display_name="Attribute Branch",
        metadata_json='{"location_id": "loc-1"}',
    ))
    db.add(LocationProfile(
        user_id=user_id,
        listing_id="loc-1",
        attributes={
            "has_wheelchair_accessible_entrance": "yes",
            "wi_fi": "free_wi_fi",
            "pay_credit_card": "yes",
        },
    ))

    async def _snap(channel, listing_id, *, force=False):
        return {
            "source": "cache",
            "current": {"attributes": {"url_twitter": "http://x.com/sayvors"}},
        }

    monkeypatch.setattr(google_status, "snapshot", _snap)
    await db.commit()

    res = client.get("/api/v1/locations/loc-1/health")
    assert res.status_code == 200, res.text
    check = _by_key(res.json())["attributes"]
    assert check["status"] == "warn"
    assert check["points"] == 4
    assert check["detail"] == "1 set"


def test_grade_bands():
    assert health.grade_for(100) == "excellent"
    assert health.grade_for(85) == "excellent"
    assert health.grade_for(84) == "good"
    assert health.grade_for(70) == "good"
    assert health.grade_for(50) == "fair"
    assert health.grade_for(49) == "poor"


@pytest.mark.asyncio
async def test_health_endpoint_is_tenant_scoped(client, db, user_id, other_user_id):
    from app.modules.channels.models import BusinessService, Channel

    channel = Channel(
        id="ch-health", user_id=user_id, platform="google_reviews",
        platform_user_id="acc-1", listing_key="loc-1", status="active",
        display_name="Jubail Branch",
        metadata_json=(
            '{"location_id": "loc-1", "address": "King Fahd Rd", "phone": "+966500000000", '
            '"website": "https://sayvors.com", "description": "' + "x" * 120 + '", '
            '"categories": {"primary": "Coffee shop", "additional": ["Cafe"]}, '
            '"hours": {"regular": {"Monday": {"open": "09:00"}}}}'
        ),
    )
    db.add(channel)
    db.add_all([
        BusinessService(channel_id=channel.id, name=f"Service {i}")
        for i in range(3)
    ])
    db.add(Channel(
        id="ch-health-other", user_id=other_user_id, platform="google_reviews",
        platform_user_id="acc-2", listing_key="loc-other", status="active",
    ))
    await db.commit()

    res = client.get("/api/v1/locations/loc-1/health")
    assert res.status_code == 200, res.text
    body = res.json()
    assert 0 < body["score"] < 100
    assert body["checks"][0]["status"] in ("missing", "warn")
    assert _by_key(body)["services"]["status"] == "ok"

    # Another tenant's listing is invisible.
    assert client.get("/api/v1/locations/loc-other/health").status_code == 404
