"""Shared file storage: Google Cloud Storage with local-disk fallback.

Two classes of files, two buckets:
- MEDIA (owner photos/videos): stored in ``GCS_PUBLIC_BUCKET`` under
  ``media/{tenant}/{uuid}{ext}`` and served privately through the
  authenticated ``/media-files/{tenant}/{key}`` proxy. The bucket stays
  private — no ``allUsers`` IAM binding is required.
- DOCS (private): databank uploads, scrapes, exports in
  ``GCS_PRIVATE_BUCKET`` under ``docs/{databank}/{file}``; workers read them
  back with ``get_doc_bytes``.

Backend selection per class: GCS bucket when set, otherwise local disk
(UPLOAD_DIR layout, byte-identical to the historic paths). Authentication is
Application Default Credentials: ``gcloud auth application-default login``
locally, the attached VM service account on GCE. No JSON key file is needed.

The google-cloud-storage import is LAZY: without the package installed
(e.g. unit tests) only the local backend works, and GCS selection raises
a clear error only if actually attempted.
"""
import logging
import os
import re
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)


def _settings():
    from ..config import settings

    return settings


# ── backend selection ─────────────────────────────────────────────

def media_configured() -> bool:
    return _media_backend() != "local"


def docs_configured() -> bool:
    return _docs_backend() != "local"


def _media_backend() -> str:
    if _settings().MEDIA_FORCE_LOCAL:
        return "local"
    return "gcs" if (_settings().GCS_PUBLIC_BUCKET or "").strip() else "local"


def _docs_backend() -> str:
    return "gcs" if (_settings().GCS_PRIVATE_BUCKET or "").strip() else "local"


def _gcs_client():
    try:
        from google.cloud import storage as _gcs
    except ImportError as e:
        raise RuntimeError(
            "google-cloud-storage is not installed; cannot use GCS backend."
        ) from e
    return _gcs.Client()


# ── local layout (historic paths, unchanged) ──────────────────────

