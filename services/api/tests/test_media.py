"""Location media scheduling + auto-publish (Google push is monkeypatched)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.modules.media import service as media


async def _connection(db, user_id, listing_id="loc-1"):
    import json

    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token

    db.add(Channel(
        id=f"ch-media-{user_id[-12:]}-{listing_id}", user_id=user_id,
        platform="google_reviews", platform_user_id="acct-media",
        display_name="Test Place", status="active", listing_key=listing_id,
        access_token=encrypt_token("at"), refresh_token=encrypt_token("rt"),
        metadata_json=json.dumps({"location_id": listing_id}),
    ))
    await db.commit()


def _patch_post(monkeypatch, *, result=None, error=None):
    calls = []

    async def _fake(self, token, asset_id, method, media_url, media_type,
                    caption, description, scheduled_at, account_id=None, **kw):
        calls.append({"asset_id": asset_id, **kw})
        if error:
            raise error
        return result or {"id": "mpub-1"}

    monkeypatch.setattr(
        "app.modules.channels.meta.providers.google_publish.GoogleBusinessPublisher.publish_post",
        _fake,
    )
    return calls


def _patch_image(monkeypatch, *, result=None, error=None):
    calls = []

    async def _fake(self, token, asset_id, method, media_url, account_id=None,
                    *, category_override=None, media_data=None, content_type=None):
        calls.append({
            "asset_id": asset_id, "method": method,
            "category_override": category_override,
            "media_data": media_data, "content_type": content_type,
        })
        if error:
            raise error
        return result or {"id": "mimg-1"}

    monkeypatch.setattr(
        "app.modules.channels.meta.providers.google_publish.GoogleBusinessPublisher.set_location_image",
        _fake,
    )
    return calls


def _photo(**over):
    data = {
        "listing_id": "loc-1",
        "image_url": "https://example.com/shop.jpg",
        "type": "PHOTO", "category": "EXTERIOR", "caption": "Fresh look",
        "action": "draft", "scheduled_on": None,
    }
    data.update(over)
    return data


def _future(hours=2):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


@pytest.mark.asyncio
async def test_create_draft_and_list(db, user_id):
    res = await media.create_media(db, user_id, _photo())
    assert res["media"]["status"] == "draft"
    assert res["google_published"] is False
    rows = await media.list_media(db, user_id, "loc-1")
    assert len(rows) == 1
    assert rows[0]["category"] == "EXTERIOR"


@pytest.mark.asyncio
async def test_create_rejects_non_url_and_bad_schedule(db, user_id):
    with pytest.raises(ValueError):
        await media.create_media(db, user_id, _photo(image_url="local-file.jpg"))
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with pytest.raises(ValueError):
        await media.create_media(db, user_id, _photo(action="schedule", scheduled_on=past))


@pytest.mark.asyncio
async def test_publish_now_posts_photo_inside_google_post(monkeypatch, db, user_id):
    await _connection(db, user_id)
    calls = _patch_post(monkeypatch, result={"id": "mpub-1"})
    created = await media.create_media(db, user_id, _photo())
    res = await media.publish_media(db, user_id, created["media"]["id"])
    assert res["google_published"] is True
    assert res["media"]["status"] == "published"
    assert res["media"]["google_post_id"] == "mpub-1"
    assert calls[0]["asset_id"] == "loc-1"
    assert calls[0]["media_urls"] == ["https://example.com/shop.jpg"]


@pytest.mark.asyncio
async def test_video_publish_refused(monkeypatch, db, user_id):
    await _connection(db, user_id)
    created = await media.create_media(db, user_id, _photo(type="VIDEO"))
    with pytest.raises(ValueError, match="Video"):
        await media.publish_media(db, user_id, created["media"]["id"])


@pytest.mark.asyncio
async def test_retry_then_park(monkeypatch, db, user_id):
    await _connection(db, user_id)
    _patch_post(monkeypatch, error=RuntimeError("down"))
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    created = await media.create_media(db, user_id, _photo())
    pid = created["media"]["id"]
    await media.update_media(db, user_id, pid, {"status": "scheduled", "scheduled_on": past})
    with pytest.raises(RuntimeError):
        await media.publish_media(db, user_id, pid)
    totals = await media.publish_due(db)
    assert totals["checked"] == 0  # backoff running: skipped silently
    for _ in range(media.MAX_PUBLISH_ATTEMPTS):
        try:
            await media.publish_media(db, user_id, pid)
        except RuntimeError:
            pass
    from sqlalchemy import select as _select
    from app.modules.media.models import LocationMedia
    row = (await db.execute(
        _select(LocationMedia).where(LocationMedia.id == pid)
    )).scalar_one()
    assert row.status == "failed"
    assert row.next_retry_at is None


@pytest.mark.asyncio
async def test_publish_due_only_publishes_due(monkeypatch, db, user_id):
    await _connection(db, user_id)
    calls = _patch_post(monkeypatch, result={"id": "mpub-x"})
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    due = await media.create_media(db, user_id, _photo())
    later = await media.create_media(db, user_id, _photo())
    await media.update_media(db, user_id, due["media"]["id"],
                             {"status": "scheduled", "scheduled_on": past})
    await media.update_media(db, user_id, later["media"]["id"],
                             {"status": "scheduled", "scheduled_on": future})
    totals = await media.publish_due(db)
    assert totals["checked"] == 1
    assert totals["published"] == 1
    assert calls[0]["asset_id"] == "loc-1"


@pytest.mark.asyncio
async def test_delete_and_update_flags(db, user_id):
    created = await media.create_media(db, user_id, _photo())
    pid = created["media"]["id"]
    out = await media.update_media(db, user_id, pid, {"category": "INTERIOR", "is_cover": True})
    assert out["media"]["category"] == "INTERIOR"
    assert out["media"]["is_cover"] is True
    # delete_at set + cancel (exclude_unset semantics at service level).
    out = await media.update_media(db, user_id, pid, {"delete_at": _future()})
    assert out["media"]["delete_at"]
    out = await media.update_media(db, user_id, pid, {"delete_at": None})
    assert out["media"]["delete_at"] is None
    await media.delete_media(db, user_id, pid)
    assert await media.list_media(db, user_id, "loc-1") == []


@pytest.mark.asyncio
async def test_gallery_and_profile_publish_natively(monkeypatch, db, user_id):
    """Gallery/profile are native now: gallery uses the media category,
    profile maps to Google's PROFILE slot."""
    await _connection(db, user_id)
    calls = _patch_image(monkeypatch, result={"id": "mimg-1"})
    # Location media is uploaded as bytes straight to Google, so the service
    # never resolves a public URL for these surfaces.
    monkeypatch.setattr(
        "app.core.storage.media_bytes_from_url",
        lambda user_id, url: (b"image-bytes", "image/jpeg"),
    )

    gallery = await media.create_media(
        db, user_id, {**_photo(), "publish_method": "gallery",
                      "action": "schedule", "scheduled_on": _future()}
    )
    assert gallery["media"]["publish_method"] == "gallery"
    res = await media.publish_media(db, user_id, gallery["media"]["id"])
    assert res["media"]["status"] == "published"
    assert calls[0]["method"] == "gallery"
    assert calls[0]["category_override"] == "EXTERIOR"
    assert calls[0]["media_data"] == b"image-bytes"
    assert calls[0]["content_type"] == "image/jpeg"

    profile = await media.create_media(
        db, user_id, {**_photo(), "publish_method": "profile"}
    )
    await media.publish_media(db, user_id, profile["media"]["id"])
    assert calls[1]["method"] == "profile"
    assert calls[1]["category_override"] is None
    assert calls[1]["media_data"] == b"image-bytes"


