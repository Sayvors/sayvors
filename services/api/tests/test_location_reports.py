"""Monthly location reports: snapshot from stored data, render, store, download."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.analytics.models import ChannelDailyMetric, ReviewInsight
from app.modules.channels.models import Channel
from app.modules.reports import builder, service
from app.modules.reports.models import LocationReport
from app.modules.tickets.models import Ticket

pytestmark = pytest.mark.asyncio

MONTH = date(2026, 12, 1)
IN_MONTH = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


async def test_the_report_header_is_the_sayvors_identity(db, user_id):
    """The masthead carries the real logo, the contact and the time."""
    from app.modules.reports.render import render_report

    channel = await _seed(db, user_id)
    html = render_report(await builder.build_snapshot(db, channel, MONTH))

    assert "data:image/png;base64," in html  # the actual logo asset
    assert "it@sayvors.com" in html
    assert "UTC" in html
    # The business block carries Google's identity and the real rating.
    assert "Google Business Profile" in html
    assert "&#9733;" in html


def test_the_portfolio_is_one_document_with_a_cover_and_a_page_per_location():
    from app.modules.reports.render import render_portfolio

    base = {
        "month": "2026-12-01", "language": "en",
        "health": {"score": 70, "grade": "fair", "checks": []},
        "reviews": {
            "count": 3, "avg_rating": 4.2, "replied": 2, "reply_rate_pct": 67,
            "sentiment": {"positive": 2, "neutral": 1, "negative": 0},
        },
        "messaging": {"messages_in": 4, "messages_out": 3, "conversations_in": 2},
        "rank": None, "tickets": {"opened": 1}, "posts": 2, "next_steps": [],
    }

    html = render_portfolio([
        {**base, "branch": {"name": "Jubail"}},
        {**base, "branch": {"name": "Dammam"}},
    ])

    assert "All locations" in html
    assert "Locations in this report" in html
    assert html.count('class="pagebreak"') == 2  # one page per location
    assert "Jubail" in html and "Dammam" in html


async def test_the_portfolio_archives_as_one_versioned_document(
    client, db, user_id, monkeypatch
):
    from app.modules.channels.models import Channel
    from app.modules.reports import service as reports_service
    from app.modules.reports.models import LocationReport

    db.add_all([
        Channel(id="pf-ch-1", user_id=user_id, platform="google_reviews", platform_user_id="a1", listing_key="pf-1", status="active", display_name="B1"),
        Channel(id="pf-ch-2", user_id=user_id, platform="google_reviews", platform_user_id="a2", listing_key="pf-2", status="active", display_name="B2"),
    ])
    await db.commit()

    store: dict = {}
    monkeypatch.setattr(reports_service, "put_doc", lambda b, k, d: store.setdefault((b, k), d))
    monkeypatch.setattr(reports_service, "get_doc", lambda b, k: store[(b, k)])

    async def _no_pdf(html):
        return None

    monkeypatch.setattr(reports_service, "render_pdf", _no_pdf)

    first = client.post("/api/v1/reports/generate-portfolio", json={"month": "2026-12"})
    assert first.status_code == 200, first.text
    assert first.json()["version"] == 1
    second = client.post("/api/v1/reports/generate-portfolio", json={"month": "2026-12"})
    assert second.json()["version"] == 2

    rows = (
        await db.execute(
            select(LocationReport).where(LocationReport.channel_id == "all-locations")
        )
    ).scalars().all()
    assert sorted(r.version for r in rows) == [1, 2]
    html = store[(f"reports-{user_id}", rows[0].html_key)]
    assert b"All locations" in html


async def test_bulk_generation_queues_one_report_per_location(
    client, db, user_id, monkeypatch
):
    """'Generate for all locations' = a bounded background fan-out."""
    from app.modules.channels.models import Channel
    from app.modules.reports import service as reports_service
    from app.modules.reports.models import LocationReport

    db.add_all([
        Channel(
            id="bulk-ch-1", user_id=user_id, platform="google_reviews",
            platform_user_id="acc1", listing_key="bulk-1", status="active",
            display_name="Branch 1", metadata_json='{"location_id": "loc-1"}',
        ),
        Channel(
            id="bulk-ch-2", user_id=user_id, platform="google_reviews",
            platform_user_id="acc2", listing_key="bulk-2", status="active",
            display_name="Branch 2", metadata_json='{"location_id": "loc-2"}',
        ),
    ])
    await db.commit()

    # The background task opens its own session: point it at the test one.
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    monkeypatch.setattr(reports_service, "put_doc", lambda b, k, d: {"key": k})
    monkeypatch.setattr(reports_service, "get_doc", lambda b, k: b"<html/>")

    async def _no_pdf(html):
        return None

    monkeypatch.setattr(reports_service, "render_pdf", _no_pdf)

    res = client.post("/api/v1/reports/generate-all", json={"month": "2026-12"})

    assert res.status_code == 202, res.text
    assert res.json()["queued"] == 2
    rows = (await db.execute(select(LocationReport))).scalars().all()
    assert {r.channel_id for r in rows} == {"bulk-ch-1", "bulk-ch-2"}


async def _seed(db, user_id: str):
    channel = Channel(
        id="rep-ch", user_id=user_id, platform="google_reviews",
        platform_user_id="acc-1", listing_key="loc-1", status="active",
        display_name="Jubail <B>", metadata_json='{"location_id": "loc-1"}',
    )
    db.add(channel)
    db.add_all([
        ReviewInsight(
            id="ri-1", user_id=user_id, channel_id=channel.id, review_id="r1",
            rating=5, sentiment="positive", replied=True, created_at=IN_MONTH,
        ),
        ReviewInsight(
            id="ri-2", user_id=user_id, channel_id=channel.id, review_id="r2",
            rating=2, sentiment="negative", replied=False, created_at=IN_MONTH,
        ),
        ChannelDailyMetric(
            id="cdm-1", user_id=user_id, channel_id=channel.id, date=date(2026, 12, 5),
            messages_in=3, messages_out=2, conversations_in=2,
            conversations_replied=1, median_first_response_seconds=120,
            followers_count=42, comments_in=1, comments_replied=1,
        ),
        Ticket(
            id="tk-1", tenant_id=user_id, channel_id=channel.id,
            source="comment", source_ref="c-1", subject="Where is my order?",
            body="angry", severity="medium", status="open", sla_minutes=1440,
            sla_due_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
            created_at=IN_MONTH,
        ),
    ])
    await db.commit()
    return channel


async def test_the_snapshot_comes_from_stored_sources(db, user_id):
    channel = await _seed(db, user_id)

    snap = await builder.build_snapshot(db, channel, MONTH)

    assert snap["branch"]["name"] == "Jubail <B>"
    assert snap["reviews"]["count"] == 2
    assert snap["reviews"]["avg_rating"] == 3.5
    assert snap["reviews"]["replied"] == 1
    assert snap["reviews"]["reply_rate_pct"] == 50
    assert snap["reviews"]["sentiment"] == {"positive": 1, "negative": 1}
    assert snap["messaging"]["messages_in"] == 3
    assert snap["messaging"]["messages_out"] == 2
    assert snap["messaging"]["median_first_response_seconds"] == 120
    assert snap["messaging"]["followers_end"] == 42
    assert snap["tickets"]["opened"] == 1
    assert snap["health"] is not None
    assert isinstance(snap["health"]["score"], int)


async def test_another_month_is_empty_but_still_renders(db, user_id):
    channel = await _seed(db, user_id)

    snap = await builder.build_snapshot(db, channel, date(2026, 11, 1))

    assert snap["reviews"] == {} or snap["reviews"].get("count") == 0
    html = __import__("app.modules.reports.render", fromlist=["render_report"]).render_report(snap)
    assert "Jubail &lt;B&gt;" in html  # escaped, never raw HTML


def test_a_quiet_month_is_one_honest_page():
    """Empty sections are omitted, not rendered as zeros."""
    from app.modules.reports.render import render_report

    html = render_report({
        "month": "2026-12-01", "language": "en", "branch": {"name": "Quiet Branch"},
        "health": None, "reviews": {}, "messaging": {}, "rank": None,
        "tickets": {}, "posts": 0, "next_steps": [],
    })

    assert "Quiet Branch" in html
    assert "Response health" not in html  # no zero section
    assert 'class="pagebreak"' not in html  # no second page at all


async def test_a_broken_pos_source_never_breaks_the_report(db, user_id, monkeypatch):
    """A failed POS query must not poison the session (Postgres aborts it)."""
    from app.modules.channels.models import Channel
    from app.modules.channels.service import encrypt_token
    from app.modules.integrations.foodics import analytics as pos_analytics
    from app.modules.integrations.foodics.models import PosConnection

    channel = await _seed(db, user_id)
    db.add(PosConnection(
        id="conn-broken", tenant_id=user_id, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    ))
    await db.commit()

    async def _boom(*args, **kwargs):
        raise RuntimeError("operator does not exist: timestamptz >= varchar")

    monkeypatch.setattr(pos_analytics, "analytics", _boom)

    snap = await builder.build_snapshot(db, channel, MONTH)

    assert "pos" not in snap
    # The session survived: the next query still works.
    assert (await db.execute(select(Channel.id))).first() is not None


async def test_the_report_includes_foodics_when_connected(db, user_id):
    """A connected POS adds its month; a disconnected one adds nothing."""
    from app.modules.channels.service import encrypt_token
    from app.modules.integrations.foodics.models import PosConnection, PosOrder
    from app.modules.reports.render import render_report

    channel = await _seed(db, user_id)
    quiet = render_report(await builder.build_snapshot(db, channel, MONTH))
    assert "Best sellers (Foodics)" not in quiet

    db.add(PosConnection(
        id="conn-r", tenant_id=user_id, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    ))
    db.add(PosOrder(
        id="po-r1", connection_id="conn-r", foodics_order_id="o-r1",
        business_date=MONTH.isoformat(), total_price=50.0,
        items=[{"name": "Burger", "quantity": 2, "total_price": 20}],
        opened_at=f"{MONTH.isoformat()} 19:00:00",
    ))
    await db.commit()

    snap = await builder.build_snapshot(db, channel, MONTH)

    assert snap["pos"]["orders"] == 1
    assert snap["pos"]["revenue"] == 50.0
    html = render_report(snap)
    assert "Best sellers (Foodics)" in html
    assert "Burger" in html


async def test_an_arabic_tenant_gets_an_rtl_report(db, user_id):
    """The report speaks the tenant's language - Arabic lays out RTL."""
    from app.modules.reports.render import render_report
    from app.modules.users.models import User

    db.add(User(
        id=user_id, email="ar@sayvors.com", first_name="A", last_name="R",
        password_hash="x", language="ar",
    ))
    channel = await _seed(db, user_id)

    snap = await builder.build_snapshot(db, channel, MONTH)

    assert snap["language"] == "ar"
    html = render_report(snap)
    assert 'dir="rtl"' in html
    assert "صحة الملف" in html  # an Arabic KPI label
    assert "Jubail &lt;B&gt;" in html  # tenant text is still escaped
    # The fix list is Arabic too, not English inside an Arabic document.
    assert any(
        fragment in html for fragment in ("أضف العنوان", "أضف رقم هاتف", "أضف موقعك")
    )
    assert "Add a phone number customers can call." not in html