def _local_media_root() -> Path:
    path = Path(_settings().MEDIA_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


# One tenant id as exactly one path segment: no separators, no drive or UNC
# prefix, no "." / "..". Media URLs are public, so the tenant id in them is
# attacker-controlled.
_MEDIA_SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _media_scope(user_id: str) -> str:
    """The tenant segment of a media path, or FileNotFoundError.

    The public /media-files route splits the URL into tenant + key itself, so
    without this a tenant of ``..\\..\\..`` escaped the media root on a
    local-disk backend and read any file the process can (services/api/.env
    holds the JWT and Fernet secrets).
    """
    value = str(user_id or "").strip()
    if not _MEDIA_SCOPE.fullmatch(value):
        raise FileNotFoundError(f"invalid media tenant: {value[:40]!r}")
    return value


def _local_doc_path(databank_id: str, filename: str) -> Path:
    return Path(_settings().UPLOAD_DIR) / databank_id / filename


# ── media ─────────────────────────────────────────────────────────

def put_media(user_id: str, filename: str, data: bytes, content_type: str | None) -> tuple[str, str]:
    """Store a media file. Returns (storage_key, public_url).

    Objects are only ever served as image/*, video/* or audio/* (Meta's Send
    API fetches voice notes and photos by URL); a caller-supplied type outside
    that set (or a missing one) degrades to application/octet-stream so an
    attacker can never store renderable HTML/SVG on a served URL.
    """
    ext = Path(filename or "").suffix.lower()
    stored = f"{uuid.uuid4().hex}{ext}"
    safe_type = (
        content_type
        if content_type and (
            content_type.startswith("image/")
            or content_type.startswith("video/")
            or content_type.startswith("audio/")
        )
        else "application/octet-stream"
    )
    if _media_backend() == "gcs":
        settings = _settings()
        key = f"media/{user_id}/{stored}"
        blob = _gcs_client().bucket(settings.GCS_PUBLIC_BUCKET.strip()).blob(key)
        blob.upload_from_string(data, content_type=safe_type)
        # Bucket stays private: callers build the authenticated /media-files
        # URL, which get_media() resolves from this same GCS object.
        return key, ""
    dest = _local_media_root() / user_id / stored
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return stored, ""  # public URL needs the request origin; caller builds it


def delete_media(user_id: str, storage_key: str) -> dict:
    if _media_backend() == "gcs":
        key = storage_key
        if key.startswith(f"media/{user_id}/"):
            key = key[len("media/"):]
        elif not key.startswith(f"{user_id}/"):
            key = f"{user_id}/{Path(key).name}"
        full_key = f"media/{key}"
        _gcs_client().bucket(_settings().GCS_PUBLIC_BUCKET.strip()).blob(full_key).delete()
        return {"deleted": True, "bucket": _settings().GCS_PUBLIC_BUCKET.strip(), "key": full_key}
    target = _local_media_root() / user_id / Path(storage_key).name
    existed = target.exists()
    target.unlink(missing_ok=True)
    return {"deleted": existed, "key": f"{user_id}/{target.name}"}


# ── docs (private) ────────────────────────────────────────────────

def _doc_key(databank_id: str, filename: str) -> str:
    return f"docs/{databank_id}/{filename}"


def put_doc(databank_id: str, filename: str, data: bytes) -> dict | None:
    if _docs_backend() == "gcs":
        settings = _settings()
        _gcs_client().bucket(settings.GCS_PRIVATE_BUCKET.strip()).blob(
            _doc_key(databank_id, filename)
        ).upload_from_string(data, content_type="application/octet-stream")
        return {"operation": "upload", "bucket": settings.GCS_PRIVATE_BUCKET.strip(),
            "key": _doc_key(databank_id, filename), "size": len(data)}
    path = _local_doc_path(databank_id, filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"operation": "upload", "key": f"{databank_id}/{filename}", "size": len(data)}


def get_doc(databank_id: str, filename: str) -> bytes:
    if _docs_backend() == "gcs":
        from google.api_core.exceptions import NotFound as _NotFound

        try:
            return _gcs_client().bucket(
                _settings().GCS_PRIVATE_BUCKET.strip()
            ).blob(_doc_key(databank_id, filename)).download_as_bytes()
        except _NotFound as e:
            raise FileNotFoundError(f"Document file not found: {filename}") from e
    path = _local_doc_path(databank_id, filename)
    if not path.exists():
        raise FileNotFoundError(f"Document file not found: {path}")
    return path.read_bytes()


def get_doc_with_metadata(databank_id: str, filename: str) -> dict:
    """Read a private document and return its content plus backend metadata."""
    content = get_doc(databank_id, filename)
    if _docs_backend() == "gcs":
        bucket = _settings().GCS_PRIVATE_BUCKET.strip()
        blob = _gcs_client().bucket(bucket).blob(_doc_key(databank_id, filename))
        blob.reload()
        return {"content": content, "bucket": bucket, "key": _doc_key(databank_id, filename),
                "size": blob.size, "content_type": blob.content_type, "etag": blob.etag,
                "last_modified": blob.updated.isoformat() if blob.updated else None}
    return {"content": content, "bucket": None, "key": f"{databank_id}/{filename}",
            "size": len(content), "content_type": "application/octet-stream"}


def doc_download_url(databank_id: str, filename: str) -> str:
    """Authenticated proxy URL for a private document (ADC, no signing rights)."""
    from urllib.parse import quote

    return (
        f"/api/v1/storage/documents/{quote(databank_id, safe='')}"
        f"/{quote(filename, safe='')}"
    )


def presign_doc(databank_id: str, filename: str, expires_seconds: int = 900) -> str:
    """Backwards-compatible alias for the authenticated document proxy."""
    return doc_download_url(databank_id, filename)


def delete_doc(databank_id: str, filename: str) -> dict:
    if _docs_backend() == "gcs":
        _gcs_client().bucket(_settings().GCS_PRIVATE_BUCKET.strip()).blob(
            _doc_key(databank_id, filename)
        ).delete()
        return {"deleted": True, "bucket": _settings().GCS_PRIVATE_BUCKET.strip(),
                "key": _doc_key(databank_id, filename)}
    target = _local_doc_path(databank_id, filename)
    existed = target.exists()
    target.unlink(missing_ok=True)
    return {"deleted": existed, "key": f"{databank_id}/{filename}"}


def delete_bank(databank_id: str) -> dict:
    """Remove every file of one databank (best effort)."""
    if _docs_backend() == "gcs":
        try:
            bucket = _gcs_client().bucket(_settings().GCS_PRIVATE_BUCKET.strip())
            for blob in bucket.list_blobs(prefix=_doc_key(databank_id, "")):
                try:
                    blob.delete()
                except Exception:
                    pass
        except Exception as e:
            logger.debug("GCS bank delete failed for %s: %s", databank_id, e)
            return {"deleted": False, "reason": "provider_error"}
        return {"deleted": True, "bucket": _settings().GCS_PRIVATE_BUCKET.strip(),
                "prefix": _doc_key(databank_id, "")}
    import shutil

    target = Path(_settings().UPLOAD_DIR) / databank_id
    existed = target.exists()
    shutil.rmtree(target, ignore_errors=True)
    return {"deleted": existed, "prefix": databank_id}


def local_media_url(base_url: str, user_id: str, storage_key: str) -> str:
    settings = _settings()
    return (
        f"{base_url.rstrip('/')}{settings.MEDIA_PUBLIC_PATH}/{user_id}/{storage_key}"
    )


def storage_status() -> dict:
    """For health/debug endpoints: which backend each class uses (no secrets)."""
    settings = _settings()
    return {
        "media": _media_backend(),
        "docs": _docs_backend(),
        "media_bucket_set": bool((settings.GCS_PUBLIC_BUCKET or "").strip()),
        "docs_bucket_set": bool((settings.GCS_PRIVATE_BUCKET or "").strip()),
        "local_upload_dir": os.path.abspath(settings.UPLOAD_DIR),
    }


def update_media(user_id: str, storage_key: str, data: bytes, content_type: str) -> dict:
    """Replace a Sayvors-owned photo while retaining its storage key."""
    safe_type = (
        content_type if content_type.startswith(("image/", "video/"))
        else "application/octet-stream"
    )
    if _media_backend() == "gcs":
        settings = _settings()
        key = storage_key
        if key.startswith(f"media/{user_id}/"):
            key = key[len("media/"):]
        if not key.startswith(f"{user_id}/"):
            key = f"{user_id}/{Path(key).name}"
        full_key = f"media/{key}"
        bucket = settings.GCS_PUBLIC_BUCKET.strip()
        _gcs_client().bucket(bucket).blob(full_key).upload_from_string(data, content_type=safe_type)
        return {"operation": "update", "bucket": bucket, "key": full_key,
                "url": "", "size": len(data),
                "content_type": safe_type}
    target = _local_media_root() / user_id / Path(storage_key).name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"operation": "update", "key": f"{user_id}/{target.name}",
            "size": len(data), "content_type": safe_type}


