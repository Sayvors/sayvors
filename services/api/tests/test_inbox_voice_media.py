"""Inbox voice notes and stickers: stored media, playable audio, correct MIME.

Voice notes used to be transcribed and the audio discarded (WhatsApp) or
stored with Meta's CDN header (voice notes arrive as audio-only MP4s labelled
``video/mp4``, stickers as octet-stream), so the inbox had nothing playable or
showed a broken image. These tests pin the storage rules and the media route's
repair of already-stored legacy rows.
"""
import uuid
from types import SimpleNamespace

import pytest

from app.config import settings
from app.modules.channels.meta import consumer
from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.service import (
    encrypt_contact_phone,
    encrypt_message_content,
    hash_contact_phone,
)

PHONE = "+966500000041"


def _local_docs(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_DOCS_BUCKET", "")
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "")


async def _seed_channel(db, tenant_id, platform="whatsapp"):
    channel = Channel(
        id=f"chan-vm-{uuid.uuid4().hex[:8]}", user_id=tenant_id,
        platform=platform, platform_user_id="pn-vm",
        display_name="Voice", status="active",
    )
    db.add(channel)
    await db.commit()
    return channel


@pytest.mark.asyncio
async def test_whatsapp_inbound_voice_is_stored_for_playback(monkeypatch, tmp_path):
    _local_docs(monkeypatch, tmp_path)

    async def _download(media_id, token, **kwargs):
        assert media_id == "media-voice-1"
        assert kwargs["fallback_mime"] == "audio/ogg"
        return b"OggS-fake-voice", "audio/ogg; codecs=opus"

    monkeypatch.setattr(
        "app.modules.channels.meta.media.download_whatsapp_media", _download
    )

    row = SimpleNamespace(
        id="msg-voice-1", content_type="audio",
        media_key=None, media_mime_type=None, media_filename=None,
    )
    assert await consumer._store_inbound_media(
        row,
        tenant_id="tenant-1",
        data={"media": {"id": "media-voice-1", "mime_type": "audio/ogg; codecs=opus", "voice": True}},
        token="tok",
        wamid="wamid-voice-1",
    )
    assert row.media_key == "msg-voice-1.ogg"
    assert row.media_mime_type == "audio/ogg"
    assert row.media_filename == "voice-note.ogg"
    stored = tmp_path / "inbox-tenant-1" / row.media_key
    assert stored.read_bytes() == b"OggS-fake-voice"


@pytest.mark.asyncio
async def test_whatsapp_inbound_sticker_is_stored_as_webp(monkeypatch, tmp_path):
    _local_docs(monkeypatch, tmp_path)
    webp = b"RIFF\x10\x00\x00\x00WEBPVP8 "

    async def _download(media_id, token, **kwargs):
        return webp, "image/webp"

    monkeypatch.setattr(
        "app.modules.channels.meta.media.download_whatsapp_media", _download
    )

    row = SimpleNamespace(
        id="msg-sticker-1", content_type="sticker",
        media_key=None, media_mime_type=None, media_filename=None,
    )
    assert await consumer._store_inbound_media(
        row,
        tenant_id="tenant-1",
        data={"media": {"id": "media-sticker-1", "mime_type": "image/webp"}},
        token="tok",
        wamid="wamid-sticker-1",
    )
    assert row.media_key == "msg-sticker-1.webp"  # gitleaks:allow - filename, not a key
    assert row.media_mime_type == "image/webp"
    assert row.media_filename == "sticker.webp"
    assert (tmp_path / "inbox-tenant-1" / row.media_key).read_bytes() == webp


@pytest.mark.asyncio
async def test_voice_transcription_reuses_the_stored_bytes(monkeypatch):
    called = False

    async def _download(media_id, token):
        nonlocal called
        called = True
        raise AssertionError("stored audio must not be downloaded twice")

    async def _transcribe(audio, **kwargs):
        assert audio == b"OggS-stored"
        assert kwargs["content_type"] == "audio/ogg"
        return {"text": "Hello there", "language": "en", "duration_ms": 2000}

    monkeypatch.setattr(
        "app.modules.channels.meta.media.download_whatsapp_media", _download
    )
    monkeypatch.setattr("app.modules.stt.provider.transcribe_bytes", _transcribe)

    text, duration_ms = await consumer._transcribe_voice_note(
        media_id="media-1", token=None, wamid="wamid-1",
        audio=b"OggS-stored", mime="audio/ogg",
    )
    assert (text, duration_ms) == ("Hello there", 2000)
    assert called is False


