"""The public /media-files route: no traversal, no inline HTML.

C-1 in the 2026-12-08 audit: the tenant segment was joined into the local
path unvalidated, so `GET /media-files/..%5C..%5C../.env` read the API's
secrets on a local-disk backend. These tests reproduce it and pin the fix.
"""
from pathlib import Path

import pytest

from app import main as app_main
from app.config import settings
from app.core import storage


@pytest.fixture()
def media_root(tmp_path, monkeypatch):
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setattr(settings, "MEDIA_DIR", str(root))
    monkeypatch.setattr(settings, "MEDIA_FORCE_LOCAL", True)
    return root


def test_a_tenant_with_separators_is_rejected():
    for tenant in ("..", "../..", "..\\..\\..", "a/b", "C:", "\\\\host\\share", ""):
        with pytest.raises(FileNotFoundError):
            storage._media_scope(tenant)


def test_a_normal_tenant_is_accepted():
    assert storage._media_scope("user-1") == "user-1"
    assert storage._media_scope("c21cb58b-cf49-4901-b687-f331d1ff5365")


def test_get_media_cannot_escape_the_media_root(media_root, tmp_path):
    secret = tmp_path / ".env"
    secret.write_text("JWT_SECRET=leak")

    with pytest.raises(FileNotFoundError):
        storage.get_media("..\\..", ".env")
    with pytest.raises(FileNotFoundError):
        storage.get_media("..", "env")


def test_get_media_reads_inside_the_tenant_folder(media_root):
    tenant_dir = media_root / "user-1"
    tenant_dir.mkdir()
    (tenant_dir / "pic.png").write_bytes(b"png")

    assert storage.get_media("user-1", "pic.png") == b"png"


def test_the_route_returns_404_for_a_traversal_attempt(client, media_root):
    res = client.get("/media-files/..%5C..%5C..%5C.env")
    assert res.status_code == 404


def test_html_is_never_served_inline(client, media_root):
    """Tenant-uploaded HTML must not run script on the API origin."""
    tenant_dir = media_root / "user-1"
    tenant_dir.mkdir()
    (tenant_dir / "evil.html").write_bytes(b"<script>alert(1)</script>")

    res = client.get("/media-files/user-1/evil.html")

    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/octet-stream")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in res.headers["content-disposition"]


def test_svg_is_not_inline_either(client, media_root):
    tenant_dir = media_root / "user-1"
    tenant_dir.mkdir()
    (tenant_dir / "evil.svg").write_bytes(b"<svg onload=alert(1)>")

    res = client.get("/media-files/user-1/evil.svg")

    assert res.headers["content-type"].startswith("application/octet-stream")


def test_an_image_is_still_served_inline(client, media_root):
    tenant_dir = media_root / "user-1"
    tenant_dir.mkdir()
    (tenant_dir / "pic.png").write_bytes(b"png")

    res = client.get("/media-files/user-1/pic.png")

    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert "content-disposition" not in res.headers