def get_media(user_id: str, storage_key: str) -> bytes:
    """Read a media object from its configured backend.

    The tenant comes from a public URL, so it is validated as one path
    segment and every backend stays inside that tenant's namespace. The local
    backend additionally proves the resolved file is under the media root.
    """
    tenant = _media_scope(user_id)
    if _media_backend() == "gcs":
        key = storage_key
        if key.startswith(f"media/{tenant}/"):
            key = key[len("media/"):]
        if not key.startswith(f"{tenant}/"):
            key = f"{tenant}/{Path(key).name}"
        try:
            return _gcs_client().bucket(_settings().GCS_PUBLIC_BUCKET.strip()).blob(
                f"media/{key}"
            ).download_as_bytes()
        except Exception as e:
            if e.__class__.__name__ in {"NotFound", "NoSuchKey"}:
                raise FileNotFoundError(storage_key) from e
            raise
    root = _local_media_root()
    name = Path(storage_key).name
    if name in ("", ".", ".."):
        raise FileNotFoundError(storage_key)
    target = root / tenant / name
    resolved = target.resolve()
    if not resolved.is_relative_to(root.resolve()):
        # Belt and braces: the scope check already rejects separators, but a
        # future layout change must not silently reopen the traversal.
        raise FileNotFoundError(storage_key)
    if not resolved.exists():
        raise FileNotFoundError(storage_key)
    return resolved.read_bytes()


