"""The X publish adapter: Post creation with media, deletion, limits."""
import base64

import pytest

from app.modules.channels.x import publish
from app.modules.channels.x.client import XError


class _MediaResponse:
    def __init__(self, data: bytes, mime: str):
        self.status_code = 200
        self.content = data
        self.headers = {"content-type": mime, "content-length": str(len(data))}

    def json(self):
        return {}


class _Http:
    def __init__(self, data: bytes, mime: str):
        self.data = data
        self.mime = mime

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url):
        return _MediaResponse(self.data, self.mime)


def _patch_media(monkeypatch, data: bytes, mime: str) -> None:
    monkeypatch.setattr(publish.httpx, "AsyncClient", lambda *a, **k: _Http(data, mime))


class _Client:
    calls: list[tuple[str, dict]] = []

    def __init__(self, token):
        self.token = token

    async def post(self, path, body):
        type(self).calls.append((path, body))
        if path == "/media/upload":
            return {"data": {"id": "media-1"}}
        return {"data": {"id": "post-1", "text": body.get("text")}}

    async def delete(self, path):
        type(self).calls.append((path, {}))
        return {"data": {"deleted": True}}


@pytest.mark.asyncio
async def test_text_post(monkeypatch):
    _Client.calls = []
    monkeypatch.setattr(publish, "XClient", _Client)

    result = await publish.XAdapter().publish_post(
        token="at", asset_id="1", method="post", media_url=None,
        media_type=None, caption="hello", description="", scheduled_at=None,
    )

    assert result["id"] == "post-1"
    assert _Client.calls == [("/tweets", {"text": "hello"})]


@pytest.mark.asyncio
async def test_image_is_uploaded_and_attached(monkeypatch):
    _Client.calls = []
    monkeypatch.setattr(publish, "XClient", _Client)
    _patch_media(monkeypatch, b"png-bytes", "image/png")

    result = await publish.XAdapter().publish_post(
        token="at", asset_id="1", method="post",
        media_url="https://media.example/a.png", media_type="image",
        caption="look", description="", scheduled_at=None,
    )

    assert _Client.calls[0][0] == "/media/upload"
    assert _Client.calls[0][1]["media_category"] == "tweet_image"
    assert _Client.calls[0][1]["media"] == base64.b64encode(b"png-bytes").decode()
    assert _Client.calls[1] == (
        "/tweets", {"text": "look", "media": {"media_ids": ["media-1"]}}
    )
    assert result["media_ids"] == ["media-1"]


@pytest.mark.asyncio
async def test_over_limit_text_is_refused_not_truncated(monkeypatch):
    monkeypatch.setattr(publish, "XClient", _Client)

    with pytest.raises(ValueError) as err:
        await publish.XAdapter().publish_post(
            token="at", asset_id="1", method="post", media_url=None,
            media_type=None, caption="x" * 281, description="", scheduled_at=None,
        )
    assert "280" in str(err.value)


@pytest.mark.asyncio
async def test_delete(monkeypatch):
    _Client.calls = []
    monkeypatch.setattr(publish, "XClient", _Client)

    result = await publish.XAdapter().delete_post("at", "post-1")

    assert result["deleted"] is True
    assert _Client.calls == [("/tweets/post-1", {})]


@pytest.mark.asyncio
async def test_unsupported_media_is_refused(monkeypatch):
    monkeypatch.setattr(publish, "XClient", _Client)
    _patch_media(monkeypatch, b"pdf", "application/pdf")

    with pytest.raises(ValueError):
        await publish.XAdapter().publish_post(
            token="at", asset_id="1", method="post",
            media_url="https://media.example/a.pdf", media_type=None,
            caption="doc", description="", scheduled_at=None,
        )