async def test_competitor_section_from_stored_benchmark_rows(db, user_id):
    """Competitors are the saved bench: snapshot before month end + monthly summary."""
    from app.modules.benchmark.models import (
        BenchmarkPlace,
        BenchmarkPlaceMonthlySummary,
        BenchmarkSnapshot,
    )
    from app.modules.reports.render import render_report

    channel = await _seed(db, user_id)
    db.add_all([
        BenchmarkPlace(
            id="bp-1", tenant_id=user_id, place_id="google-rival-1",
            name="Rival Cafe", in_bench_set=True, in_heatmap=True,
            rating=4.0, review_count=100,
        ),
        BenchmarkPlace(
            id="bp-2", tenant_id=user_id, place_id="google-rival-2",
            name="Rival Two", in_bench_set=False, in_heatmap=True,
            rating=3.8, review_count=12,
        ),
        BenchmarkSnapshot(
            id="bs-1", tenant_id=user_id, place_id="bp-1",
            rating=4.4, review_count=250, fetched_at=IN_MONTH,
        ),
        # After the month ends: must not leak into the month's comparison.
        BenchmarkSnapshot(
            id="bs-2", tenant_id=user_id, place_id="bp-1",
            rating=5.0, review_count=500,
            fetched_at=datetime(2027, 1, 2, tzinfo=timezone.utc),
        ),
        BenchmarkPlaceMonthlySummary(
            id="bms-1", tenant_id=user_id, place_id="bp-1",
            month_start=MONTH, month_end=date(2027, 1, 1),
            review_count=4, avg_rating=4.5, response_rate=0.75,
        ),
        # A review on another branch must not leak into this branch's report.
        Channel(
            id="rep-ch-other", user_id=user_id, platform="google_reviews",
            platform_user_id="acc-1", listing_key="loc-2", status="active",
            display_name="Other Branch",
        ),
    ])
    await db.commit()
    db.add(ReviewInsight(
        id="ri-other", user_id=user_id, channel_id="rep-ch-other",
        review_id="r-other", rating=1, sentiment="negative", replied=False,
        created_at=IN_MONTH,
    ))
    await db.commit()

    snap = await builder.build_snapshot(db, channel, MONTH)

    # The per-location month count ignores the other branch's review.
    assert snap["reviews"]["count"] == 2
    comp = snap["competitors"]
    assert comp["own"]["review_count"] == 2
    assert comp["own"]["rating"] == 3.5
    assert comp["own"]["month_reviews"] == 2
    assert comp["own"]["reply_rate_pct"] == 50
    first = next(p for p in comp["places"] if p["name"] == "Rival Cafe")
    assert first["rating"] == 4.4 and first["review_count"] == 250
    assert first["month_reviews"] == 4
    assert first["month_avg_rating"] == 4.5
    assert first["reply_rate_pct"] == 75
    second = next(p for p in comp["places"] if p["name"] == "Rival Two")
    assert second["rating"] == 3.8 and second["review_count"] == 12
    assert second["month_reviews"] is None and second["reply_rate_pct"] is None

    html = render_report(snap)
    assert "How you compare" in html
    assert "Rival Cafe" in html and "4.4" in html and "75%" in html

    # An Arabic tenant gets the section in Arabic.
    snap["language"] = "ar"
    assert "المقارنة مع المنافسين" in render_report(snap)


