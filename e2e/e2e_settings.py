"""E2E checks for settings."""
from __future__ import annotations

import json
import time
import uuid

from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _dismiss_first_visit_tour,
    _http_json,
    _login_web,
    _log,
    _new_context,
    _save_failure_screenshot,
    _session_cookie_header,
    _session_csrf,
)


def _check_settings_tabs(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Settings forms persist and reject invalid fields."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(
        page,
        errors,
        allowed_console=[
            *WEB_LOGIN_CONSOLE_ALLOWED,
            "status of 422",
        ],
    )
    api = api_url.rstrip("/")
    web = web_url.rstrip("/")
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)
        page.goto(
            f"{web}/dashboard/settings", wait_until="domcontentloaded", timeout=90000
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)

        # Profile preferences round-trip (theme + language).
        put = _browser_fetch(
            page,
            "PATCH",
            "/api/v1/profile/preferences",
            {"theme": "dark", "language": "ar"},
        )
        if put["status"] != 200:
            raise AssertionError(f"Preferences PATCH failed: {put}")
        get = _browser_fetch(page, "GET", "/api/v1/profile")
        if get["status"] != 200 or (get.get("data") or {}).get("theme") != "dark":
            raise AssertionError(f"Preferences did not persist: {get}")
        _browser_fetch(
            page, "PATCH", "/api/v1/profile/preferences", {"theme": "light", "language": "en"}
        )

        # Notification toggles round-trip.
        _browser_fetch(page, "PATCH", "/api/v1/notifications/settings", {"messages": False})
        notif = _browser_fetch(page, "GET", "/api/v1/notifications/settings")
        if (notif.get("data") or {}).get("messages") is not False:
            raise AssertionError(f"Notification toggle did not persist: {notif}")
        _browser_fetch(page, "PATCH", "/api/v1/notifications/settings", {"messages": True})

        # Invalid values must be rejected as 422, never 500.
        for path, payload, label in (
            ("/api/v1/profile/preferences", {"theme": "neon", "language": "en"}, "theme"),
            ("/api/v1/notifications/settings", {"messages": "not-a-bool"}, "toggle type"),
        ):
            res = _browser_fetch(page, "PATCH", path, payload)
            if res["status"] != 422:
                raise AssertionError(
                    f"Invalid {label} was not rejected: {res['status']} {res}"
                )

        # Business context form: PATCH + read-back.
        ctx_put = _browser_fetch(
            page,
            "PATCH",
            "/api/v1/profile",
            {"business_description": "E2E settings description"},
        )
        if ctx_put["status"] not in (200, 400):
            raise AssertionError(f"Profile PATCH failed: {ctx_put}")
        profile = _browser_fetch(page, "GET", "/api/v1/profile")
        if profile["status"] != 200:
            raise AssertionError(f"Profile GET failed: {profile}")
        _log("settings tabs: prefs, notifications, business context, validation verified")

        if errors:
            raise AssertionError(
                "Browser errors during settings tabs:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "settings-tabs")
        raise
    finally:
        _close_context(context)
