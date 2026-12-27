from __future__ import annotations

import base64
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.modules.admin.models import AdminNotification
from app.modules.audit import collect
from app.modules.audit import report as audit_report
from app.modules.audit import worker as audit_worker
from app.modules.audit.collect import AuditConfigurationError, AuditTransientError
from app.modules.audit.models import AuditRequest
from app.modules.email.models import EmailOutbox

pytestmark = pytest.mark.asyncio
NOW = datetime.now(timezone.utc)
TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"
FAKE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def _snapshot(**overrides):
    base = {
        "generated_at": NOW.isoformat(),
        "language": "en",
        "source": "google_places_api",
        "limited": False,
        "warnings": [],
        "no_business_yet": False,
        "business": {
            "name": "Tamama Cafe",
            "address": "King Fahd Rd, Riyadh",
            "phone": "+966500000001",
            "website": "https://tamama.example",
            "maps_url": "https://maps.google.com/?cid=123",
            "category": "Coffee shop",
            "types": ["coffee_shop"],
            "status": "OPERATIONAL",
            "rating": 4.6,
            "review_count": 120,
            "has_hours": True,
            "hours": ["Monday: 7 AM–11 PM"],
            "photo_count": 8,
            "photos_capped": False,
            "description": "Specialty coffee, breakfast and desserts in Riyadh since 2018, with delivery and catering.",
            "latitude": 24.7,
            "longitude": 46.6,
        },
        "reviews": {
            "rating": 4.6,
            "count": 120,
            "sample_size": 3,
            "avg_sample": 4.0,
            "low_star_recent": 1,
            "samples": [
                {"rating": 2, "relative_time": "2 days ago", "excerpt": "Long wait.", "has_reply": False},
                {"rating": 5, "relative_time": "1 week ago", "excerpt": "Great coffee.", "has_reply": True},
            ],
        },
        "website": {
            "url": "https://tamama.example",
            "checked": True,
            "reachable": True,
            "https": True,
            "status_code": 200,
            "final_url": "https://tamama.example/",
            "redirects": 0,
            "title": "Tamama Cafe",
            "description": "Coffee and breakfast in Riyadh",
            "viewport": True,
            "error": None,
        },
    }
    base.update(overrides)
    return base


def _no_business_snapshot(language="en"):
    return {
        "generated_at": NOW.isoformat(),
        "language": language,
        "source": "none",
        "limited": False,
        "warnings": [],
        "no_business_yet": True,
        "business": {"name": None, "address": None, "website": None, "photo_count": None},
        "reviews": {"rating": None, "count": None, "sample_size": 0, "samples": []},
        "website": {"url": None, "checked": False, "error": None},
    }


def _lead_payload(email: str, *, no_business_yet: bool = False, locale: str = "en"):
    return {
        "id": str(uuid.uuid4()),
        "event": "audit.requested",
        "name": "Syab Ahmad",
        "email": email,
        "mobile": "+966535643335",
        "locale": locale,
        "place_id": None if no_business_yet else "ChIJ-test-place",
        "no_business_yet": no_business_yet,
        "gmaps_link": None,
        "status": "received",
        "raw_payload": {},
        "attempts": 0,
        "created_at": NOW,
        "updated_at": NOW,
        "received_at": NOW,
    }


async def _seed_lead(db, email: str, **kwargs) -> AuditRequest:
    row = AuditRequest(**_lead_payload(email, **kwargs))
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


# ── report building/rendering ───────────────────────────────────────────────


