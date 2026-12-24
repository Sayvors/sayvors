"""E2E checks for reports and media."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _dismiss_first_visit_tour,
    _http_multipart,
    _login_web,
    _log,
    _new_context,
    _save_failure_screenshot,
    _session_cookie_header,
    _session_csrf,
)


def _get_bytes(url: str, headers: dict) -> tuple[int, dict, bytes]:
    """GET returning raw bytes (reports and media are binary).

    A real user agent is required: the edge (Cloudflare) rejects the default
    ``Python-urllib`` client with 403 before the request reaches the API.
    """
    req = urllib.request.Request(
        url, headers={**headers, "User-Agent": "SayvorsE2E/1.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return (
                resp.status,
                {k.lower(): v for k, v in resp.headers.items()},
                resp.read(),
            )
    except urllib.error.HTTPError as exc:
        return (
            exc.code,
            {k.lower(): v for k, v in (exc.headers or {}).items()},
            exc.read(),
        )


def _png_bytes(width: int = 640, height: int = 360) -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (width, height), (61, 29, 110)).save(buffer, format="PNG")
    return buffer.getvalue()


def _check_reports_media(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Real report document round-trip and real media processing.

    A generated report must be listed, downloadable and deleted, and its
    preview must follow the documented contract (PNG for a PDF, 404 for an
    HTML-only report). Media is processed as actual image bytes: upload and
    serve back, convert, crop (verified dimensions), banner analysis and the
    queued banner check.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    api = api_url.rstrip("/")
    channel = fixtures["google_channel_id"]
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)
        session_headers = {
            "Cookie": _session_cookie_header(context),
            "X-CSRF-Token": _session_csrf(context),
        }

        # ── Reports ────────────────────────────────────────────────────────
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        generated = _browser_fetch(
            page,
            "POST",
            "/api/v1/reports/generate",
            {"channel_id": channel, "month": month},
        )
        report = generated.get("data") or {}
        report_id = report.get("id") or ""
        if generated["status"] != 200 or not report_id:
            raise AssertionError(f"Report generation failed: {generated}")

        listing = _browser_fetch(
            page, "GET", f"/api/v1/reports?channel_id={channel}"
        )
        if not any(
            row.get("id") == report_id for row in (listing.get("data") or [])
        ):
            raise AssertionError(f"Generated report is missing from the archive: {listing}")

        status, headers, document = _get_bytes(
            f"{api}/api/v1/reports/{report_id}/download", session_headers
        )
        mime = (headers.get("content-type") or "").split(";")[0].strip()
        if status != 200 or not document:
            raise AssertionError(f"Report download failed: {status} ({mime})")
        if "attachment" not in (headers.get("content-disposition") or ""):
            raise AssertionError("Report download is missing the attachment disposition")

        # Documented preview contract: page 1 PNG for a PDF, 404 otherwise.
        prev_status, _, preview = _get_bytes(
            f"{api}/api/v1/reports/{report_id}/preview", session_headers
        )
        if mime == "application/pdf":
            if prev_status != 200 or not preview.startswith(b"\x89PNG"):
                raise AssertionError(
                    f"PDF report has no PNG preview: {prev_status}"
                )
        elif prev_status != 404:
            raise AssertionError(
                f"A {mime} report must have no preview (404), got {prev_status}"
            )

        deleted = _browser_fetch(
            page, "DELETE", f"/api/v1/reports/{report_id}"
        )
        if deleted["status"] != 204:
            raise AssertionError(f"Report delete failed: {deleted}")
        status, _, _ = _get_bytes(
            f"{api}/api/v1/reports/{report_id}/download", session_headers
        )
        if status != 404:
            raise AssertionError(f"Deleted report is still downloadable: {status}")
        _log(f"report {report_id} generated/{mime} downloaded/preview/deleted")

        # ── Media ──────────────────────────────────────────────────────────
        png = _png_bytes()
        up_status, _, up_body = _http_multipart(
            f"{api}/api/v1/media/upload",
            files={"file": ("e2e-banner.png", png, "image/png")},
            extra_headers=session_headers,
        )
        if up_status != 200:
            raise AssertionError(f"Media upload failed: {up_status} {up_body[:300]}")
        uploaded = json.loads(up_body)
        image_url = uploaded.get("image_url") or ""
        if not image_url.startswith("http") or uploaded.get("content_type") != "image/png":
            raise AssertionError(f"Media upload returned an unexpected payload: {uploaded}")
        served_status, _, served = _get_bytes(image_url, {})
        if served_status != 200 or not served.startswith(b"\x89PNG"):
            raise AssertionError(
                f"Uploaded media is not served back: {served_status} {image_url}"
            )

        conv_status, conv_headers, converted = _http_multipart(
            f"{api}/api/v1/media/convert",
            files={"file": ("e2e.png", png, "image/png")},
            extra_headers=session_headers,
        )
        if conv_status != 200 or not converted:
            raise AssertionError(f"Media convert failed: {conv_status}")

        crop_status, _, cropped = _http_multipart(
            f"{api}/api/v1/media/crop",
            fields={"x": 10, "y": 10, "w": 100, "h": 50},
            files={"file": ("e2e.png", png, "image/png")},
            extra_headers=session_headers,
        )
        if crop_status != 200:
            raise AssertionError(f"Media crop failed: {crop_status} {cropped[:200]}")
        from PIL import Image

        if Image.open(BytesIO(cropped)).size != (100, 50):
            raise AssertionError(
                f"Crop returned {Image.open(BytesIO(cropped)).size}, expected (100, 50)"
            )

        banner_status, _, banner_body = _http_multipart(
            f"{api}/api/v1/media/analyze-banner",
            files={"file": ("e2e-banner.png", png, "image/png")},
            extra_headers=session_headers,
        )
        if banner_status != 200:
            raise AssertionError(
                f"Banner analysis failed: {banner_status} {banner_body[:300]}"
            )
        verdict = json.loads(banner_body)
        if not isinstance(verdict, dict) or not verdict:
            raise AssertionError(f"Banner analysis returned nothing: {verdict}")

        check_status, _, check_body = _http_multipart(
            f"{api}/api/v1/media/banner-checks",
            files={"file": ("e2e-banner.png", png, "image/png")},
            extra_headers=session_headers,
        )
        if check_status != 200:
            raise AssertionError(
                f"Banner check enqueue failed: {check_status} {check_body[:300]}"
            )
        check_id = (json.loads(check_body) or {}).get("id") or ""
        if not check_id:
            raise AssertionError("Banner check returned no id")
        deadline = time.time() + 45
        last: dict = {}
        while time.time() < deadline:
            resp = _browser_fetch(
                page, "GET", f"/api/v1/media/banner-checks/{check_id}"
            )
            last = resp.get("data") or {}
            if last.get("status") in ("done", "failed"):
                break
            time.sleep(2)
        if last.get("status") != "done":
            raise AssertionError(f"Banner check did not complete: {last}")
        _log(
            f"media verified: upload+serve, convert, crop {Image.open(BytesIO(cropped)).size}, "
            f"banner analysis, queued check {check_id} done"
        )

        if errors:
            raise AssertionError(
                "Browser errors during reports/media:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "reports-media")
        raise
    finally:
        _close_context(context)
