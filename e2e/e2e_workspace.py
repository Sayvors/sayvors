"""E2E checks for workspace surfaces: notifications, services, tickets,
memory, billing and profile."""
from __future__ import annotations

import json
import time
import uuid
from io import BytesIO
from pathlib import Path

from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _dismiss_first_visit_tour,
    _http_json,
    _http_multipart,
    _login_web,
    _log,
    _new_context,
    _save_failure_screenshot,
    _session_cookie_header,
    _session_csrf,
)


def _session_headers(context) -> dict:
    return {
        "Cookie": _session_cookie_header(context),
        "X-CSRF-Token": _session_csrf(context),
    }


def _png_bytes(width: int = 128, height: int = 128) -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (width, height), (176, 51, 138)).save(buffer, format="PNG")
    return buffer.getvalue()


async def _open_ticket(
    env: dict, tenant_id: str, channel_id: str, subject: str
) -> str:
    from app.modules.tickets import service as tickets_service

    async with env["async_session"]() as db:
        row = await tickets_service.open_ticket(
            db,
            tenant_id,
            source="manual",
            source_ref=f"e2e-ticket-{uuid.uuid4().hex[:10]}",
            subject=subject,
            body="E2E ticket body",
            severity="high",
            channel_id=channel_id,
        )
        await db.commit()
        return row.id