async def test_audit_report_scoring_recommendations_and_escaping():
    report = audit_report.build_audit_report(_snapshot())
    assert report["score"] is not None and report["score"] >= 80
    assert report["grade"] in ("excellent", "good")
    assert report["no_business_yet"] is False
    keys = {c["key"]: c for c in report["checks"]}
    assert keys["name"]["status"] == "pass"
    assert keys["phone"]["status"] == "pass"
    assert keys["website_reachable"]["status"] == "pass"
    assert keys["recent_reviews"]["status"] == "warn"

    weak_snapshot = _snapshot()
    weak_snapshot["business"].update({
        "phone": None,
        "website": None,
        "has_hours": False,
        "hours": [],
        "photo_count": 0,
        "description": "",
    })
    weak_snapshot["reviews"].update({"rating": 3.0, "count": 2, "sample_size": 3, "low_star_recent": 3})
    weak_snapshot["website"] = {"url": None, "checked": False}
    weak = audit_report.build_audit_report(weak_snapshot)
    assert weak["score"] < report["score"]
    rec_keys = {item["key"] for item in weak["recommendations"]}
    assert {"phone", "website", "hours", "photos", "rating", "review_volume"} <= rec_keys
    assert weak["recommendations"][0]["priority"] == "high"

    # A failed website fetch lowers the score and gets an explicit recommendation.
    bad_site = _snapshot()
    bad_site["website"].update({"checked": True, "reachable": False, "status_code": None, "error": "Timeout"})
    bad_report = audit_report.build_audit_report(bad_site)
    checks = {c["key"]: c for c in bad_report["checks"]}
    assert checks["website_reachable"]["status"] == "fail"
    assert "website_reachable" in {r["key"] for r in bad_report["recommendations"]}

    # XSS-ish business name is escaped in the HTML output.
    xs = _snapshot()
    xs["business"]["name"] = "<script>alert(1)</script>"
    report = audit_report.build_audit_report(xs)
    html = audit_report.render_audit_report_html(report)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "Sayvors" in html and "Priority actions" in html

    # Arabic report is RTL with Arabic labels.
    ar_snapshot = _snapshot(language="ar")
    ar_report = audit_report.build_audit_report(ar_snapshot)
    assert ar_report["language"] == "ar"
    ar_html = audit_report.render_audit_report_html(ar_report)
    assert 'dir="rtl"' in ar_html
    assert "الإجراءات ذات الأولوية" in ar_html
    assert "Priority actions" not in ar_html  # Arabic copy, not mixed English section titles


async def test_audit_report_limited_source_and_no_business_escape_hatch():
    limited = _snapshot(limited=True, source="google_maps_free", warnings=["Free data used."])
    limited["business"].update({"phone": None, "website": None, "hours": [], "description": None, "photo_count": None})
    limited["website"] = {"url": None, "checked": False}
    report = audit_report.build_audit_report(limited)
    checks = {c["key"]: c for c in report["checks"]}
    for key in ("phone", "website", "hours", "photos", "description", "status"):
        assert checks[key]["status"] == "unknown"
    assert "Free data used." in report["warnings"]
    assert report["score"] is not None  # scored from known fields only

    no_business = audit_report.build_audit_report(_no_business_snapshot())
    assert no_business["score"] is None
    assert no_business["grade"] == "not_started"
    assert no_business["checks"] == []
    rec_keys = [r["key"] for r in no_business["recommendations"]]
    assert rec_keys[0] == "setup_profile"
    assert "setup_core" in rec_keys and "setup_reviews" in rec_keys
    html = audit_report.render_audit_report_html(no_business)
    assert "No Google Business Profile yet" in html or "No Google Business Profile" in html
    assert "Create or claim your free Google Business Profile" in html

    ar_nb = audit_report.build_audit_report(_no_business_snapshot("ar"))
    assert ar_nb["language"] == "ar"
    assert any("Google Business Profile" in r["text"] for r in ar_nb["recommendations"])


async def test_audit_pdf_fallback_produces_valid_multipage_pdf():
    report = audit_report.build_audit_report(_snapshot())
    pdf = await audit_report.render_audit_pdf(
        audit_report.render_audit_report_html(report), report
    )
    data, renderer = pdf
    assert data.startswith(b"%PDF-")
    assert data.rstrip().endswith(b"%%EOF")
    assert renderer in ("chromium", "pillow_fallback")
    assert len(data) > 1500


# ── collection helpers ──────────────────────────────────────────────────────


class _FakePage:
    status = 200
    final_url = "https://tamama.example/"
    redirect_chain = ["https://tamama.example", "https://tamama.example/"]
    content_type = "text/html"
    headers: dict = {}
    body = (
        b"<html><head><title>Tamama Cafe</title>"
        b"<meta name='description' content='Coffee in Riyadh'>"
        b"<meta name='viewport' content='width=device-width, initial-scale=1'>"
        b"</head><body>Hello</body></html>"
    )


