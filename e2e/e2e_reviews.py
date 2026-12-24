"""E2E checks for reviews."""
from __future__ import annotations
import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _dismiss_first_visit_tour,
    _log,
    _login_web,
    _new_context,
    _review_flags,
    _review_reply_status,
    _save_failure_screenshot,
)


def _check_reviews_management(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Review list/filters, pending replies and the no-fabrication invariant.

    Seeded reviews must come back from the real list/filter endpoints and
    render in the UI. Approving a reply with no Google access must be refused
    (401/503) and leave the row pending - never mark it posted. The autoreply
    settings round-trip and a skip mutation are verified in the database.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    channel_id = fixtures["google_channel_id"]
    env = runtime["env"]
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) The list returns the seeded rows, and filters actually filter.
        listing = _browser_fetch(
            page, "GET", "/api/v1/analytics/reviews/insights?limit=200"
        )
        items = (listing.get("data") or {}).get("items") or []
        names = {item.get("reviewer_name") for item in items}
        if listing["status"] != 200 or not {
            "E2E Reviewer One",
            "E2E Reviewer Two",
        } <= names:
            raise AssertionError(f"Seeded reviews missing from the list: {listing}")
        for label, query, predicate in (
            (
                "rating",
                "&rating=2",
                lambda item: item.get("rating") == 2,
            ),
            (
                "sentiment",
                "&sentiment=negative",
                lambda item: item.get("sentiment") == "negative",
            ),
            (
                "search",
                "&search=E2E%20Reviewer%20Two",
                lambda item: item.get("reviewer_name") == "E2E Reviewer Two",
            ),
        ):
            filtered = _browser_fetch(
                page,
                "GET",
                f"/api/v1/analytics/reviews/insights?limit=200{query}",
            )
            rows = (filtered.get("data") or {}).get("items") or []
            if filtered["status"] != 200 or not rows or not all(
                predicate(row) for row in rows
            ):
                raise AssertionError(f"Review {label} filter is wrong: {filtered}")
        _log("review list + rating/sentiment/search filters verified")

        # 2) Pending-approval replies are listed for the channel.
        pending = _browser_fetch(
            page,
            "GET",
            f"/api/v1/channels/{channel_id}/reviews?status=pending_approval&limit=100",
        )
        replies = (pending.get("data") or {}).get("replies") or []
        if pending["status"] != 200 or not any(
            row.get("id") == fixtures["pending_reply_id"] for row in replies
        ):
            raise AssertionError(f"Pending reply not listed: {pending}")

        # 3) Approving without Google access must refuse and must not
        # fabricate a posted state.
        approve = _browser_fetch(
            page,
            "POST",
            f"/api/v1/channels/{channel_id}/reviews/{fixtures['pending_reply_id']}/approve",
        )
        if approve["status"] not in (401, 503):
            raise AssertionError(
                f"Approve did not refuse without Google access: {approve}"
            )
        status = runtime["run"](_review_reply_status(env, fixtures["pending_reply_id"]))
        if status != "pending_approval":
            raise AssertionError(
                f"Refused approval still changed the reply status to {status!r}"
            )
        _log(
            f"approve refused with {approve['status']} and the reply stayed pending_approval"
        )

        # 4) Autoreply settings round-trip.
        cfg = _browser_fetch(page, "GET", f"/api/v1/channels/{channel_id}/autoreply")
        if cfg["status"] != 200:
            raise AssertionError(f"Autoreply GET failed: {cfg}")
        put = _browser_fetch(
            page,
            "PUT",
            f"/api/v1/channels/{channel_id}/autoreply",
            {"enabled": True, "approval_mode": "approval"},
        )
        if put["status"] != 200 or (put.get("data") or {}).get("approval_mode") != "approval":
            raise AssertionError(f"Autoreply PUT failed: {put}")
        cfg = _browser_fetch(page, "GET", f"/api/v1/channels/{channel_id}/autoreply")
        if (cfg.get("data") or {}).get("approval_mode") != "approval":
            raise AssertionError(f"Autoreply setting did not persist: {cfg}")
        _log("autoreply settings PUT/GET round-trip verified")

        # 5) Skipping a review persists and stays tenant-visible.
        skipped = _browser_fetch(
            page,
            "POST",
            f"/api/v1/analytics/reviews/insights/{fixtures['negative_insight_id']}/skip",
        )
        flags = runtime["run"](_review_flags(env, fixtures["negative_insight_id"]))
        if skipped["status"] != 200 or flags.get("skipped") is not True:
            raise AssertionError(f"Review skip did not persist: {skipped} {flags}")
        _log("review skip persisted in the database")

        # 6) Downstream contracts the page depends on.
        for path in (
            "/api/v1/analytics/review-intelligence",
            "/api/v1/analytics/review-requests",
        ):
            resp = _browser_fetch(page, "GET", path)
            if resp["status"] != 200:
                raise AssertionError(f"{path} failed: {resp}")

        # 7) The UI renders the seeded reviews (real data, not a placeholder).
        page.goto(
            f"{web_url.rstrip('/')}/dashboard/reviews",
            wait_until="networkidle",
            timeout=90000,
        )
        page.get_by_text("E2E slow service", exact=False).first.wait_for(
            state="visible", timeout=30000
        )
        page.get_by_text("E2E Reviewer One", exact=False).first.wait_for(
            state="visible", timeout=30000
        )
        _log("reviews page rendered the seeded review text and reviewer name")

        if errors:
            raise AssertionError(
                "Browser errors during reviews management:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "reviews-management")
        raise
    finally:
        _close_context(context)


def _check_review_requests(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Campaign -> request -> public click -> failed -> retry -> cancel."""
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

        today = datetime.now(timezone.utc).date()
        campaign = _browser_fetch(
            page,
            "POST",
            "/api/v1/analytics/campaigns",
            {
                "name": "E2E Review Campaign",
                "from_date": today.isoformat(),
                # The free-trial plan allows campaigns of up to 7 days.
                "to_date": (today + timedelta(days=3)).isoformat(),
                "channel_id": fixtures["google_channel_id"],
            },
        )
        campaign_id = (campaign.get("data") or {}).get("id") or ""
        if campaign["status"] != 201 or not campaign_id:
            raise AssertionError(f"Campaign creation failed: {campaign}")

        created = _browser_fetch(
            page,
            "POST",
            "/api/v1/analytics/review-requests",
            {
                "channel_id": fixtures["google_channel_id"],
                "contact": "+966500000777",
                "contact_name": "E2E Review Customer",
                "channel": "whatsapp",
                "trigger": "manual",
                "deliver": False,
                "campaign_id": campaign_id,
            },
        )
        row = created.get("data") or {}
        request_id = row.get("id") or ""
        link = row.get("link") or ""
        if created["status"] != 200 or not request_id or "/review/" not in link:
            raise AssertionError(f"Review request creation failed: {created}")
        token = link.rsplit("/review/", 1)[1]

        failed = _browser_fetch(
            page,
            "POST",
            f"/api/v1/analytics/review-requests/{request_id}/failed",
            {"error": "E2E provider refused"},
        )
        if failed["status"] != 200 or (failed.get("data") or {}).get("status") != "failed":
            raise AssertionError(f"Mark-failed failed: {failed}")
        retried = _browser_fetch(
            page, "POST", f"/api/v1/analytics/review-requests/{request_id}/retry"
        )
        if retried["status"] != 200 or (retried.get("data") or {}).get("retried") != 1:
            raise AssertionError(f"Retry failed: {retried}")
        # Cancel races the worker that may pick the retried job up first.
        # Assert the state-machine contract race-safely: a 200 must end in
        # "cancelled"; a 409 is only valid once the row left "queued".
        cancelled = _browser_fetch(
            page, "POST", f"/api/v1/analytics/review-requests/{request_id}/cancel"
        )
        listing = _browser_fetch(
            page, "GET", "/api/v1/analytics/review-requests?limit=50"
        )
        items = (listing.get("data") or {}).get("items") or []
        item = next((i for i in items if i.get("id") == request_id), None)
        if item is None:
            raise AssertionError(f"Request disappeared from the list: {listing}")
        if cancelled["status"] == 200:
            if item.get("status") != "cancelled":
                raise AssertionError(
                    f"Cancel returned 200 but the row is {item.get('status')!r}"
                )
        elif cancelled["status"] == 409:
            if item.get("status") == "queued":
                raise AssertionError(
                    f"Cancel refused while the request is still queued: {cancelled}"
                )
            if "queued" not in json.dumps(cancelled.get("data") or {}).lower():
                raise AssertionError(
                    f"409 without the documented reason: {cancelled}"
                )
            _log(
                "cancel raced the worker (row already "
                f"{item.get('status')}); documented 409 verified"
            )
        else:
            raise AssertionError(f"Cancel returned an unexpected status: {cancelled}")

        # The public (unauthenticated) click endpoint redirects to the hosted
        # page and records the click, even on a terminal row.
        click = context.request.get(
            f"{api}/api/v1/analytics/review-requests/{token}/click",
            max_redirects=0,
        )
        if click.status != 302 or "/review/" not in (click.headers.get("location") or ""):
            raise AssertionError(
                f"Public click did not redirect: {click.status} {dict(click.headers)}"
            )

        listing = _browser_fetch(
            page, "GET", "/api/v1/analytics/review-requests?limit=50"
        )
        items = (listing.get("data") or {}).get("items") or []
        item = next((i for i in items if i.get("id") == request_id), None)
        if listing["status"] != 200 or item is None or not item.get("clicked_at"):
            raise AssertionError(
                f"Request list does not reflect the click: {item or listing}"
            )

        ended = _browser_fetch(
            page, "POST", f"/api/v1/analytics/campaigns/{campaign_id}/cancel"
        )
        if ended["status"] != 200 or (ended.get("data") or {}).get("status") != "cancelled":
            raise AssertionError(f"Campaign cancel failed: {ended}")
        _log(
            "review campaign + request click/failed/retry/cancel verified "
            f"(final request status: {item.get('status')})"
        )

        if errors:
            raise AssertionError(
                "Browser errors during review requests:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "review-requests")
        raise
    finally:
        _close_context(context)

