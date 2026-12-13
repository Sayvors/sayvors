"""Google media upload from a tenant URL uses the SSRF-guarded fetcher.

2026-12-08 audit H-6: the route fetched ``source_url`` with raw httpx
(redirect-following, no DNS pinning, unbounded body) and echoed the exception
text, which made it an internal-network oracle.
"""
import pytest

from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token

CHANNEL = "g-media-channel-0000000000000001"


async def _seed(db, user_id) -> None:
    db.add(Channel(
        id=CHANNEL, user_id=user_id, platform="google_reviews",
        platform_user_id="acc-1", display_name="Branch", status="active",
        access_token=encrypt_token("at"), refresh_token=encrypt_token("rt"),
        metadata_json='{"location_id": "loc-1"}',
    ))
    await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/x.png",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5:8080/admin",
    "http://localhost/x.png",
])
async def test_internal_source_urls_are_rejected_generically(
    client, db, user_id, url
):
    await _seed(db, user_id)

    res = client.post(
        f"/api/v1/channels/{CHANNEL}/google-media",
        data={"source_url": url, "category": "ADDITIONAL"},
    )

    assert res.status_code == 400
    # One generic answer: the cause (refused, timeout, blocked) is never echoed.
    assert res.json()["detail"] == "Could not fetch source_url."


@pytest.mark.asyncio
async def test_the_route_fetches_through_the_pinned_helper(
    client, db, user_id, monkeypatch
):
    await _seed(db, user_id)
    seen: dict = {}

    def _fake(url, *, max_bytes):
        seen["url"] = url
        seen["max_bytes"] = max_bytes
        raise ValueError("blocked")

    monkeypatch.setattr("app.core.pinned_http.fetch_pinned_media", _fake)

    res = client.post(
        f"/api/v1/channels/{CHANNEL}/google-media",
        data={"source_url": "http://internal.example/x.png", "category": "ADDITIONAL"},
    )

    assert res.status_code == 400
    assert seen == {"url": "http://internal.example/x.png", "max_bytes": 5 * 1024 * 1024}
