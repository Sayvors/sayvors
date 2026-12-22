"""Sayvors-hosted review landing page: public flow + tenant feedback."""
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.modules.analytics.models import ReviewRequest, ReviewResponse
from app.modules.analytics.review_landing import (
    build_review_suggestions,
    is_safe_google_url,
)
from app.modules.analytics.review_requests import (
    review_share_link,
    review_share_token,
)
from app.modules.channels.models import Channel
from app.modules.channels.service import decrypt_message_content
from app.modules.locations.models import LocationBusinessOverride
from app.modules.media.models import LocationMedia
from app.modules.users.models import User

GOOGLE_URL = "https://search.google.com/local/writereview?placeid=ChIJaster"


async def _seed_landing(
    db,
    *,
    tenant_id: str,
    token: str | None = None,
    review_url: str | None = GOOGLE_URL,
    with_image: bool = True,
):
    token = token or f"tok-{uuid.uuid4().hex[:12]}"
    if await db.get(User, tenant_id) is None:
        db.add(User(
            id=tenant_id,
            first_name="A",
            last_name="B",
            email=f"{tenant_id}@example.com",
            password_hash="x",
        ))
        await db.flush()
    existing_channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "google_reviews",
            ).limit(1)
        )
    ).scalar_one_or_none()
    if existing_channel is None:
        channel_id = f"chan-review-{uuid.uuid4().hex[:8]}"
        db.add(Channel(
            id=channel_id,
            user_id=tenant_id,
            platform="google_reviews",
            platform_user_id="accounts/1",
            display_name="Google Provider Name",
            status="active",
            metadata_json=json.dumps({
                "location_id": "location-1",
                "place_id": "ChIJaster",
                "maps_url": "https://maps.google.com/?cid=123",
                "address": "Olaya St, Riyadh",
                "category": "Coffee shop",
            }),
        ))
        await db.flush()
        db.add(LocationBusinessOverride(
            id=f"override-{uuid.uuid4().hex[:8]}",
            user_id=tenant_id,
            listing_id="location-1",
            name="Aster Coffee",
            source="edited",
        ))
        if with_image:
            db.add(LocationMedia(
                id=f"media-{uuid.uuid4().hex[:8]}",
                user_id=tenant_id,
                listing_id="location-1",
                image_url="https://cdn.example.com/aster-cover.jpg",
                type="PHOTO",
                category="COVER",
                publish_method="gallery",
                status="published",
                is_cover=True,
            ))
    else:
        channel_id = existing_channel.id
    request_id = f"req-{uuid.uuid4().hex[:8]}"
    db.add(ReviewRequest(
        id=request_id,
        user_id=tenant_id,
        channel_id=channel_id,
        contact="+966500000001",
        contact_name="Sara",
        channel="whatsapp",
        trigger="manual",
        status="sent",
        token=token,
        review_url=review_url,
        sent_at=datetime.now(timezone.utc),
    ))
    await db.commit()
    return request_id, token, channel_id


