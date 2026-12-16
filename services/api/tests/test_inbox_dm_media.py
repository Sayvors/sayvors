"""Outbound DM photos and voice notes from the inbox (Instagram, Messenger, X).

Covers the send-media endpoint, the media type/size gates, at-rest inbox
storage + authenticated serving, caption handling (Instagram sends the caption
as its own text message), voice conversion for Meta, the X dm_image upload,
and provider-failure rows.
"""
import base64
import uuid

import pytest
from sqlalchemy import select

from app.modules.channels.meta.credentials import encrypt_credential
from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.meta.providers.base import MetaAPIError
from app.modules.channels.meta.providers.facebook import FacebookAdapter
from app.modules.channels.meta.providers.instagram import InstagramAdapter
from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.x import send as x_send
from app.modules.channels.x.client import XClient, XError

pytestmark = pytest.mark.asyncio


def _store(monkeypatch):
    docs: dict = {}
    monkeypatch.setattr(
        "app.core.storage.put_doc",
        lambda bucket, key, data: docs.setdefault((bucket, key), data),
    )
    monkeypatch.setattr(
        "app.core.storage.get_doc",
        lambda bucket, key: docs[(bucket, key)],
    )
    monkeypatch.setattr(
        "app.core.storage.put_media",
        lambda user_id, filename, data, ctype: (
            f"pub-{filename}", f"https://cdn.example/pub-{filename}"
        ),
    )
    return docs


def _capture_events(monkeypatch):
    events: list[dict] = []

    async def _cap(tenant_id, event):
        events.append(event)

    monkeypatch.setattr(
        "app.modules.channels.realtime.publish_inbox_event", _cap
    )
    return events


async def _seed_meta(db, user_id, platform, account_id, page_id, page_token="page-token"):
    conn = MetaConnection(
        id=str(uuid.uuid4()), tenant_id=user_id, provider="facebook",
        access_token_encrypted=encrypt_credential("user-token"),
        status="active",
    )
    db.add(conn)
    await db.flush()
    page = MetaAsset(
        id=str(uuid.uuid4()), tenant_id=user_id, connection_id=conn.id,
        provider="facebook", asset_type="page", external_asset_id=page_id,
        active=True, asset_metadata={"page_access_token": page_token},
    )
    db.add(page)
    await db.flush()
    if platform == "instagram":
        db.add(MetaAsset(
            id=str(uuid.uuid4()), tenant_id=user_id, connection_id=conn.id,
            provider="instagram", asset_type="ig_account",
            external_asset_id=account_id, parent_asset_id=page.id, active=True,
        ))
    channel = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform=platform,
        platform_user_id=account_id, listing_key=account_id,
        display_name="Branch", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


async def _rows(db, channel_id):
    return (
        await db.execute(
            select(ChannelMessage)
            .where(ChannelMessage.channel_id == channel_id)
            .order_by(ChannelMessage.created_at)
        )
    ).scalars().all()


