"""X publish adapter: Posts with media, and deletion.

The shared publish pipeline hands the adapter a caption, an optional media URL
and the channel token; everything X-specific (the 280-char Post model, the
media upload handshake, base64 JSON bodies) stays in this file. X has no
native scheduling, so ``scheduled_at`` is handled by Sayvors' job scheduler
before the adapter is ever called.

Tokens: X access tokens live two hours. The job handler refreshes them before
calling here (``fresh_access_token``), never in this file, so the adapter has
exactly one responsibility.
"""
from __future__ import annotations

import base64
import logging

import httpx

from .client import XClient, XError

logger = logging.getLogger(__name__)

# One Post may carry up to 4 photos, 1 GIF or 1 video. The composer enforces
# this through its single-media editor; the adapter still refuses to silently
# drop anything it cannot attach.
TEXT_LIMIT = 280
MAX_MEDIA_BYTES = 25 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
GIF_TYPES = {"image/gif"}
VIDEO_TYPES = {"video/mp4", "video/quicktime"}

# X rejects a chunk larger than this on the append step.
UPLOAD_CHUNK_BYTES = 4 * 1024 * 1024


async def _fetch_media(url: str) -> tuple[bytes, str]:
    """Download our own uploaded media, bounded in size.

    The URL is the one our media endpoint returned for this tenant's file, so
    it is not attacker-supplied, but the read is still capped: a runaway file
    must fail here, not inside X's upload.
    """
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("X media must be an uploaded http(s) URL")
    async with httpx.AsyncClient(timeout=60, follow_redirects=False) as http:
        resp = await http.get(url)
        if resp.status_code != 200:
            raise ValueError(f"media fetch failed ({resp.status_code})")
        length = resp.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_MEDIA_BYTES:
            raise ValueError("media is larger than X's 25 MB upload limit")
        data = resp.content
        mime = (resp.headers.get("content-type") or "").split(";")[0].strip()
    if not data or len(data) > MAX_MEDIA_BYTES:
        raise ValueError("media is empty or larger than X's 25 MB upload limit")
    return data, mime


async def _upload_image(client: XClient, data: bytes, mime: str) -> str:
    category = "tweet_gif" if mime in GIF_TYPES else "tweet_image"
    payload = await client.post("/media/upload", {
        "media": base64.b64encode(data).decode("ascii"),
        "media_category": category,
    })
    media_id = str((payload.get("data") or {}).get("id") or "")
    if not media_id:
        raise XError(0, "media upload returned no id")
    return media_id


async def _upload_video(client: XClient, data: bytes, mime: str) -> str:
    """initialize -> append chunks -> finalize, then wait for processing."""
    init = await client.post("/media/upload/initialize", {
        "media_type": mime,
        "media_category": "tweet_video",
        "total_bytes": len(data),
    })
    media_id = str((init.get("data") or {}).get("id") or "")
    if not media_id:
        raise XError(0, "video upload initialize returned no id")
    for index, start in enumerate(range(0, len(data), UPLOAD_CHUNK_BYTES)):
        chunk = data[start : start + UPLOAD_CHUNK_BYTES]
        await client.post(f"/media/upload/{media_id}/append", {
            "media": base64.b64encode(chunk).decode("ascii"),
            "segment_index": index,
        })
    await client.post(f"/media/upload/{media_id}/finalize", {})

    # Processing is asynchronous; X answers with check_after_secs while it
    # transcodes. A failed state is terminal and must surface.
    import asyncio

    for _ in range(30):
        status = await client.get(
            "/media/upload", {"media_id": media_id, "command": "STATUS"}
        )
        info = ((status.get("data") or {}).get("processing_info") or {})
        state = str(info.get("state") or "succeeded")
        if state == "succeeded":
            return media_id
        if state == "failed":
            reason = (info.get("error") or {}).get("message") or "processing failed"
            raise XError(0, f"video processing failed: {reason}")
        await asyncio.sleep(max(1, int(info.get("check_after_secs") or 2)))
    raise XError(0, "video processing timed out")


async def _upload_media(
    client: XClient, data: bytes, mime: str, media_type: str | None
) -> str:
    if mime in IMAGE_TYPES | GIF_TYPES:
        return await _upload_image(client, data, mime)
    if mime in VIDEO_TYPES or media_type == "video":
        return await _upload_video(client, data, mime or "video/mp4")
    raise ValueError(f"X does not accept this media type: {mime or 'unknown'}")


class XAdapter:
    """The publish pipeline's X provider (text + one media attachment)."""

    provider = "x"

    async def publish_post(
        self,
        token: str,
        asset_id: str,
        method: str,
        media_url: str | None,
        media_type: str | None,
        caption: str,
        description: str,
        scheduled_at: str | None,
    ) -> dict:
        text = (caption or "").strip()
        if not text and not media_url:
            raise ValueError("X needs text or media")
        if len(text) > TEXT_LIMIT:
            # Do not truncate: a silently shortened Post is not what the
            # merchant approved. The composer caps at 280 for the same reason.
            raise ValueError(
                f"X Posts are limited to {TEXT_LIMIT} characters ({len(text)} given)"
            )

        client = XClient(token)
        media_ids: list[str] = []
        if media_url:
            data, mime = await _fetch_media(media_url)
            media_ids.append(await _upload_media(client, data, mime, media_type))

        body: dict = {"text": text}
        if media_ids:
            body["media"] = {"media_ids": media_ids}
        payload = await client.post("/tweets", body)
        created = payload.get("data") or {}
        return {
            "id": str(created.get("id") or ""),
            "text": created.get("text"),
            "platform": "x",
            "asset_id": asset_id,
            "method": method,
            "media_ids": media_ids,
        }

    async def delete_post(self, token: str, post_id: str) -> dict:
        payload = await XClient(token).delete(f"/tweets/{post_id}")
        return {
            "deleted": bool((payload.get("data") or {}).get("deleted", True)),
            "id": post_id,
            "platform": "x",
        }
