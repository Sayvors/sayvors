"""Shared file storage: local backend roundtrips + GCS selection logic.

GCS itself is never touched here (no credentials in tests): selection is
verified by flags and a fake client, so this suite passes without ADC.
"""
import pytest

from app.config import settings
from app.core import storage


@pytest.fixture
def _dirs(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path / "uploads" / "media"))
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "")
    return tmp_path


def test_media_roundtrip_local(_dirs, tmp_path):
    key, public_url = storage.put_media("u1", "shop.jpg", b"data-bytes", "image/jpeg")
    assert public_url == ""  # local backend: caller builds origin URL
    assert (tmp_path / "uploads" / "media" / "u1" / key).read_bytes() == b"data-bytes"
    url = storage.local_media_url("https://api.example.com/", "u1", key)
    assert url == f"https://api.example.com/media-files/u1/{key}"
    assert key.endswith(".jpg")
    storage.delete_media("u1", key)
    assert not (tmp_path / "uploads" / "media" / "u1" / key).exists()


def test_media_bytes_from_url_reads_sayvors_url_from_storage(_dirs):
    """The publisher resolves its own /media-files URL back to bytes, so a
    banner needs no public bucket and no self-HTTP fetch."""
    key, _ = storage.put_media("u1", "banner.png", b"png-bytes", "image/png")
    url = storage.local_media_url("https://api.example.com", "u1", key)
    data, ctype = storage.media_bytes_from_url("u1", url)
    assert data == b"png-bytes"
    assert ctype == "image/png"


def test_public_media_base_prefers_configured_public_origin(monkeypatch):
    """Post images are fetched by Google, so the URL must be a real public
    origin — never an internal http:// host from request.base_url."""
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "https://api.sayvors.com/")
    assert storage.public_media_base("http://internal:8000") == "https://api.sayvors.com"


def test_public_media_base_falls_back_to_request_origin(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "http://localhost:8000")
    assert storage.public_media_base("https://dev-api.sayvors.com/") == "https://dev-api.sayvors.com"


def test_public_media_base_uses_frontend_origin_when_api_is_local(monkeypatch):
    """Dev: the browser is on the web origin, which proxies /media-files to
    the API. The API's own origin is unreachable from the page, so media URLs
    must be built from FRONTEND_URL or the feed thumbnail cannot load."""
    monkeypatch.setattr(settings, "PUBLIC_API_URL", "http://localhost:8000")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://dev-web.sayvors.com")
    assert (
        storage.public_media_base("https://localhost:8000/")
        == "https://dev-web.sayvors.com"
    )


def test_docs_roundtrip_local(_dirs, tmp_path):
    storage.put_doc("bank1", "doc1.txt", b"hello world")
    assert storage.get_doc("bank1", "doc1.txt") == b"hello world"
    # Legacy layout preserved: UPLOAD_DIR/<bank>/<file>, no migration.
    assert (tmp_path / "uploads" / "bank1" / "doc1.txt").exists()
    storage.put_doc("bank1", "doc2.txt", b"second")
    storage.delete_doc("bank1", "doc1.txt")
    with pytest.raises(FileNotFoundError):
        storage.get_doc("bank1", "doc1.txt")
    storage.delete_bank("bank1")
    assert not (tmp_path / "uploads" / "bank1").exists()


def test_get_missing_doc_raises(_dirs):
    with pytest.raises(FileNotFoundError):
        storage.get_doc("no-bank", "nope.txt")


def test_backend_selection(monkeypatch):
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "")
    assert storage.media_configured() is False
    assert storage.docs_configured() is False
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "sayvors-media")
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "sayvors-private")
    assert storage.media_configured() is True
    assert storage.docs_configured() is True
    status = storage.storage_status()
    assert status["media"] == "gcs" and status["docs"] == "gcs"
    assert status["media_bucket_set"] is True and status["docs_bucket_set"] is True


