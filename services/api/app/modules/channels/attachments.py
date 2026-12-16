"""Filename and MIME rules for conversation attachments.

A customer-supplied filename is display-only: it never becomes a path segment.
The stored object key is always generated from the message id (inbound) or a
UUID (outbound), with a suffix derived from the name only when it is a short,
safe token. This keeps a crafted filename from escaping the private store while
still showing the customer's real name in the inbox.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path

# Common document/image types get a stable suffix even when the customer's
# filename has none (Meta sometimes omits it on forwarded media).
EXTENSIONS_BY_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}

_SAFE_SUFFIX = re.compile(r"^[A-Za-z0-9]{1,8}$")


def storage_suffix(mime: str, original: str | None) -> str:
    """A safe suffix for a generated storage key."""
    suffix = Path(original or "").suffix.lstrip(".")
    if suffix and _SAFE_SUFFIX.match(suffix):
        return f".{suffix.lower()}"
    return EXTENSIONS_BY_MIME.get(mime, ".bin")


def display_name(original: str | None, suffix: str) -> str:
    """Customer-facing filename: basename only, printable, bounded."""
    name = Path(str(original or "").replace("\\", "/")).name.strip()
    name = "".join(ch for ch in name if ch.isprintable())[:200]
    return name or f"attachment{suffix}"


def normalize_mime(mime: str | None, filename: str | None) -> str:
    """The MIME type to store and send, with a filename-derived fallback."""
    value = (mime or "").split(";")[0].strip().lower()
    if value and value != "application/octet-stream":
        return value[:100]
    guessed, _ = mimetypes.guess_type(filename or "")
    return (guessed or "application/octet-stream")[:100]


def sniff_mime(blob: bytes) -> str | None:
    """Detect a few safe inline media types from magic bytes.

    Meta CDNs sometimes declare voice notes as ``video/mp4`` or
    ``application/octet-stream`` and stickers without a usable type; the bytes
    are authoritative. Only fixed raster/audio types are ever returned, never
    anything a browser could execute.
    """
    if not blob:
        return None
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image/webp"
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if blob[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if blob[:4] == b"OggS":
        return "audio/ogg"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WAVE":
        return "audio/wav"
    if blob[:3] == b"ID3" or blob[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if blob[4:8] == b"ftyp":
        return "video/mp4"
    return None


_AUDIO_KINDS = {"audio", "voice"}


def media_mime_for_kind(kind: str, fetched: str | None, blob: bytes) -> str:
    """Mime for a stored inbound attachment, fixing CDN/declared mismatches.

    Voice notes shared with audio-only MP4 files (the CDN labels them
    ``video/mp4``), and stickers arrive with missing or octet-stream types.
    The webhook kind plus the bytes' magic numbers decide what the inbox
    serves back inline.
    """
    base = (fetched or "").split(";")[0].strip().lower()
    sniffed = sniff_mime(blob)
    if kind in _AUDIO_KINDS:
        if sniffed in ("audio/ogg", "audio/mpeg", "audio/wav"):
            return sniffed
        if sniffed == "video/mp4":
            return "audio/mp4"
        if base in (
            "video/mp4", "audio/mp4", "audio/m4a", "audio/x-m4a",
            "application/octet-stream", "",
        ):
            return "audio/mp4"
        if base.startswith("audio/"):
            return base
        return "audio/mp4"
    if kind in ("image", "sticker"):
        if sniffed and sniffed.startswith("image/"):
            return sniffed
        if base.startswith("image/") and base != "image/svg+xml":
            return base
        return "image/webp" if kind == "sticker" else "image/jpeg"
    if sniffed and (sniffed.startswith("audio/") or sniffed.startswith("image/")):
        return sniffed
    return base or "application/octet-stream"