async def _response_for(db, request_id: str) -> ReviewResponse | None:
    db.expire_all()
    return (
        await db.execute(
            select(ReviewResponse).where(
                ReviewResponse.review_request_id == request_id
            )
        )
    ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_known_contact_name_is_never_overwritten_by_public_name(
    client, db, user_id
):
    request_id, token, _ = await _seed_landing(db, tenant_id=user_id)

    resp = client.post(
        f"/api/v1/review-landing/{token}/rating",
        json={"rating": 4, "name": "Someone Else"},
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    row = await db.get(ReviewRequest, request_id)
    assert row.contact_name == "Sara"


@pytest.mark.asyncio
async def test_public_landing_returns_location_details_and_marks_click(
    client, db, user_id
):
    request_id, token, _ = await _seed_landing(db, tenant_id=user_id)

    resp = client.get(f"/api/v1/review-landing/{token}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {
        "business_name": "Aster Coffee",
        "location": "Olaya St, Riyadh",
        "category": "Coffee shop",
        "image_url": "https://cdn.example.com/aster-cover.jpg",
    }

    db.expire_all()
    row = await db.get(ReviewRequest, request_id)
    assert row.clicked_at is not None
    assert row.status == "clicked"
    # Public payload never exposes the customer's contact details or token.
    assert "contact" not in body and "token" not in body

    missing = client.get("/api/v1/review-landing/not-a-real-token")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_five_star_rating_returns_suggestions_and_google_redirect(
    client, db, user_id
):
    request_id, token, _ = await _seed_landing(db, tenant_id=user_id)

    resp = client.post(
        f"/api/v1/review-landing/{token}/rating", json={"rating": 5}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["mode"] == "google"
    assert body["google_review_url"] == GOOGLE_URL
    assert len(body["suggestions"]) == 3
    assert all(s["tag"] and s["text"] for s in body["suggestions"])
    assert "Aster Coffee" in body["suggestions"][0]["text"]

    response = await _response_for(db, request_id)
    assert response is not None and response.rating == 5
    assert response.feedback_encrypted is None

    # Re-rating is an upsert, never a second row.
    again = client.post(
        f"/api/v1/review-landing/{token}/rating", json={"rating": 4}
    )
    assert again.status_code == 200
    assert again.json()["mode"] == "google"
    db.expire_all()
    count = (
        await db.execute(
            select(func.count()).select_from(ReviewResponse).where(
                ReviewResponse.review_request_id == request_id
            )
        )
    ).scalar()
    assert count == 1
    response = await _response_for(db, request_id)
    assert response.rating == 4

    redirect = client.get(
        f"/api/v1/review-landing/{token}/google", follow_redirects=False
    )
    assert redirect.status_code == 302
    assert redirect.headers["location"] == GOOGLE_URL
    response = await _response_for(db, request_id)
    assert response.google_clicked_at is not None


@pytest.mark.asyncio
async def test_two_star_feedback_encrypted_and_never_google_redirects(
    client, db, user_id
):
    request_id, token, _ = await _seed_landing(db, tenant_id=user_id)

    rating = client.post(
        f"/api/v1/review-landing/{token}/rating", json={"rating": 2}
    )
    assert rating.status_code == 200
    assert rating.json() == {
        "mode": "feedback",
        "suggestions": [],
        "google_review_url": None,
    }
    # A 1-2 star response must not be eligible for the Google handoff.
    blocked = client.get(
        f"/api/v1/review-landing/{token}/google", follow_redirects=False
    )
    assert blocked.status_code == 404

    message = "The flat white was cold and we waited twenty minutes."
    fb = client.post(
        f"/api/v1/review-landing/{token}/feedback",
        json={"rating": 2, "message": f"  {message}  "},
    )
    assert fb.status_code == 200, fb.text
    assert fb.json() == {"status": "received"}

    response = await _response_for(db, request_id)
    assert response is not None and response.rating == 2
    assert response.feedback_submitted_at is not None
    assert response.feedback_encrypted
    assert "flat white" not in response.feedback_encrypted
    assert decrypt_message_content(response.feedback_encrypted) == message

    # Feedback schema only accepts 1-2 stars and non-empty text.
    assert client.post(
        f"/api/v1/review-landing/{token}/feedback",
        json={"rating": 3, "message": "not allowed"},
    ).status_code == 422
    assert client.post(
        f"/api/v1/review-landing/{token}/feedback",
        json={"rating": 1, "message": "    "},
    ).status_code == 422

    # Moving to 3+ stars clears the old private note and unlocks Google.
    upgraded = client.post(
        f"/api/v1/review-landing/{token}/rating", json={"rating": 5}
    )
    assert upgraded.status_code == 200
    response = await _response_for(db, request_id)
    assert response.rating == 5
    assert response.feedback_encrypted is None
    assert response.feedback_submitted_at is None


@pytest.mark.asyncio
async def test_unsafe_stored_review_url_falls_back_to_safe_google_search(
    client, db, user_id
):
    token = f"tok-{uuid.uuid4().hex[:12]}"
    await _seed_landing(
        db,
        tenant_id=user_id,
        token=token,
        review_url="javascript:alert(1)",
    )

    resp = client.post(
        f"/api/v1/review-landing/{token}/rating", json={"rating": 5}
    )
    assert resp.status_code == 200
    target = resp.json()["google_review_url"]
    assert target.startswith("https://www.google.com/maps/search/?api=1&query=")
    assert "javascript:" not in target
    assert is_safe_google_url(target) is True


def test_google_url_allowlist_and_suggestions():
    assert is_safe_google_url("https://search.google.com/local/writereview?placeid=x")
    assert is_safe_google_url("https://maps.google.com/?cid=1")
    assert is_safe_google_url("https://google.co.uk/maps")
    assert is_safe_google_url("https://g.page/aster/review")
    assert is_safe_google_url("https://maps.app.goo.gl/abc")
    assert not is_safe_google_url("http://maps.google.com/?cid=1")
    assert not is_safe_google_url("https://evil.example/maps")
    assert not is_safe_google_url("javascript:alert(1)")
    assert not is_safe_google_url(None)

    assert build_review_suggestions(1, "Aster Coffee") == []
    assert build_review_suggestions(2, "Aster Coffee") == []
    for rating in (3, 4, 5):
        items = build_review_suggestions(rating, "Aster Coffee")
        assert len(items) == 3
        assert all("Aster Coffee" in item["text"] for item in items)


@pytest.mark.asyncio
async def test_tenant_feedback_list_is_scoped_and_summarised(
    client, db, user_id, other_user_id
):
    _, token_a, channel_a = await _seed_landing(
        db, tenant_id=user_id, token=f"tok-{uuid.uuid4().hex[:10]}"
    )
    _, token_b, _ = await _seed_landing(
        db, tenant_id=user_id, token=f"tok-{uuid.uuid4().hex[:10]}"
    )
    _, token_other, _ = await _seed_landing(
        db, tenant_id=other_user_id, token=f"tok-{uuid.uuid4().hex[:10]}"
    )

    assert client.post(
        f"/api/v1/review-landing/{token_a}/rating", json={"rating": 5}
    ).status_code == 200
    assert client.post(
        f"/api/v1/review-landing/{token_b}/rating", json={"rating": 2}
    ).status_code == 200
    assert client.post(
        f"/api/v1/review-landing/{token_b}/feedback",
        json={"rating": 2, "message": "Lovely staff but the order took long."},
    ).status_code == 200
    assert client.post(
        f"/api/v1/review-landing/{token_other}/rating", json={"rating": 1}
    ).status_code == 200

    resp = client.get("/api/v1/analytics/review-feedback")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert {item["rating"] for item in body["items"]} == {2, 5}
    assert all(item["review_request_id"] for item in body["items"])
    summary = body["summary"]
    assert summary["total_responses"] == 2
    assert summary["feedback_count"] == 1
    assert summary["google_click_count"] == 0
    assert summary["average_rating"] == 3.5
    assert summary["rating_counts"] == {
        "1": 0, "2": 1, "3": 0, "4": 0, "5": 1,
    }
    assert any(
        item["feedback"] == "Lovely staff but the order took long."
        for item in body["items"]
    )
    assert all(item["rating"] != 1 for item in body["items"])

    filtered = client.get("/api/v1/analytics/review-feedback?rating=2")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["rating"] == 2

    by_channel = client.get(
        f"/api/v1/analytics/review-feedback?channel_id={channel_a}"
    )
    assert by_channel.status_code == 200
    assert by_channel.json()["total"] == 2
    assert {item["rating"] for item in by_channel.json()["items"]} == {2, 5}


@pytest.mark.asyncio
async def test_public_share_link_mints_per_visitor_sessions(
    client, db, user_id
):
    from app.config import settings

    _, _, channel_id = await _seed_landing(db, tenant_id=user_id)
    token = review_share_token(channel_id, user_id, "Aster Coffee")
    assert token and len(token) <= 64
    assert token.startswith("aster-coffee~")
    link = review_share_link(channel_id, user_id, "Aster Coffee")
    assert link == f"{settings.FRONTEND_URL.rstrip('/')}/review/{token}"

    first = client.get(f"/api/v1/review-landing/{token}")
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["business_name"] == "Aster Coffee"
    session_one = first_body.get("session_token")
    assert session_one and session_one != token
    assert client.post(
        f"/api/v1/review-landing/{session_one}/rating",
        json={"rating": 5, "name": "Omar"},
    ).status_code == 200

    # A second friend opening the same shared URL gets their own response row.
    second = client.get(f"/api/v1/review-landing/{token}")
    assert second.status_code == 200, second.text
    session_two = second.json().get("session_token")
    assert session_two and session_two != session_one
    assert client.post(
        f"/api/v1/review-landing/{session_two}/rating", json={"rating": 2}
    ).status_code == 200
    assert client.post(
        f"/api/v1/review-landing/{session_two}/feedback",
        json={"rating": 2, "message": "The queue took too long."},
    ).status_code == 200

    db.expire_all()
    share_rows = list(
        (
            await db.execute(
                select(ReviewRequest).where(
                    ReviewRequest.user_id == user_id,
                    ReviewRequest.trigger == "share",
                )
            )
        ).scalars().all()
    )
    assert len(share_rows) == 2
    assert {row.token for row in share_rows} == {session_one, session_two}
    assert all(
        row.channel == "link"
        and row.channel_id == channel_id
        and row.status == "clicked"
        and row.clicked_at is not None
        for row in share_rows
    )
    response_count = (
        await db.execute(
            select(func.count())
            .select_from(ReviewResponse)
            .where(ReviewResponse.user_id == user_id)
        )
    ).scalar()
    assert response_count == 2
    named_request = (
        await db.execute(
            select(ReviewRequest).where(ReviewRequest.token == session_one)
        )
    ).scalar_one()
    assert named_request.contact_name == "Omar"

    feedback = client.get("/api/v1/analytics/review-feedback?rating=5")
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["items"][0]["contact_name"] == "Omar"

    # A forged/tampered share token reveals nothing.
    forged = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert client.get(f"/api/v1/review-landing/{forged}").status_code == 404


def test_share_token_is_readable_and_legacy_tokens_stay_decodable():
    from app.modules.analytics.review_requests import (
        _legacy_review_share_token,
        review_share_channel_id,
    )

    uuid_channel = "1f5a504f-d3f7-4dc6-8064-f0d441a531d2"
    readable = review_share_token(uuid_channel, "user-1", "Aster Coffee — Olaya")
    assert readable and readable.startswith("aster-coffee-olaya~u")
    assert len(readable) <= 64
    assert review_share_channel_id(readable) == uuid_channel

    legacy = _legacy_review_share_token(uuid_channel, "user-1")
    assert legacy and legacy.startswith("rs.")
    assert review_share_channel_id(legacy) == uuid_channel


@pytest.mark.asyncio
async def test_record_review_request_accepts_instagram_and_facebook_channels(
    client, db, user_id
):
    from app.modules.analytics.models import ReviewCampaign

    _, _, channel_id = await _seed_landing(db, tenant_id=user_id)
    today = datetime.now(timezone.utc).date()
    db.add(
        ReviewCampaign(
            tenant_id=user_id,
            name="Social asks",
            from_date=today,
            to_date=today,
            status="active",
        )
    )
    await db.commit()

    for channel, contact, name in (
        ("instagram", "igsid-1", "Lina"),
        ("facebook", "psid-1", "Omar"),
    ):
        resp = client.post(
            "/api/v1/analytics/review-requests",
            json={
                "channel_id": channel_id,
                "channel": channel,
                "contact": contact,
                "contact_name": name,
                "trigger": "manual",
                "deliver": False,
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["channel"] == channel
        assert resp.json()["link"]


@pytest.mark.asyncio
async def test_failed_channel_send_endpoint_marks_request_and_is_tenant_scoped(
    client, db, user_id, other_user_id
):
    now = datetime.now(timezone.utc)
    db.add_all([
        ReviewRequest(
            id="req-fail-one",
            user_id=user_id,
            contact="ig-user-1",
            channel="instagram",
            trigger="manual",
            status="sent",
            token="tok-fail-one",
            sent_at=now,
        ),
        ReviewRequest(
            id="req-fail-other",
            user_id=other_user_id,
            contact="ig-user-2",
            channel="instagram",
            trigger="manual",
            status="sent",
            token="tok-fail-other",
            sent_at=now,
        ),
    ])
    await db.commit()

    resp = client.post(
        "/api/v1/analytics/review-requests/req-fail-one/failed",
        json={"error": "Meta rejected the DM"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "failed"
    assert resp.json()["error"] == "Meta rejected the DM"
    db.expire_all()
    assert (await db.get(ReviewRequest, "req-fail-one")).status == "failed"

    other = client.post(
        "/api/v1/analytics/review-requests/req-fail-other/failed",
        json={"error": "nope"},
    )
    assert other.status_code == 404


@pytest.mark.asyncio
async def test_legacy_rs_share_token_still_opens(client, db, user_id):
    from app.modules.analytics.review_requests import _legacy_review_share_token

    _, _, channel_id = await _seed_landing(db, tenant_id=user_id)
    legacy = _legacy_review_share_token(channel_id, user_id)
    assert legacy and legacy.startswith("rs.")
    resp = client.get(f"/api/v1/review-landing/{legacy}")
    assert resp.status_code == 200, resp.text
    assert resp.json().get("session_token")


@pytest.mark.asyncio
async def test_legacy_click_url_redirects_to_hosted_page_and_public_post_skips_csrf(
    client, db, user_id
):
    from app.config import settings

    request_id, token, _ = await _seed_landing(db, tenant_id=user_id)

    legacy = client.get(
        f"/api/v1/analytics/review-requests/{token}/click",
        follow_redirects=False,
    )
    assert legacy.status_code == 302
    assert legacy.headers["location"] == (
        f"{settings.FRONTEND_URL.rstrip('/')}/review/{token}"
    )
    db.expire_all()
    assert (await db.get(ReviewRequest, request_id)).clicked_at is not None

    # A public customer has no CSRF cookie/header; the token-in-path endpoint
    # must still work because it accepts no cookie-authenticated state.
    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)
    resp = client.post(
        f"/api/v1/review-landing/{token}/rating", json={"rating": 4}
    )
    assert resp.status_code == 200, resp.text