@pytest.mark.asyncio
async def test_meta_voice_mp4_is_stored_as_playable_audio(monkeypatch):
    blob = b"\x00\x00\x00\x18ftypM4A legacy-voice"
    stored: list[tuple[str, str, bytes]] = []

    async def _fetch(url):
        return blob, "video/mp4"

    monkeypatch.setattr(consumer, "_download_instagram_media", _fetch)
    monkeypatch.setattr(
        "app.core.storage.put_doc",
        lambda bucket, key, data: stored.append((bucket, key, data)),
    )

    row = SimpleNamespace(
        id="msg-ig-voice", platform_message_id="mid-ig-1", content_type="audio",
        media_key=None, media_mime_type=None, media_filename=None,
    )
    assert await consumer._store_meta_media(
        "tenant-1", row, "https://cdn.example/voice", "audio"
    )
    assert row.media_key == "msg-ig-voice.m4a"
    assert row.media_mime_type == "audio/mp4"
    assert row.media_filename == "voice-note.m4a"
    assert stored == [("inbox-tenant-1", "msg-ig-voice.m4a", blob)]


@pytest.mark.asyncio
async def test_meta_sticker_octet_stream_is_stored_as_image(monkeypatch):
    png = b"\x89PNG\r\n\x1a\n-sticker-bytes"
    stored: list[tuple[str, str, bytes]] = []

    async def _fetch(url):
        return png, "application/octet-stream"

    monkeypatch.setattr(consumer, "_download_instagram_media", _fetch)
    monkeypatch.setattr(
        "app.core.storage.put_doc",
        lambda bucket, key, data: stored.append((bucket, key, data)),
    )

    row = SimpleNamespace(
        id="msg-ig-sticker", platform_message_id="mid-ig-2",
        content_type="sticker", media_key=None, media_mime_type=None,
        media_filename=None,
    )
    assert await consumer._store_meta_media(
        "tenant-1", row, "https://cdn.example/sticker", "sticker"
    )
    assert row.media_key == "msg-ig-sticker.png"
    assert row.media_mime_type == "image/png"
    assert row.media_filename == "sticker.png"


@pytest.mark.asyncio
async def test_inbox_media_route_repairs_legacy_voice_and_sticker_mime(
    client, db, user_id, monkeypatch, tmp_path
):
    _local_docs(monkeypatch, tmp_path)
    channel = await _seed_channel(db, user_id)
    docs = tmp_path / f"inbox-{user_id}"
    docs.mkdir(parents=True)
    voice_bytes = b"\x00\x00\x00\x18ftypM4A legacy-voice"
    sticker_bytes = b"RIFF\x10\x00\x00\x00WEBPVP8 "
    (docs / "legacy-voice.bin").write_bytes(voice_bytes)
    (docs / "legacy-sticker.bin").write_bytes(sticker_bytes)

    voice = ChannelMessage(
        id="msg-legacy-voice",
        channel_id=channel.id,
        direction="inbound",
        content=encrypt_message_content("What are your hours?"),
        content_type="audio",
        status="delivered",
        contact_phone=encrypt_contact_phone(PHONE),
        contact_phone_hash=hash_contact_phone(PHONE),
        media_key="legacy-voice.bin",
        media_mime_type="video/mp4",
        media_filename="attachment.bin",
    )
    sticker = ChannelMessage(
        id="msg-legacy-sticker",
        channel_id=channel.id,
        direction="inbound",
        content=encrypt_message_content("[sticker message]"),
        content_type="sticker",
        status="delivered",
        contact_phone=encrypt_contact_phone(PHONE),
        contact_phone_hash=hash_contact_phone(PHONE),
        media_key="legacy-sticker.bin",
        media_mime_type="application/octet-stream",
        media_filename="attachment.bin",
    )
    db.add_all([voice, sticker])
    await db.commit()

    res = client.get(f"/api/v1/inbox/media/{voice.id}")
    assert res.status_code == 200, res.text
    assert res.content == voice_bytes
    assert res.headers["content-type"].startswith("audio/mp4")
    assert "inline" in res.headers["content-disposition"]

    res = client.get(f"/api/v1/inbox/media/{sticker.id}")
    assert res.status_code == 200, res.text
    assert res.content == sticker_bytes
    assert res.headers["content-type"].startswith("image/webp")
    assert "inline" in res.headers["content-disposition"]
