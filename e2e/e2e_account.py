"""E2E checks for account."""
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
    _save_failure_screenshot,
    _user_prefs,
)


def _check_account_export(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """GDPR export returns the tenant's real data and no secret material."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    bad_responses: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    page.on(
        "response",
        lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 400 and r.status != 401
        else None,
    )
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        exported = _browser_fetch(page, "GET", "/api/v1/account/export")
        if exported["status"] != 200:
            raise AssertionError(f"Account export failed: {exported}")
        data = exported.get("data") or {}
        if (data.get("user") or {}).get("email") != fixtures["user_email"]:
            raise AssertionError(
                f"Export does not identify the user: {data.get('user')}"
            )
        channel_ids = {row.get("id") for row in data.get("channels") or []}
        if fixtures["google_channel_id"] not in channel_ids:
            raise AssertionError("Export is missing the seeded Google channel")
        serialized = json.dumps(data)
        for forbidden in (
            "password_hash",
            "access_token",
            "refresh_token",
            "token_hash",
            "CHANNEL_ENCRYPTION_KEY",
        ):
            if forbidden in serialized:
                raise AssertionError(f"Export leaked secret material: {forbidden}")
        _log("GDPR export returned real tenant data with no secret fields")
        if errors:
            raise AssertionError(
                "Browser errors during account export:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "account-export")
        raise
    finally:
        _close_context(context)


def _check_account_settings(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Preferences/sessions/notifications persist; the 30-day deletion flow works."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    # The wrong-confirmation deletion request is an expected 422; every other
    # console error still fails the check.
    _attach_error_collectors(
        page,
        errors,
        allowed_console=[*WEB_LOGIN_CONSOLE_ALLOWED, "status of 422"],
    )
    env = runtime["env"]
    base = web_url.rstrip("/")
    try:
        _login_web(
            page,
            base,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) Notification settings round-trip.
        initial = _browser_fetch(page, "GET", "/api/v1/notifications/settings")
        if initial["status"] != 200:
            raise AssertionError(f"Notification settings GET failed: {initial}")
        toggled = _browser_fetch(
            page, "PATCH", "/api/v1/notifications/settings", {"messages": False}
        )
        if toggled["status"] != 200 or (toggled.get("data") or {}).get(
            "messages"
        ) is not False:
            raise AssertionError(f"Notification settings PATCH failed: {toggled}")
        reread = _browser_fetch(page, "GET", "/api/v1/notifications/settings")
        if (reread.get("data") or {}).get("messages") is not False:
            raise AssertionError(f"Notification toggle did not persist: {reread}")
        _browser_fetch(
            page, "PATCH", "/api/v1/notifications/settings", {"messages": True}
        )

        # 2) Sessions are listed with metadata only - never token values.
        sessions = _browser_fetch(page, "GET", "/api/v1/auth/sessions")
        rows = (sessions.get("data") or {}).get("sessions") or []
        if sessions["status"] != 200 or not rows:
            raise AssertionError(f"Session list is empty or failed: {sessions}")
        for row in rows:
            for key in ("id", "device", "ip", "created_at"):
                if key not in row:
                    raise AssertionError(f"Session row is missing {key}: {row}")
        if "token" in json.dumps(rows).lower():
            raise AssertionError("Session list leaked a token value")

        # 3) Profile preferences persist in the database.
        prefs = _browser_fetch(
            page,
            "PATCH",
            "/api/v1/profile/preferences",
            {"theme": "dark", "language": "ar"},
        )
        stored = runtime["run"](_user_prefs(env, fixtures["user_id"]))
        if (
            prefs["status"] != 200
            or stored.get("theme") != "dark"
            or stored.get("language") != "ar"
        ):
            raise AssertionError(f"Preferences did not persist: {prefs} {stored}")
        _browser_fetch(
            page,
            "PATCH",
            "/api/v1/profile/preferences",
            {"theme": "light", "language": "en"},
        )
        # The raw API patch bypasses the UI locale state: if the page read
        # /auth/me while the language was "ar" it adopted Arabic and saved it
        # in localStorage. Clear it and reload so the English labels are back.
        page.evaluate(
            "() => { try { window.localStorage.removeItem('sayvors.locale'); } catch (e) {} }"
        )
        page.reload(wait_until="domcontentloaded", timeout=60000)
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=60000)
        _log("notification toggle, sessions and preferences verified")

        # 4) Deletion requires the literal confirmation.
        bad = _browser_fetch(
            page, "POST", "/api/v1/account/deletion", {"confirm": "nope"}
        )
        if bad["status"] != 422:
            raise AssertionError(f"Wrong confirmation was accepted: {bad}")

        # 5) A valid request schedules exactly one grace period (~30 days).
        requested = _browser_fetch(
            page, "POST", "/api/v1/account/deletion", {"confirm": "DELETE"}
        )
        state = requested.get("data") or {}
        if requested["status"] != 202 or state.get("status") != "pending":
            raise AssertionError(f"Deletion request failed: {requested}")
        scheduled = datetime.fromisoformat(state["scheduled_for"])
        days = (scheduled - datetime.now(timezone.utc)).total_seconds() / 86400
        if not 29 <= days <= 30.1:
            raise AssertionError(f"scheduled_for is not ~30 days out: {state}")

        # 6) Explicit cancel.
        cancelled = _browser_fetch(page, "DELETE", "/api/v1/account/deletion")
        if (cancelled.get("data") or {}).get("status") != "cancelled":
            raise AssertionError(f"Deletion cancel failed: {cancelled}")

        # 7) Request again: signing in must cancel it automatically.
        again = _browser_fetch(
            page, "POST", "/api/v1/account/deletion", {"confirm": "DELETE"}
        )
        if (again.get("data") or {}).get("status") != "pending":
            raise AssertionError(f"Second deletion request failed: {again}")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name=re.compile(r"Sign out", re.I)).click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        _login_web(
            page,
            base,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        after = _browser_fetch(page, "GET", "/api/v1/account/deletion")
        if (after.get("data") or {}).get("status") != "cancelled":
            raise AssertionError(
                f"Sign-in did not cancel the pending deletion: {after}"
            )
        _log("30-day deletion: confirm gate, schedule, explicit cancel, sign-in auto-cancel")

        if errors:
            raise AssertionError(
                "Browser errors during account settings:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "account-settings")
        raise
    finally:
        _close_context(context)