@pytest.mark.asyncio
async def test_banner_is_an_allowed_publish_method(db, user_id):
    """Banner maps to Google's COVER category and is accepted by the API."""
    created = await media.create_media(
        db, user_id, {**_photo(), "publish_method": "banner"}
    )
    assert created["media"]["publish_method"] == "banner"


@pytest.mark.asyncio
async def test_delete_due(db, user_id):
    from app.modules.media.models import LocationMedia
    now = datetime.now(timezone.utc)
    db.add(LocationMedia(id="m-due", user_id=user_id, listing_id="loc-1",
                         image_url="https://example.com/a.jpg",
                         delete_at=now - timedelta(minutes=1)))
    db.add(LocationMedia(id="m-keep", user_id=user_id, listing_id="loc-1",
                         image_url="https://example.com/b.jpg",
                         delete_at=now + timedelta(days=1)))
    await db.commit()
    totals = await media.delete_due(db)
    assert totals == {"checked": 1, "deleted": 1}
    remaining = await media.list_media(db, user_id, "loc-1")
    assert [r["id"] for r in remaining] == ["m-keep"]


@pytest.mark.asyncio
async def test_upload_from_computer_returns_public_url(monkeypatch, tmp_path, db, user_id, client):
    """Computer → server → public URL → usable as a media row immediately."""
    from pathlib import Path as _Path

    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_MEDIA_BUCKET", "")
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "")
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("shop.jpg", b"\xff\xd8fake-bytes", "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["image_url"].startswith("http")
    assert body["image_url"].endswith(".jpg")
    assert body["type"] == "PHOTO"
    assert len(list(_Path(tmp_path).rglob("*.jpg"))) == 1
    # The returned URL flows straight into create (http check passes).
    res = await media.create_media(db, user_id, _photo_for_upload(body["image_url"]))
    assert res["media"]["status"] == "draft"


@pytest.mark.asyncio
async def test_convert_reencodes_browser_undecodable_image(client):
    """CMYK JPEGs render as an empty frame in Chrome; the server re-encodes them."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("CMYK", (800, 450), (90, 120, 60, 10)).save(buf, format="JPEG", quality=90)
    r = client.post(
        "/api/v1/media/convert",
        files={"file": ("print.jpg", buf.getvalue(), "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/jpeg")
    assert r.headers["x-image-size"] == "800x450"
    check = Image.open(io.BytesIO(r.content))
    assert check.mode == "RGB"

    # An oversized scan comes back capped at the browser-friendly edge.
    huge = io.BytesIO()
    Image.new("RGB", (6000, 2000), (255, 0, 0)).save(huge, format="JPEG", quality=85)
    r2 = client.post(
        "/api/v1/media/convert",
        files={"file": ("scan.jpg", huge.getvalue(), "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r2.status_code == 200, r2.text
    assert r2.headers["x-image-size"] == "4096x1365"

    # Bytes no decoder can open fail with the merchant-facing reason.
    r3 = client.post(
        "/api/v1/media/convert",
        files={"file": ("junk.jpg", b"not-an-image-at-all", "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r3.status_code == 400
    assert "not a readable image" in r3.json()["detail"]


@pytest.mark.asyncio
async def test_upload_repairs_a_lying_extension(monkeypatch, tmp_path, client):
    """A JPEG downloaded as .png is a good photo with a bad name: repair, don't reject."""
    import io

    from PIL import Image
    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_MEDIA_BUCKET", "")
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "")

    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (200, 30, 30)).save(buf, format="JPEG", quality=85)
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("download.png", buf.getvalue(), "image/png")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["content_type"] == "image/jpeg"
    assert body["image_url"].endswith(".jpg")