async def test_collect_places_parsing_website_check_and_no_business(monkeypatch):
    payload = {
        "id": "ChIJ-test-place",
        "displayName": {"text": "Tamama Cafe"},
        "formattedAddress": "King Fahd Rd, Riyadh",
        "nationalPhoneNumber": "0500000001",
        "websiteUri": "https://tamama.example",
        "googleMapsUri": "https://maps.google.com/?cid=1",
        "rating": 4.6,
        "userRatingCount": 120,
        "businessStatus": "OPERATIONAL",
        "primaryTypeDisplayName": {"text": "Coffee shop"},
        "types": ["coffee_shop", "cafe"],
        "regularOpeningHours": {"weekdayDescriptions": ["Monday: 7 AM–11 PM"]},
        "photos": [{"name": "places/ChIJ-test-place/photos/1"}],
        "editorialSummary": {"text": "Specialty coffee and breakfast."},
        "location": {"latitude": 24.7, "longitude": 46.6},
        "reviews": [
            {
                "rating": 1,
                "relativePublishTimeDescription": "1 day ago",
                "text": {"text": "Bad service"},
                "authorAttribution": {"displayName": "Customer"},
            }
        ],
    }

    async def fake_fetch(place_id):
        assert place_id == "ChIJ-test-place"
        return payload

    def fake_evidence(url, **kwargs):
        assert url == "https://tamama.example"
        return _FakePage()

    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")
    monkeypatch.setattr(collect, "_fetch_places_api", fake_fetch)
    monkeypatch.setattr(collect, "fetch_pinned_evidence", fake_evidence)

    class Lead:
        place_id = "ChIJ-test-place"
        gmaps_link = None
        no_business_yet = False
        locale = "en"

    snapshot = await collect.collect_audit_data(Lead(), now=NOW)
    assert snapshot["source"] == "google_places_api"
    assert snapshot["business"]["name"] == "Tamama Cafe"
    assert snapshot["business"]["category"] == "Coffee shop"
    assert snapshot["business"]["photo_count"] == 1
    assert snapshot["reviews"]["rating"] == 4.6
    assert snapshot["reviews"]["low_star_recent"] == 1
    assert snapshot["reviews"]["samples"][0]["excerpt"] == "Bad service"
    assert snapshot["website"]["reachable"] is True
    assert snapshot["website"]["https"] is True
    assert snapshot["website"]["viewport"] is True
    assert snapshot["website"]["title"] == "Tamama Cafe"
    assert snapshot["website"]["description"] == "Coffee in Riyadh"

    class NoBizLead:
        place_id = None
        gmaps_link = None
        no_business_yet = True
        locale = "ar"

    nb = await collect.collect_audit_data(NoBizLead(), now=NOW)
    assert nb["no_business_yet"] is True
    assert nb["source"] == "none"
    assert nb["language"] == "ar"

    assert collect.place_id_from_link(
        "https://www.google.com/maps/place/?q=place_id:ChIJN1t_tDeuEmsRUsoyG83frY4"
    ) == "ChIJN1t_tDeuEmsRUsoyG83frY4"


# ── worker pipeline ─────────────────────────────────────────────────────────


async def _patch_success(monkeypatch, *, snapshot=None, language="en"):
    stored: dict[str, bytes] = {}
    if snapshot is None:
        sample = _snapshot(language=language)
    else:
        sample = snapshot

    async def fake_collect(lead, *, now=None):
        if getattr(lead, "no_business_yet", False):
            return _no_business_snapshot(language)
        return dict(sample)

    async def fake_render_pdf(html, report):
        assert "<html" in html
        return FAKE_PDF, "test_pdf"

    def fake_put_doc(bucket, key, data):
        stored[f"{bucket}/{key}"] = data
        return {"key": key}

    monkeypatch.setattr(audit_worker, "collect_audit_data", fake_collect)
    monkeypatch.setattr(audit_worker, "render_audit_pdf", fake_render_pdf)
    monkeypatch.setattr(audit_worker, "put_doc", fake_put_doc)
    return stored