def _check_notifications(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Seeded notifications: list, counts, categories, mark-read, read-all, UI."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    titles = {
        "E2E notification: new reviews",
        "E2E notification: Guard change",
    }
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        listing = _browser_fetch(page, "GET", "/api/v1/notifications?limit=50")
        data = listing.get("data") or {}
        items = data.get("items") or []
        found = {i.get("title") for i in items}
        if listing["status"] != 200 or not titles <= found:
            raise AssertionError(f"Seeded notifications missing: {listing}")
        unread = int(data.get("unread") or 0)
        if unread < 2:
            raise AssertionError(f"Unread count is too low: {data.get('unread')}")
        count = _browser_fetch(page, "GET", "/api/v1/notifications/unread-count")
        if (count.get("data") or {}).get("unread") != unread:
            raise AssertionError(
                f"unread-count disagrees with the list: {count} vs {unread}"
            )
        categories = _browser_fetch(page, "GET", "/api/v1/notifications/categories")
        cats = (categories.get("data") or {}).get("categories") or {}
        if categories["status"] != 200 or not (
            int((cats.get("reviews") or {}).get("total") or 0) >= 1
            and int((cats.get("guard") or {}).get("total") or 0) >= 1
        ):
            raise AssertionError(f"Category counts are wrong: {categories}")

        target = next(i for i in items if i.get("title") == "E2E notification: new reviews")
        read = _browser_fetch(
            page, "POST", f"/api/v1/notifications/{target['id']}/read"
        )
        if read["status"] != 200 or not (read.get("data") or {}).get("read_at"):
            raise AssertionError(f"Mark-read failed: {read}")
        count = _browser_fetch(page, "GET", "/api/v1/notifications/unread-count")
        if (count.get("data") or {}).get("unread") != unread - 1:
            raise AssertionError(f"Unread count did not drop by one: {count}")

        read_all = _browser_fetch(page, "POST", "/api/v1/notifications/read-all")
        count = _browser_fetch(page, "GET", "/api/v1/notifications/unread-count")
        if read_all["status"] != 200 or (count.get("data") or {}).get("unread") != 0:
            raise AssertionError(
                f"read-all did not clear the unread count: {read_all} {count}"
            )

        page.goto(
            f"{web_url.rstrip('/')}/dashboard/notifications",
            wait_until="domcontentloaded",
            timeout=90000,
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        page.get_by_text("E2E notification: Guard change", exact=False).first.wait_for(
            state="visible", timeout=30000
        )
        _log("notifications: list, counts, categories, read, read-all, UI verified")

        if errors:
            raise AssertionError(
                "Browser errors during notifications:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "notifications")
        raise
    finally:
        _close_context(context)


def _check_services_crud(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Business services CRUD on a Google channel, with an honest push report."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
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

        created = _browser_fetch(
            page,
            "POST",
            f"/api/v1/channels/{channel}/services",
            {
                "name": "E2E Service",
                "category": "Custom",
                "description": "E2E service description",
                "is_offered": True,
                "source": "custom",
                "declared": True,
            },
        )
        svc = created.get("data") or {}
        svc_id = svc.get("id") or ""
        if created["status"] != 201 or not svc_id:
            raise AssertionError(f"Service create failed: {created}")
        if svc.get("google_pushed") is not False or "no Google credentials" not in (
            svc.get("google_error") or ""
        ):
            raise AssertionError(
                f"Service create did not report the skipped Google push honestly: {svc}"
            )

        listing = _browser_fetch(page, "GET", f"/api/v1/channels/{channel}/services")
        rows = (listing.get("data") or {}).get("services") or []
        if listing["status"] != 200 or not any(r.get("id") == svc_id for r in rows):
            raise AssertionError(f"Created service missing from the list: {listing}")

        updated = _browser_fetch(
            page,
            "PUT",
            f"/api/v1/channels/{channel}/services/{svc_id}",
            {"name": "E2E Service v2", "is_offered": False},
        )
        upd = updated.get("data") or {}
        if (
            updated["status"] != 200
            or upd.get("name") != "E2E Service v2"
            or upd.get("is_offered") is not False
        ):
            raise AssertionError(f"Service update failed: {updated}")

        deleted = _browser_fetch(
            page, "DELETE", f"/api/v1/channels/{channel}/services/{svc_id}"
        )
        if deleted["status"] != 204:
            raise AssertionError(f"Service delete failed: {deleted}")
        listing = _browser_fetch(page, "GET", f"/api/v1/channels/{channel}/services")
        if any(
            r.get("id") == svc_id
            for r in ((listing.get("data") or {}).get("services") or [])
        ):
            raise AssertionError("Deleted service is still listed")
        _log("services: create (honest skipped Google push), list, update, delete")

        if errors:
            raise AssertionError(
                "Browser errors during services CRUD:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "services-crud")
        raise
    finally:
        _close_context(context)


def _check_tickets_queue(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Seeded ticket: list/stats/detail/status transitions and the UI queue."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    api = api_url.rstrip("/")
    subject = f"E2E ticket {uuid.uuid4().hex[:8]}"
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        ticket_id = runtime["run"](
            _open_ticket(
                runtime["env"],
                fixtures["user_id"],
                fixtures["google_channel_id"],
                subject,
            )
        )

        listing = _browser_fetch(page, "GET", "/api/v1/tickets?status=open&limit=50")
        items = (listing.get("data") or {}).get("items") or []
        if listing["status"] != 200 or not any(
            i.get("id") == ticket_id for i in items
        ):
            raise AssertionError(f"Seeded ticket missing from the open queue: {listing}")

        stats = _browser_fetch(page, "GET", "/api/v1/tickets/stats")
        stats_data = stats.get("data") or {}
        if stats["status"] != 200 or int(stats_data.get("open") or 0) < 1:
            raise AssertionError(f"Ticket stats did not count the open ticket: {stats}")
        if "high" not in (stats_data.get("by_severity") or {}):
            raise AssertionError(f"Ticket stats lack severity counts: {stats}")

        detail = _browser_fetch(page, "GET", f"/api/v1/tickets/{ticket_id}")
        if detail["status"] != 200 or (detail.get("data") or {}).get("subject") != subject:
            raise AssertionError(f"Ticket detail mismatch: {detail}")

        # The UI queue shows the real subject while the ticket is open.
        page.goto(
            f"{web_url.rstrip('/')}/dashboard/tickets",
            wait_until="domcontentloaded",
            timeout=90000,
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        page.get_by_text(subject, exact=False).first.wait_for(
            state="visible", timeout=30000
        )

        acked = _browser_fetch(
            page,
            "PATCH",
            f"/api/v1/tickets/{ticket_id}",
            {"status": "acknowledged"},
        )
        if acked["status"] != 200 or not (acked.get("data") or {}).get("first_response_at"):
            raise AssertionError(f"Acknowledge did not set first_response_at: {acked}")

        resolved = _browser_fetch(
            page,
            "PATCH",
            f"/api/v1/tickets/{ticket_id}",
            {"status": "resolved", "resolution_note": "E2E resolved"},
        )
        resolved_data = resolved.get("data") or {}
        if (
            resolved["status"] != 200
            or not resolved_data.get("resolved_at")
            or resolved_data.get("resolution_note") != "E2E resolved"
        ):
            raise AssertionError(f"Resolve failed: {resolved}")

        # Direct API for the negative case: a 422 through the browser would
        # be logged as a console error and mask real ones.
        invalid_status, _, invalid_raw = _http_json(
            "PATCH",
            f"{api}/api/v1/tickets/{ticket_id}",
            body={"status": "bogus"},
            extra_headers=_session_headers(context),
        )
        if invalid_status != 422:
            raise AssertionError(
                f"Invalid ticket status was not rejected: {invalid_status} {invalid_raw[:200]}"
            )
        _log(
            f"tickets: seeded {ticket_id} listed, stats, detail, UI, "
            "acknowledged, resolved, invalid 422 verified"
        )

        if errors:
            raise AssertionError(
                "Browser errors during tickets queue:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "tickets-queue")
        raise
    finally:
        _close_context(context)


def _check_memory_queue(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Seeded pending memory: list, approve, settings round-trip, UI."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        listing = _browser_fetch(page, "GET", "/api/v1/memory")
        data = listing.get("data") or {}
        rows = data.get("memories") or []
        row = next(
            (
                m
                for m in rows
                if m.get("summary") == "E2E memory: customer asked about opening hours."
            ),
            None,
        )
        if listing["status"] != 200 or row is None:
            raise AssertionError(f"Seeded memory missing from the queue: {listing}")
        if int(data.get("pending_count") or 0) < 1:
            raise AssertionError(f"pending_count did not include the seeded row: {data}")

        approved = _browser_fetch(
            page,
            "PATCH",
            f"/api/v1/memory/{row['id']}",
            {"status": "approved", "outcome": "E2E approved"},
        )
        approved_data = approved.get("data") or {}
        if (
            approved["status"] != 200
            or approved_data.get("status") != "approved"
            or approved_data.get("outcome") != "E2E approved"
        ):
            raise AssertionError(f"Memory approval failed: {approved}")

        pending = _browser_fetch(page, "GET", "/api/v1/memory?status=pending")
        if any(
            m.get("id") == row["id"]
            for m in ((pending.get("data") or {}).get("memories") or [])
        ):
            raise AssertionError("Approved memory is still in the pending queue")

        settings = _browser_fetch(page, "GET", "/api/v1/memory/settings")
        original = (settings.get("data") or {}).get("enabled")
        if settings["status"] != 200 or original is None:
            raise AssertionError(f"Memory settings read failed: {settings}")
        toggled = _browser_fetch(
            page, "PATCH", "/api/v1/memory/settings", {"enabled": not original}
        )
        if (toggled.get("data") or {}).get("enabled") is not (not original):
            raise AssertionError(f"Memory settings toggle failed: {toggled}")
        _browser_fetch(
            page, "PATCH", "/api/v1/memory/settings", {"enabled": original}
        )

        page.goto(
            f"{web_url.rstrip('/')}/dashboard/memory",
            wait_until="domcontentloaded",
            timeout=90000,
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        _log("memory: seeded row listed, approved, pending queue updated, settings toggled")


        if errors:
            raise AssertionError(
                "Browser errors during memory queue:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "memory-queue")
        raise
    finally:
        _close_context(context)


def _check_billing_profile(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Billing read surfaces + billing-profile save round-trip."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        plans = _browser_fetch(page, "GET", "/api/v1/billing/plans")
        if plans["status"] != 200 or not (plans.get("data") or []):
            raise AssertionError(f"Plans list is empty: {plans}")
        for path in (
            "/api/v1/billing/budget",
            "/api/v1/billing/entitlements",
            "/api/v1/billing/plan",
            "/api/v1/billing/ledger",
            "/api/v1/billing/methods",
            "/api/v1/billing/whatsapp-usage",
            "/api/v1/billing/requests",
        ):
            resp = _browser_fetch(page, "GET", path)
            if resp["status"] != 200:
                raise AssertionError(f"{path} failed: {resp}")

        profile = _browser_fetch(
            page,
            "PUT",
            "/api/v1/billing/profile",
            {
                "full_name": "E2E Billing Name",
                "email": "billing-e2e@sayvors.com",
                "phone": "+966500000001",
                "address_line1": "1 E2E Street",
                "city": "Riyadh",
                "region": "Riyadh",
                "postal_code": "12345",
                "country": "SA",
                "tax_id": "E2E-TAX-1",
            },
        )
        saved = profile.get("data") or {}
        if (
            profile["status"] != 200
            or saved.get("full_name") != "E2E Billing Name"
            or saved.get("tax_id") != "E2E-TAX-1"
        ):
            raise AssertionError(f"Billing profile save failed: {profile}")
        readback = _browser_fetch(page, "GET", "/api/v1/billing/profile")
        if (readback.get("data") or {}).get("tax_id") != "E2E-TAX-1":
            raise AssertionError(f"Billing profile did not persist: {readback}")

        page.goto(
            f"{web_url.rstrip('/')}/dashboard/billing",
            wait_until="domcontentloaded",
            timeout=90000,
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        _log("billing: plans, budget, entitlements, plan, ledger, profile save, UI verified")

        if errors:
            raise AssertionError(
                "Browser errors during billing profile:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "billing-profile")
        raise
    finally:
        _close_context(context)


def _check_profile_settings(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Avatar upload/delete, business card, response style, typing indicator."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    api = api_url.rstrip("/")
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)
        headers = _session_headers(context)

        status, _, raw = _http_multipart(
            f"{api}/api/v1/profile/avatar",
            files={"file": ("e2e-avatar.png", _png_bytes(), "image/png")},
            extra_headers=headers,
        )
        if status != 200:
            raise AssertionError(f"Avatar upload failed: {status} {raw[:300]}")
        profile = json.loads(raw)
        if not profile.get("avatar_url") or profile.get("avatar_source") != "upload":
            raise AssertionError(f"Avatar upload did not persist: {profile}")

        deleted = _browser_fetch(page, "DELETE", "/api/v1/profile/avatar")
        if deleted["status"] != 200 or (deleted.get("data") or {}).get("avatar_source") == "upload":
            raise AssertionError(f"Avatar delete failed: {deleted}")

        business = _browser_fetch(
            page,
            "PUT",
            "/api/v1/profile/business",
            {"summary": "E2E business summary", "domain": "E2E domain"},
        )
        biz = (business.get("data") or {}).get("profile") or {}
        if (
            business["status"] != 200
            or biz.get("summary") != "E2E business summary"
            or biz.get("source") != "edited"
        ):
            raise AssertionError(f"Business profile save failed: {business}")

        style = _browser_fetch(
            page, "PUT", "/api/v1/profile/response-style", {"response_style": "human"}
        )
        if style["status"] != 200 or (style.get("data") or {}).get("response_style") != "human":
            raise AssertionError(f"Response style update failed: {style}")
        _browser_fetch(
            page, "PUT", "/api/v1/profile/response-style", {"response_style": "concise"}
        )

        typing = _browser_fetch(
            page, "PUT", "/api/v1/profile/typing-indicator", {"typing_indicator": False}
        )
        if typing["status"] != 200 or (typing.get("data") or {}).get("typing_indicator") is not False:
            raise AssertionError(f"Typing indicator update failed: {typing}")
        _browser_fetch(
            page, "PUT", "/api/v1/profile/typing-indicator", {"typing_indicator": True}
        )

        usage = _browser_fetch(page, "GET", "/api/v1/profile/usage")
        if usage["status"] != 200 or not isinstance((usage.get("data") or {}).get("items"), list):
            raise AssertionError(f"Profile usage failed: {usage}")
        _log("profile: avatar upload/delete, business card, response style, typing indicator, usage verified")

        if errors:
            raise AssertionError(
                "Browser errors during profile settings:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "profile-settings")
        raise
    finally:
        _close_context(context)