async def test_no_saved_competitors_means_no_section(db, user_id):
    from app.modules.reports.render import render_report

    channel = await _seed(db, user_id)
    snap = await builder.build_snapshot(db, channel, MONTH)
    assert snap["competitors"] is None
    assert "How you compare" not in render_report(snap)


async def test_monthly_worker_emails_the_attached_pdf_once(db, user_id, monkeypatch):
    """The calendar-month sweep attaches the stored report PDF to the email."""
    import base64
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.reports import worker
    from app.modules.users.models import User

    db.add(User(
        id=user_id, email="reports-owner@example.com", first_name="R", last_name="O",
        password_hash="x", language="en",
    ))
    db.add(Channel(
        id="rep-w-ch", user_id=user_id, platform="google_reviews",
        platform_user_id="acc-w", listing_key="loc-w", status="active",
        display_name="Jubail",
    ))
    await db.commit()
    db.add(LocationReport(
        id="rep-w-1", tenant_id=user_id, channel_id="rep-w-ch",
        month=date(2026, 11, 1), version=1, status="ready",
        html_key="rep-w-ch/2026-11/report.html",
        pdf_key="rep-w-ch/2026-11/report.pdf",
        metrics={"branch": {"name": "Jubail"}},
    ))
    await db.commit()

    read: list[tuple[str, str]] = []

    def _get_doc(bucket, key):
        read.append((bucket, key))
        return b"%PDF-1.4 monthly-report-bytes"

    monkeypatch.setattr("app.core.storage.get_doc", _get_doc)
    sent: list[dict] = []

    async def _fake_email(email, subject, message, cta_url=None, **kwargs):
        sent.append({
            "email": email, "subject": subject, "message": message,
            "cta_url": cta_url, **kwargs,
        })
        return "outbox-1"

    monkeypatch.setattr(
        "app.modules.email.service.send_notification_email", _fake_email
    )

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    first = await worker.monthly_reports_once(
        factory, now=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    )

    assert first["reused"] == 1 and first["emails"] == 1 and first["attachments"] == 1
    assert read == [(f"reports-{user_id}", "rep-w-ch/2026-11/report.pdf")]
    assert len(sent) == 1
    mail = sent[0]
    assert mail["email"] == "reports-owner@example.com"
    assert "November 2026" in mail["subject"]
    assert "Attached: 1 PDF report(s)." in mail["message"]
    assert mail["cta_url"].endswith("/dashboard/reports")
    assert len(mail["attachments"]) == 1
    attachment = mail["attachments"][0]
    assert attachment["filename"] == "sayvors-report-2026-11-Jubail.pdf"
    assert base64.b64decode(attachment["content"]) == b"%PDF-1.4 monthly-report-bytes"
    assert mail["idempotency_key"].startswith(f"monthly-report:{user_id}:2026-11-01:")

    async with factory() as check:
        row = await check.get(LocationReport, "rep-w-1")
        assert row.sent_at is not None
        assert row.emailed_to == "reports-owner@example.com"

    # A second sweep on the same month emails nobody twice.
    second = await worker.monthly_reports_once(
        factory, now=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    )
    assert second["emails"] == 0 and second["attachments"] == 0
    assert len(sent) == 1