def public_media_base(request_base: str | None = None) -> str:
    """Origin used for public media URLs handed to providers and the feed.

    Google's Local Posts API fetches post images from ``sourceUrl`` itself, so
    the URL must be reachable from the public internet — it cannot be an
    internal ``http://`` host that only the API container can see. Prefer the
    configured PUBLIC_API_URL when it is a real https origin; otherwise fall
    back to the request's own origin (dev / unconfigured deployments).
    """
    configured = (_settings().PUBLIC_API_URL or "").strip().rstrip("/")
    if configured.startswith("https://") and "localhost" not in configured:
        return configured
    # A public request origin (a tunnel, a deployed API behind a proxy) is
    # already reachable from both the browser and the provider.
    base = (request_base or "").strip().rstrip("/")
    if base.startswith("https://") and "localhost" not in base:
        return base
    # Dev: the API origin is not reachable from the browser — the page is on
    # the web origin, which proxies /media-files to the API. Use FRONTEND_URL,
    # the origin the browser actually loads media from. In production
    # PUBLIC_API_URL is always a public https origin, so this is dev-only.
    frontend = (_settings().FRONTEND_URL or "").strip().rstrip("/")
    if frontend.startswith("https://") and "localhost" not in frontend:
        return frontend
    return (request_base or configured or "http://localhost:8000").rstrip("/")


def media_bytes_from_url(user_id: str | None, url: str) -> tuple[bytes, str]:
    """Resolve a stored media URL to ``(bytes, content_type)``.

    The Google publisher uses this to upload media bytes straight to Google
    (location media and staged post images), so no cloud bucket is needed for
    that path. Sayvors's own ``/media-files/{tenant}/{key}`` URLs are read
    straight from the backend — the tenant id is taken from the URL when the
    caller does not supply one. Anything else (an external image) is fetched
    through the SSRF-guarded fetcher, which also reports the *real* content
    type — a CDN can serve JPEG/WebP bytes under a ``.PNG`` name.
    """
    from mimetypes import guess_type

    settings = _settings()
    marker = f"{settings.MEDIA_PUBLIC_PATH.rstrip('/')}/"
    if marker in url:
        rest = url.split(marker, 1)[1].split("?", 1)[0]
        parts = rest.split("/", 1)
        if len(parts) == 2 and parts[1] and (user_id is None or parts[0] == user_id):
            tenant, key = parts[0], parts[1]
            ctype = guess_type(key)[0] or "application/octet-stream"
            return get_media(tenant, key), ctype
    from .pinned_http import fetch_pinned_media

    return fetch_pinned_media(url)


def list_media_objects(user_id: str) -> dict:
    """List only one tenant's media objects with storage metadata."""
    if _media_backend() == "gcs":
        bucket = _settings().GCS_PUBLIC_BUCKET.strip()
        blobs = _gcs_client().bucket(bucket).list_blobs(prefix=f"media/{user_id}/")
        items = [{"key": b.name.removeprefix(f"media/{user_id}/"), "size": b.size,
                  "etag": b.etag, "last_modified": b.updated.isoformat() if b.updated else None,
                  "url": None} for b in blobs]
        return {"bucket": bucket, "prefix": user_id, "count": len(items), "items": items}
    root = _local_media_root() / user_id
    items = (
        [{"key": p.name, "size": p.stat().st_size, "url": None}
         for p in root.iterdir() if p.is_file()]
        if root.exists() else []
    )
    return {"bucket": None, "prefix": user_id, "count": len(items), "items": items}