async def test_audit_worker_sweep_generates_pdf_and_queues_email(db, monkeypatch):
    from conftest import TEST_SESSION

    lead = await _seed_lead(db, "syab@example.com")
    stored = await _patch_success(monkeypatch)

    result = await audit_worker.run_audit_sweep(now=NOW, session_factory=TEST_SESSION)
    assert result["claimed"] == 1
    assert result["processed"] == 1
    assert result["emailed"] == 1
    assert result["failed"] == 0

    await db.refresh(lead)
    assert lead.status == "emailed"
    assert lead.email_status == "queued"
    assert lead.attempts == 1
    assert lead.report_pdf_key == f"{lead.id}/report.pdf"
    assert f"audit-reports/{lead.id}/report.pdf" in stored
    assert stored[f"audit-reports/{lead.id}/report.pdf"] == FAKE_PDF
    assert stored[f"audit-reports/{lead.id}/report.html"].startswith(b"<!DOCTYPE html>")
    assert lead.audit_report["score"] is not None
    assert lead.audit_report["pdf_renderer"] == "test_pdf"

    outbox = list((await db.execute(select(EmailOutbox))).scalars().all())
    assert len(outbox) == 1
    email = outbox[0]
    assert email.to_email == "syab@example.com"
    assert "Tamama Cafe" in email.subject
    assert "Sayvors" in email.html
    assert email.attachments and email.attachments[0]["filename"].startswith("sayvors-audit-")
    assert base64.b64decode(email.attachments[0]["content"]) == FAKE_PDF

    notes = list(
        (await db.execute(select(AdminNotification))).scalars().all()
    )
    assert any("Audit report ready" in n.title for n in notes)

    # A second sweep with nothing due claims nothing (idempotent).
    again = await audit_worker.run_audit_sweep(now=NOW, session_factory=TEST_SESSION)
    assert again["claimed"] == 0
    assert (await db.execute(select(func.count(EmailOutbox.id)))).scalar_one() == 1


async def test_audit_worker_no_business_uses_arabic_report(db, monkeypatch):
    from conftest import TEST_SESSION

    lead = await _seed_lead(db, "arabic@example.com", no_business_yet=True, locale="ar")
    await _patch_success(monkeypatch, language="ar")
    result = await audit_worker.run_audit_sweep(now=NOW, session_factory=TEST_SESSION)
    assert result["emailed"] == 1
    await db.refresh(lead)
    assert lead.status == "emailed"
    assert lead.audit_report["language"] == "ar"
    assert lead.audit_report["no_business_yet"] is True
    assert lead.audit_report["score"] is None
    email = (await db.execute(select(EmailOutbox))).scalars().one()
    assert "تقرير Sayvors" in email.subject