def test_media_force_local_overrides_only_media(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "sayvors-media")
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "sayvors-private")
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setattr(settings, "MEDIA_FORCE_LOCAL", True)

    assert storage.storage_status()["media"] == "local"
    assert storage.storage_status()["docs"] == "gcs"  # docs unaffected
    key, public_url = storage.put_media("u1", "photo.jpg", b"jpeg", "image/jpeg")
    assert public_url == ""
    assert (tmp_path / "media" / "u1" / key).read_bytes() == b"jpeg"


def test_gcs_without_package_raises_clear_error(monkeypatch):
    """Without google-cloud-storage installed, GCS use fails loudly —
    never silently writes locally instead."""
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "sayvors-media")
    try:
        import google.cloud.storage  # noqa: F401

        pytest.skip("google-cloud-storage installed; selection covered above")
    except ImportError:
        with pytest.raises(RuntimeError, match="google-cloud-storage is not installed"):
            storage.put_media("u1", "a.jpg", b"x", "image/jpeg")


def test_gcs_media_uses_private_proxy_urls(monkeypatch):
    """No public IAM or signed URLs: media is served via /media-files."""
    monkeypatch.setattr(settings, "GCS_PUBLIC_BUCKET", "sayvors-media")
    calls = []

    class _Blob:
        def __init__(self, name):
            self.name = name
            self.size = 3
            self.etag = "e"
            self.updated = None

        def upload_from_string(self, data, content_type=None):
            calls.append(("upload", self.name, content_type))

        def upload_from_filename(self, filename, content_type=None):
            calls.append(("upload_file", self.name, filename))

        def download_as_bytes(self):
            return b"jpeg"

        def delete(self):
            calls.append(("delete", self.name))

    class _Bucket:
        def blob(self, name):
            return _Blob(name)

        def list_blobs(self, prefix):
            return [_Blob(prefix + "photo.jpg")]

    class _Client:
        def bucket(self, name):
            calls.append(("bucket", name))
            return _Bucket()

    monkeypatch.setattr(storage, "_gcs_client", lambda: _Client())
    key, public_url = storage.put_media("u1", "photo.jpg", b"jpeg", "image/jpeg")
    assert public_url == ""
    assert storage.local_media_url("https://api.example.com", "u1", key) == (
        f"https://api.example.com/media-files/u1/{key}"
    )
    assert storage.get_media("u1", key) == b"jpeg"
    assert storage.update_media("u1", key, b"new", "image/jpeg")["bucket"] == "sayvors-media"
    assert storage.list_media_objects("u1")["items"][0]["url"] is None
    assert storage.delete_media("u1", key)["deleted"] is True
    assert ("upload", key, "image/jpeg") in calls


def test_gcs_private_docs_use_authenticated_proxy(monkeypatch):
    """Private docs and backups never need signBlob rights or a JSON key."""
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "sayvors-private")
    calls = []

    class _Blob:
        def __init__(self, name):
            self.name = name
            self.size = 5
            self.content_type = "application/octet-stream"
            self.etag = "e"
            self.updated = None

        def upload_from_string(self, data, content_type=None):
            calls.append(("upload", self.name, data))

        def download_as_bytes(self):
            return b"hello"

        def reload(self):
            pass

        def delete(self):
            calls.append(("delete", self.name))

    class _Bucket:
        def blob(self, name):
            return _Blob(name)

        def list_blobs(self, prefix):
            return [_Blob(prefix + "doc1.txt")]

    class _Client:
        def bucket(self, name):
            calls.append(("bucket", name))
            return _Bucket()

    monkeypatch.setattr(storage, "_gcs_client", lambda: _Client())
    assert storage.put_doc("bank1", "doc1.txt", b"hello")["key"] == "docs/bank1/doc1.txt"
    assert storage.get_doc("bank1", "doc1.txt") == b"hello"
    assert storage.get_doc_with_metadata("bank1", "doc1.txt")["content"] == b"hello"
    assert storage.doc_download_url("bank1", "doc1.txt") == (
        "/api/v1/storage/documents/bank1/doc1.txt"
    )
    assert storage.presign_doc("bank1", "doc1.txt") == (
        "/api/v1/storage/documents/bank1/doc1.txt"
    )
    assert storage.delete_doc("bank1", "doc1.txt")["deleted"] is True
    assert storage.delete_bank("bank1")["deleted"] is True
