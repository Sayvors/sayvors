"""The publish API refuses a format the provider cannot deliver."""
from types import SimpleNamespace

import pytest

from app.modules.channels.publish.service import validate_publish_methods


@pytest.mark.asyncio
async def test_supported_pairs_pass():
    dest = SimpleNamespace(platform="facebook", methods=["post", "story"], external_asset_id="p")
    await validate_publish_methods([dest])


@pytest.mark.asyncio
async def test_a_facebook_reel_is_refused():
    dest = SimpleNamespace(platform="facebook", methods=["reel"], external_asset_id="p")
    with pytest.raises(ValueError, match="cannot publish 'reel'"):
        await validate_publish_methods([dest])


@pytest.mark.asyncio
async def test_an_instagram_cover_is_refused():
    # Instagram's User node is read-only for profile/banner fields.
    dest = SimpleNamespace(platform="instagram", methods=["banner"], external_asset_id="p")
    with pytest.raises(ValueError, match="cannot publish 'banner'"):
        await validate_publish_methods([dest])


@pytest.mark.asyncio
async def test_an_unknown_platform_is_refused():
    dest = SimpleNamespace(platform="myspace", methods=["post"], external_asset_id="p")
    with pytest.raises(ValueError, match="Unknown publish platform"):
        await validate_publish_methods([dest])


def test_the_endpoint_answers_422(client):
    """A direct API call cannot queue a format the UI hides."""
    res = client.post(
        "/api/v1/channels/publish",
        json={
            "caption": "x",
            "destinations": [
                {"platform": "facebook", "external_asset_id": "page-1", "methods": ["reel"]}
            ],
        },
    )
    assert res.status_code == 422, res.text
    assert "reel" in str(res.json()["detail"])