async def test_audit_worker_retries_transient_and_fails_config_terminally(db, monkeypatch):
    from conftest import TEST_SESSION

    lead = await _seed_lead(db, "retry@example.com")
    calls = {"n": 0}

    async def flaky_collect(row, *, now=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise AuditTransientError("Places 503")
        return _snapshot()

    async def fake_render_pdf(html, report):
        return FAKE_PDF, "test_pdf"

    monkeypatch.setattr(audit_worker, "collect_audit_data", flaky_collect)
    monkeypatch.setattr(audit_worker, "render_audit_pdf", fake_render_pdf)
    monkeypatch.setattr(audit_worker, "put_doc", lambda bucket, key, data: {"key": key})

    first = await audit_worker.run_audit_sweep(now=NOW, session_factory=TEST_SESSION)
    assert first["failed"] == 1
    await db.refresh(lead)
    assert lead.status == "failed"
    assert lead.attempts == 1
    assert "Places 503" in (lead.last_error or "")
    assert lead.next_attempt_at is not None
    assert (await db.execute(select(func.count(EmailOutbox.id)))).scalar_one() == 0

    # Not due before backoff.
    early = await audit_worker.run_audit_sweep(
        now=NOW + timedelta(seconds=10), session_factory=TEST_SESSION
    )
    assert early["claimed"] == 0

    second = await audit_worker.run_audit_sweep(
        now=NOW + timedelta(hours=2), session_factory=TEST_SESSION
    )
    assert second["emailed"] == 1
    await db.refresh(lead)
    assert lead.status == "emailed"
    assert lead.attempts == 2

    # Configuration errors are terminal: failed immediately, no retry later.
    bad = await _seed_lead(db, "config@example.com")

    async def config_error(row, *, now=None):
        raise AuditConfigurationError("GOOGLE_PLACES_API_KEY is not configured.")

    monkeypatch.setattr(audit_worker, "collect_audit_data", config_error)
    failed = await audit_worker.run_audit_sweep(
        now=NOW + timedelta(hours=3), session_factory=TEST_SESSION
    )
    assert failed["failed"] == 1
    await db.refresh(bad)
    assert bad.status == "failed"
    assert bad.attempts == 1
    assert bad.next_attempt_at is None
    assert "GOOGLE_PLACES_API_KEY" in (bad.last_error or "")
    notes = list((await db.execute(select(AdminNotification))).scalars().all())
    assert any("Audit failed" in n.title for n in notes)

    again = await audit_worker.run_audit_sweep(
        now=NOW + timedelta(days=2), session_factory=TEST_SESSION
    )
    assert again["claimed"] == 0


async def test_audit_worker_reclaims_stale_lease_but_not_fresh_one(db, monkeypatch):
    from conftest import TEST_SESSION

    stale = await _seed_lead(db, "stale@example.com")
    fresh = await _seed_lead(db, "fresh@example.com")
    stale.status = "auditing"
    stale.claimed_at = NOW - timedelta(hours=1)
    stale.claimed_by = "dead-worker"
    stale.attempts = 1
    fresh.status = "auditing"
    fresh.claimed_at = NOW - timedelta(seconds=10)
    fresh.claimed_by = "live-worker"
    fresh.attempts = 1
    await db.commit()
    await _patch_success(monkeypatch)

    result = await audit_worker.run_audit_sweep(now=NOW, session_factory=TEST_SESSION)
    assert result["claimed"] == 1
    assert result["emailed"] == 1
    await db.refresh(stale)
    await db.refresh(fresh)
    assert stale.status == "emailed"
    assert fresh.status == "auditing"


async def test_admin_audit_actions_and_report_download(client, db, monkeypatch):
    from conftest import TEST_SESSION

    lead = await _seed_lead(db, "admin-audit@example.com")
    stored = await _patch_success(monkeypatch)

    def fake_get_doc(bucket, key):
        return stored[f"{bucket}/{key}"]

    monkeypatch.setattr("app.core.storage.get_doc", fake_get_doc)
    monkeypatch.setattr(audit_worker, "get_doc", fake_get_doc)
    assert (await audit_worker.run_audit_sweep(now=NOW, session_factory=TEST_SESSION))["emailed"] == 1
    await db.refresh(lead)

    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)

    async def _allow(*_args, **_kwargs):
        return True

    monkeypatch.setattr("app.modules.auth.rate_limit.rate_limit", _allow)
    login = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers={"host": "localhost"},
    )
    assert login.status_code == 200, login.text
    headers = {"host": "localhost", "X-Requested-With": "XMLHttpRequest"}

    listing = client.get("/api/v1/admin/audit-requests", headers=headers)
    assert listing.status_code == 200
    item = next(i for i in listing.json()["items"] if i["id"] == lead.id)
    assert item["status"] == "emailed"
    assert item["has_report"] is True
    assert item["score"] is not None
    assert item["email_status"] == "queued"

    pdf_res = client.get(
        f"/api/v1/admin/audit-requests/{lead.id}/report", headers=headers
    )
    assert pdf_res.status_code == 200, pdf_res.text
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content == FAKE_PDF

    resend = client.post(
        f"/api/v1/admin/audit-requests/{lead.id}/resend", headers=headers
    )
    assert resend.status_code == 200, resend.text
    assert resend.json()["email_queued"] is True
    assert (
        await db.execute(select(func.count(EmailOutbox.id)))
    ).scalar_one() == 2

    queued = client.post(
        f"/api/v1/admin/audit-requests/{lead.id}/run", headers=headers
    )
    assert queued.status_code == 200, queued.text
    assert queued.json()["status"] == "received"
    assert queued.json()["attempts"] == 0

    # Resend before a report exists is a clear 400.
    fresh = await _seed_lead(db, "no-report@example.com")
    bad = client.post(
        f"/api/v1/admin/audit-requests/{fresh.id}/resend", headers=headers
    )
    assert bad.status_code == 400
    assert "not been generated" in bad.json()["detail"]