async def test_generate_stores_and_download_is_tenant_scoped(
    client, db, user_id, other_user_id, monkeypatch
):
    channel = await _seed(db, user_id)

    store: dict = {}
    monkeypatch.setattr(service, "put_doc", lambda b, k, d: store.setdefault((b, k), d))
    monkeypatch.setattr(service, "get_doc", lambda b, k: store[(b, k)])

    async def _no_pdf(html):
        return None  # no chromium in this environment

    monkeypatch.setattr(service, "render_pdf", _no_pdf)

    made = client.post(
        "/api/v1/reports/generate",
        json={"channel_id": channel.id, "month": "2026-12"},
    )
    assert made.status_code == 200, made.text
    report_id = made.json()["id"]
    assert made.json()["has_pdf"] is False
    assert made.json()["version"] == 1
    # Regenerating the same month keeps history: a second version, not an edit.
    second = client.post(
        "/api/v1/reports/generate",
        json={"channel_id": channel.id, "month": "2026-12"},
    )
    assert second.json()["version"] == 2
    rows = (await db.execute(select(LocationReport))).scalars().all()
    assert sorted(r.version for r in rows) == [1, 2]

    listed = client.get(f"/api/v1/reports?channel_id={channel.id}")
    assert listed.status_code == 200
    # Newest first.
    assert [r["version"] for r in listed.json()] == [2, 1]
    # The archive carries page-1 headline numbers from the stored snapshot.
    overview = listed.json()[0]["overview"]
    assert overview["health"] is not None
    assert overview["reviews"] == 2

    download = client.get(f"/api/v1/reports/{report_id}/download")
    assert download.status_code == 200, download.text
    assert download.headers["content-type"].startswith("text/html")
    assert "attachment" in download.headers["content-disposition"]
    assert b"Jubail" in download.content

    # The dialog opens it inline instead of downloading.
    inline = client.get(f"/api/v1/reports/{report_id}/download?inline=true")
    assert "inline" in inline.headers["content-disposition"]

    # No PDF in this environment -> no page image, honestly a 404.
    assert client.get(f"/api/v1/reports/{report_id}/preview").status_code == 404

    # Deleting one version removes it (and its files) but keeps the history.
    monkeypatch.setattr("app.core.storage.delete_doc", lambda b, k: {"deleted": True})
    assert client.delete(f"/api/v1/reports/{report_id}").status_code == 204
    assert client.get(f"/api/v1/reports/{report_id}/download").status_code == 404
    assert len((await db.execute(select(LocationReport))).scalars().all()) == 1

    # Another tenant never gets the file, even with the exact id.
    from app.main import app
    from app.core.deps import get_current_user

    async def _other():
        from app.modules.users.models import User

        return User(
            id=other_user_id, email="other@sayvors.com", first_name="O",
            last_name="T", password_hash="x", onboarded=True,
        )

    app.dependency_overrides[get_current_user] = _other
    try:
        assert client.get(f"/api/v1/reports/{report_id}/download").status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)
