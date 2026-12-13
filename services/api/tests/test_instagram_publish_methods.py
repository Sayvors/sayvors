"""The publish method decides the Instagram container type.

Regression: publish_post always created a FEED container, so a story the
merchant configured went out as a normal post.
"""
import pytest

from app.modules.channels.meta.providers.instagram import InstagramAdapter


@pytest.mark.asyncio
async def test_a_story_method_creates_a_stories_container(monkeypatch):
    calls: dict = {}

    async def _story(self, ig_id, token, *, image_url):
        calls["story"] = (ig_id, image_url)
        return "story-container"

    async def _feed(self, *args, **kwargs):
        calls["feed"] = True
        return "feed-container"

    async def _publish(self, ig_id, token, creation_id):
        return f"published-{creation_id}"

    monkeypatch.setattr(InstagramAdapter, "create_story_container", _story)
    monkeypatch.setattr(InstagramAdapter, "create_media_container", _feed)
    monkeypatch.setattr(InstagramAdapter, "publish_media_container", _publish)

    out = await InstagramAdapter().publish_post(
        token="tok",
        asset_id="178",
        method="story",
        media_url="https://cdn/1.jpg",
        media_type="image",
        caption="",
        description="",
        scheduled_at=None,
    )

    assert calls.get("story") == ("178", "https://cdn/1.jpg")
    assert "feed" not in calls
    assert out["media_id"] == "published-story-container"


@pytest.mark.asyncio
async def test_a_feed_method_still_creates_a_media_container(monkeypatch):
    calls: dict = {}

    async def _story(self, *args, **kwargs):
        calls["story"] = True
        return "story-container"

    async def _feed(self, *args, **kwargs):
        calls["feed"] = True
        return "feed-container"

    async def _publish(self, ig_id, token, creation_id):
        return "published"

    monkeypatch.setattr(InstagramAdapter, "create_story_container", _story)
    monkeypatch.setattr(InstagramAdapter, "create_media_container", _feed)
    monkeypatch.setattr(InstagramAdapter, "publish_media_container", _publish)

    await InstagramAdapter().publish_post(
        token="tok",
        asset_id="178",
        method="post",
        media_url="https://cdn/1.jpg",
        media_type="image",
        caption="hi",
        description="",
        scheduled_at=None,
    )

    assert calls.get("feed") is True
    assert "story" not in calls