@pytest.mark.asyncio
async def test_upload_still_rejects_unknown_bytes(monkeypatch, tmp_path, client):
    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_MEDIA_BUCKET", "")
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "")
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("x.jpg", b"definitely not an image", "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_server_side_crop_clamps_and_returns_image(client):
    """The Pillow crop rescue honours the editor's rect and never 500s on drift."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (900, 600), (10, 200, 30)).save(buf, format="JPEG", quality=90)
    r = client.post(
        "/api/v1/media/crop",
        files={"file": ("photo.jpg", buf.getvalue(), "image/jpeg")},
        data={"x": "100", "y": "50", "w": "400", "h": "300"},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/jpeg")
    check = Image.open(io.BytesIO(r.content))
    assert check.size == (400, 300)

    # A rect that drifts outside the image (dims probed before a re-encode)
    # is clamped to a sane crop, not rejected.
    r2 = client.post(
        "/api/v1/media/crop",
        files={"file": ("photo.jpg", buf.getvalue(), "image/jpeg")},
        data={"x": "800", "y": "500", "w": "500", "h": "500"},
        headers={"host": "localhost"},
    )
    assert r2.status_code == 200, r2.text
    check2 = Image.open(io.BytesIO(r2.content))
    assert check2.size[0] <= 100 and check2.size[1] <= 100

    # Neither a rect nor dims: the aspect alone centre-crops the frame
    # (the browser could not measure the image, e.g. a cross-origin one).
    r3 = client.post(
        "/api/v1/media/crop",
        files={"file": ("photo.jpg", buf.getvalue(), "image/jpeg")},
        data={"aspect": "9:16"},
        headers={"host": "localhost"},
    )
    assert r3.status_code == 200, r3.text
    story = Image.open(io.BytesIO(r3.content))
    assert abs(story.size[0] / story.size[1] - 9 / 16) < 0.02

    # And an unknown aspect is a clear 400, not an uncropped surprise.
    r4 = client.post(
        "/api/v1/media/crop",
        files={"file": ("photo.jpg", buf.getvalue(), "image/jpeg")},
        data={"aspect": "weird"},
        headers={"host": "localhost"},
    )
    assert r4.status_code == 400


def test_generic_storage_routes_upload_get_list_update_delete(monkeypatch, tmp_path, client, user_id):
    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "S3_MEDIA_BUCKET", "")
    monkeypatch.setattr(settings, "S3_DOCS_BUCKET", "")
    # Keep the media base on the request origin: a public FRONTEND_URL (or
    # PUBLIC_API_URL) would take precedence and this test is about the
    # storage routes, not that.
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000")
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "")
    headers = {"host": "localhost"}

    uploaded = client.post(
        "/api/v1/storage/upload",
        files={"file": ("post-photo.jpg", b"\xff\xd8photo-v1", "image/jpeg")},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    obj = uploaded.json()
    key = obj["key"]
    assert obj["operation"] == "upload"
    assert obj["url"].startswith("http://localhost/media-files/")

    fetched = client.get(f"/api/v1/storage/objects/{key}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.content == b"\xff\xd8photo-v1"

    listed = client.get("/api/v1/storage/objects", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    updated = client.put(
        f"/api/v1/storage/objects/{key}",
        files={"file": ("post-photo.jpg", b"\xff\xd8photo-v2", "image/jpeg")},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["operation"] == "update"
    assert client.get(f"/api/v1/storage/objects/{key}", headers=headers).content == b"\xff\xd8photo-v2"

    deleted = client.delete(f"/api/v1/storage/objects/{key}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/v1/storage/objects/{key}", headers=headers).status_code == 404


def test_generic_storage_routes_enforce_tenant_key(monkeypatch, tmp_path, client):
    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    response = client.get(
        "/api/v1/storage/objects/another-tenant/private.jpg",
        headers={"host": "localhost"},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_upload_rejects_bad_files(monkeypatch, tmp_path, client):
    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("evil.exe", b"xx", "application/octet-stream")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 400
    monkeypatch.setattr(settings, "MEDIA_MAX_MB", 1)
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("big.jpg", b"y" * (2 * 1024 * 1024), "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 400


def _photo_for_upload(url: str) -> dict:
    return {
        "listing_id": "loc-1", "image_url": url,
        "type": "PHOTO", "category": "EXTERIOR", "caption": "",
        "action": "draft", "scheduled_on": None,
    }


@pytest.mark.asyncio
async def test_upload_rejects_polyglot_html_as_jpg(monkeypatch, tmp_path, client):
    """HTML bytes under a .jpg name (lying image/ header) must be refused."""
    from pathlib import Path as _Path

    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("x.jpg", b"<html><script>alert(1)</script></html>", "image/jpeg")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 400
    # Nothing was written to the public media dir.
    assert list(_Path(tmp_path).rglob("*")) == []


@pytest.mark.asyncio
async def test_upload_stores_content_type_derived_from_extension(monkeypatch, tmp_path, client):
    """The stored content type comes from the extension, never the header."""
    from app.config import settings

    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_MEDIA_BUCKET", "")
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "")
    png_magic = b"\x89PNG\r\n\x1a\n" + b"rest-of-png"
    r = client.post(
        "/api/v1/media/upload",
        files={"file": ("pic.png", png_magic, "image/x-attacker-chosen")},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    assert r.json()["content_type"] == "image/png"


async def _notif_types(db, user_id):
    from sqlalchemy import select as _select

    from app.modules.notifications.models import Notification

    rows = (
        await db.execute(
            _select(Notification.type).where(Notification.user_id == user_id)
        )
    ).scalars().all()
    return list(rows)


@pytest.mark.asyncio
async def test_media_schedule_publish_and_park_notify(db, user_id, monkeypatch):
    await _connection(db, user_id)
    _patch_post(monkeypatch, result={"id": "mpub-n"})
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    created = await media.create_media(db, user_id, _photo())
    pid = created["media"]["id"]
    await media.update_media(db, user_id, pid, {"status": "scheduled", "scheduled_on": past})
    await media.publish_media(db, user_id, pid)
    assert "media_published" in await _notif_types(db, user_id)

    _patch_post(monkeypatch, error=RuntimeError("down"))
    created2 = await media.create_media(db, user_id, _photo())
    pid2 = created2["media"]["id"]
    await media.update_media(db, user_id, pid2, {"status": "scheduled", "scheduled_on": past})
    with pytest.raises(RuntimeError):
        await media.publish_media(db, user_id, pid2)
    # Retryable: silent.
    assert "media_failed" not in await _notif_types(db, user_id)
    from app.modules.media.models import LocationMedia
    from sqlalchemy import select as _select

    row = (await db.execute(
        _select(LocationMedia).where(LocationMedia.id == pid2)
    )).scalar_one()
    row.attempts = media.MAX_PUBLISH_ATTEMPTS - 1
    await db.commit()
    with pytest.raises(RuntimeError):
        await media.publish_media(db, user_id, pid2)
    assert "media_failed" in await _notif_types(db, user_id)


@pytest.mark.asyncio
async def test_media_schedule_create_notifies(db, user_id):
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    res = await media.create_media(db, user_id, _photo(action="schedule", scheduled_on=future))
    assert res["media"]["status"] == "scheduled"
    assert await _notif_types(db, user_id) == ["media_scheduled"]


@pytest.mark.asyncio
async def test_sync_endpoint_admin_only(client):
    """C1: /sync triggers a GLOBAL publish/delete pass — only admins may call
    it. The real worker runs its own loop (posts/worker.py)."""
    r = client.post("/api/v1/media/sync", headers={"host": "localhost"})
    assert r.status_code == 401