async def test_instagram_photo_with_caption_sends_attachment_then_text(
    db, client, user_id, monkeypatch,
):
    _store(monkeypatch)
    events = _capture_events(monkeypatch)
    channel = await _seed_meta(db, user_id, "instagram", "1784001", "page-ig-1")
    calls: dict = {}

    async def _att(self, page_id, token, igsid, kind, url):
        calls["att"] = (page_id, token, igsid, kind, url)
        return "ig-att-1"

    async def _txt(self, page_id, token, igsid, text):
        calls["txt"] = (page_id, token, igsid, text)
        return "ig-txt-1"

    monkeypatch.setattr(InstagramAdapter, "send_attachment", _att)
    monkeypatch.setattr(InstagramAdapter, "send_text_message", _txt)

    res = client.post(
        "/api/v1/inbox/send-media",
        data={
            "channel_id": channel.id, "contact_phone": "9191",
            "caption": "Check this out",
        },
        files={"file": ("photo.jpg", b"\xff\xd8\xffphoto-bytes", "image/jpeg")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is True
    msg = body["message"]
    assert msg["content_type"] == "image"
    assert msg["content"] == "[image message]"
    assert msg["media_mime_type"] == "image/jpeg"
    assert msg["media_url"] == f"/api/v1/inbox/media/{msg['id']}"
    # Instagram takes attachment OR text per message: caption is a second send.
    assert calls["att"] == (
        "page-ig-1", "page-token", "9191", "image",
        "https://cdn.example/pub-photo.jpg",
    )
    assert calls["txt"] == ("page-ig-1", "page-token", "9191", "Check this out")

    rows = await _rows(db, channel.id)
    assert len(rows) == 2
    assert {r.content_type for r in rows} == {"image", "text"}
    assert {r.status for r in rows} == {"sent"}
    # Both the media row and the separate caption reach an open inbox live.
    assert len([e for e in events if e["type"] == "message"]) == 2

    served = client.get(msg["media_url"])
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("image/jpeg")
    assert "inline" in served.headers["content-disposition"]
    assert served.content == b"\xff\xd8\xffphoto-bytes"


async def test_messenger_voice_note_sends_audio_attachment_with_caption(
    db, client, user_id, monkeypatch,
):
    _store(monkeypatch)
    _capture_events(monkeypatch)
    channel = await _seed_meta(db, user_id, "facebook", "page-fb-1", "page-fb-1")
    calls: dict = {}

    async def _att(self, page_id, token, psid, kind, url, caption=None):
        calls["att"] = (page_id, token, psid, kind, url, caption)
        return "fb-att-1"

    monkeypatch.setattr(FacebookAdapter, "send_attachment", _att)

    res = client.post(
        "/api/v1/inbox/send-media",
        data={
            "channel_id": channel.id, "contact_phone": "5551",
            "caption": "Voice note",
        },
        files={"file": ("voice.wav", b"RIFFvoice-bytes", "audio/wav")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is True
    msg = body["message"]
    assert msg["content_type"] == "audio"
    assert msg["content"] == "Voice note"
    assert msg["media_mime_type"] == "audio/wav"
    assert calls["att"] == (
        "page-fb-1", "page-token", "5551", "audio",
        "https://cdn.example/pub-voice.wav", "Voice note",
    )

    served = client.get(msg["media_url"])
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("audio/wav")
    assert "inline" in served.headers["content-disposition"]
    assert served.content == b"RIFFvoice-bytes"


async def test_webm_voice_is_converted_to_m4a_for_meta(
    db, client, user_id, monkeypatch,
):
    _store(monkeypatch)
    _capture_events(monkeypatch)
    channel = await _seed_meta(db, user_id, "facebook", "page-fb-2", "page-fb-2")
    converted: dict = {}

    async def _convert(data, source_mime, target):
        converted["source"] = (data, source_mime, target)
        return b"m4a-bytes", "audio/mp4"

    monkeypatch.setattr("app.modules.tts.audio.convert_audio", _convert)
    calls: dict = {}

    async def _att(self, page_id, token, psid, kind, url, caption=None):
        calls["att"] = (kind, url)
        return "fb-att-2"

    monkeypatch.setattr(FacebookAdapter, "send_attachment", _att)

    res = client.post(
        "/api/v1/inbox/send-media",
        data={"channel_id": channel.id, "contact_phone": "5552"},
        files={"file": ("voice-note.webm", b"webm-bytes", "audio/webm")},
    )
    assert res.status_code == 200, res.text
    assert converted["source"][1] == "audio/webm"
    assert converted["source"][2].value == "audio/mp4"
    assert calls["att"] == ("audio", "https://cdn.example/pub-voice-note.m4a")
    msg = res.json()["message"]
    assert msg["media_mime_type"] == "audio/mp4"
    assert msg["content"] == "[audio message]"


async def test_x_photo_uses_dm_image_upload_and_attaches_it(
    db, client, user_id, monkeypatch,
):
    _store(monkeypatch)
    _capture_events(monkeypatch)
    channel = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform="x",
        platform_user_id="111", listing_key="111", display_name="X",
        status="active",
    )
    db.add(channel)
    await db.commit()

    async def _token(db_, channel_):
        return "at"

    uploaded: dict = {}
    sent: dict = {}

    async def _upload(client_, data, mime):
        uploaded["args"] = (data, mime)
        return "media-9"

    async def _send(client_, **kwargs):
        sent["kwargs"] = kwargs
        return {"dm_conversation_id": "c1", "dm_event_id": "dm-evt-1"}

    monkeypatch.setattr(x_send, "fresh_access_token", _token)
    monkeypatch.setattr(x_send, "upload_dm_media", _upload)
    monkeypatch.setattr(x_send, "send_dm", _send)

    res = client.post(
        "/api/v1/inbox/send-media",
        data={
            "channel_id": channel.id, "contact_phone": "222",
            "caption": "Look",
        },
        files={"file": ("pic.webp", b"webp-bytes", "image/webp")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is True
    assert uploaded["args"] == (b"webp-bytes", "image/webp")
    assert sent["kwargs"] == {
        "participant_id": "222", "text": "Look", "media_ids": ["media-9"],
    }
    msg = body["message"]
    assert msg["content"] == "Look"
    assert msg["content_type"] == "image"
    assert msg["media_mime_type"] == "image/webp"


async def test_x_media_upload_uses_the_dm_category():
    class _Resp:
        status_code = 200

        def json(self):
            return {"data": {"id": "m-1"}}

    class _Http:
        def __init__(self):
            self.last = None

        async def post(self, url, *, json=None, headers=None):
            self.last = (url, json, headers)
            return _Resp()

    http = _Http()
    media_id = await x_send.upload_dm_media(XClient("at", http=http), b"img", "image/webp")

    assert media_id == "m-1"
    assert http.last[0].endswith("/media/upload")
    assert http.last[1]["media_category"] == "dm_image"
    assert http.last[1]["media"] == base64.b64encode(b"img").decode("ascii")


async def test_x_media_upload_refuses_audio():
    class _Never:
        async def post(self, *a, **k):  # pragma: no cover - must not be called
            raise AssertionError("no upload for audio")

    with pytest.raises(XError):
        await x_send.upload_dm_media(XClient("at", http=_Never()), b"a", "audio/mpeg")


async def test_wrong_type_or_platform_is_refused_before_sending(
    db, client, user_id, monkeypatch,
):
    _store(monkeypatch)
    ig = await _seed_meta(db, user_id, "instagram", "1784002", "page-ig-2")

    # WEBP is fine on X but not on Instagram/Messenger.
    res = client.post(
        "/api/v1/inbox/send-media",
        data={"channel_id": ig.id, "contact_phone": "9192"},
        files={"file": ("pic.webp", b"webp", "image/webp")},
    )
    assert res.status_code == 422
    assert "JPG, PNG or GIF" in res.json()["detail"]

    # X has no voice-note media category.
    x_channel = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform="x",
        platform_user_id="112", listing_key="112", display_name="X2",
        status="active",
    )
    db.add(x_channel)
    google = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform="google_reviews",
        platform_user_id="acc", listing_key="loc", display_name="G",
        status="active",
    )
    db.add(google)
    await db.commit()

    res = client.post(
        "/api/v1/inbox/send-media",
        data={"channel_id": x_channel.id, "contact_phone": "223"},
        files={"file": ("voice.m4a", b"m4a", "audio/mp4")},
    )
    assert res.status_code == 422
    assert "do not support voice notes" in res.json()["detail"]

    res = client.post(
        "/api/v1/inbox/send-media",
        data={"channel_id": google.id, "contact_phone": "x"},
        files={"file": ("pic.jpg", b"jpg", "image/jpeg")},
    )
    assert res.status_code == 422


async def test_provider_refusal_is_a_failed_row(db, client, user_id, monkeypatch):
    _store(monkeypatch)
    _capture_events(monkeypatch)
    channel = await _seed_meta(db, user_id, "instagram", "1784003", "page-ig-3")

    async def _att(self, *args, **kwargs):
        raise MetaAPIError("(#10) outside the window", 400)

    monkeypatch.setattr(InstagramAdapter, "send_attachment", _att)

    res = client.post(
        "/api/v1/inbox/send-media",
        data={"channel_id": channel.id, "contact_phone": "9193"},
        files={"file": ("pic.jpg", b"jpg-bytes", "image/jpeg")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] is False
    assert "400" in (body["error"] or "")
    rows = await _rows(db, channel.id)
    assert len(rows) == 1
    assert rows[0].status == "failed"
    assert rows[0].content_type == "image"
