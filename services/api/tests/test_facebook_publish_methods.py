"""The publish method decides what Facebook actually posts.

Regression 1: a story was queued as a normal feed post.
Regression 2: the composer stopped offering profile/banner even though the
account-surface path implements both.
"""
import pytest

from app.modules.channels.meta.providers.facebook import FacebookAdapter


class _Resp:
    def __init__(self, data: dict):
        self._data = data

    def json(self) -> dict:
        return self._data


@pytest.mark.asyncio
async def test_a_photo_story_uploads_unpublished_then_publishes_the_story(monkeypatch):
    calls: dict = {}

    async def _photo(self, page_id, token, *, url=None, caption=None, published=True):
        calls["photo"] = {"page_id": page_id, "url": url, "published": published}
        return {"id": "photo-1"}

    async def _graph(self, method, path, token, **kwargs):
        calls.setdefault("graph", []).append((method, path, kwargs))
        return _Resp({"success": True, "post_id": "story-1"})

    monkeypatch.setattr(FacebookAdapter, "publish_photo", _photo)
    monkeypatch.setattr(FacebookAdapter, "_graph", _graph)

    out = await FacebookAdapter().publish_post(
        token="tok",
        asset_id="page-1",
        method="story",
        media_url="https://cdn/1.jpg",
        media_type="image",
        caption="hi",
        description="",
        scheduled_at=None,
    )

    assert calls["photo"] == {
        "page_id": "page-1", "url": "https://cdn/1.jpg", "published": False,
    }
    method, path, kwargs = calls["graph"][0]
    assert (method, path) == ("POST", "/page-1/photo_stories")
    assert kwargs["json"] == {"photo_id": "photo-1"}
    assert out["id"] == "story-1"
    assert out["method"] == "story"


@pytest.mark.asyncio
async def test_a_feed_post_still_goes_to_the_feed(monkeypatch):
    calls: list = []

    async def _graph(self, method, path, token, **kwargs):
        calls.append((method, path, kwargs))
        return _Resp({"id": "post-1"})

    monkeypatch.setattr(FacebookAdapter, "_graph", _graph)

    out = await FacebookAdapter().publish_post(
        token="tok",
        asset_id="page-1",
        method="post",
        media_url=None,
        media_type=None,
        caption="hello",
        description="",
        scheduled_at=None,
    )

    assert calls[0][1] == "/page-1/feed"
    assert out["id"] == "post-1"


def test_profile_and_banner_are_offered():
    """The account surfaces are implemented in _publish_account_surface."""
    from app.modules.channels.meta.providers.facebook import FacebookAdapter as FB

    assert hasattr(FB, "set_page_profile_picture")
    assert hasattr(FB, "set_page_cover_photo")

    from pathlib import Path

    types_ts = Path(
        r"D:\code\sayvors\apps\web\components\dashboard\publish\types.ts"
    ).read_text(encoding="utf-8")
    assert '"profile", "banner"' in types_ts
