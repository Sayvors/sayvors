"""E2E checks for auth."""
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
    _log,
    _login_web,
    _new_context,
    _prepare_otp,
    _save_failure_screenshot,
    _seed_reset_token,
    _wait_for_react_hydration,
)


def _check_web_auth_flow(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    server_errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    page.on(
        "response",
        lambda r: server_errors.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 500
        else None,
    )
    try:
        # 1) Unauthenticated protected route redirects to /login.
        page.goto(f"{web_url.rstrip('/')}/dashboard", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.wait_for_load_state("networkidle")
        _wait_for_react_hydration(page)
        if page.get_by_role("heading", name="Sign in").count() == 0:
            raise AssertionError("Login heading did not render after protected-route redirect.")
        if page.locator("#email").count() == 0 or page.locator("#password").count() == 0:
            raise AssertionError("Login email/password inputs are missing.")
        _log("unauthenticated /dashboard redirected to /login with form rendered")

        # 2) Invalid credentials show a real inline error, not a silent failure.
        page.locator("#email").fill(fixtures["user_email"])
        page.locator("#password").fill("definitely-wrong-password-1")
        page.get_by_role("button", name="Sign in").click()
        error_locator = page.get_by_text("Invalid email or password", exact=True)
        error_locator.wait_for(state="visible", timeout=20000)
        _log("invalid login showed inline 'Invalid email or password'")

        # 3) Correct credentials log in and land on the dashboard.
        page.locator("#password").fill(fixtures["user_password"])
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(re.compile(r"/dashboard"), timeout=60000)
        page.wait_for_load_state("networkidle")
        sidebar = page.locator("#dashboard-sidebar")
        sidebar.wait_for(state="visible", timeout=30000)
        if "E2E" not in page.locator("body").inner_text():
            raise AssertionError("Seeded user name did not appear on the dashboard.")
        _log("valid login landed on /dashboard with sidebar and user name")

        # First-visit product tour modal: dismiss it so it cannot intercept the
        # account menu on the next interaction.
        skip_tour = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
            "button", name="Skip & exit"
        )
        try:
            skip_tour.wait_for(state="visible", timeout=3000)
            skip_tour.click()
        except Exception:
            pass

        # 4) Session survives a full page reload (cookie/refresh path).
        page.reload(wait_until="networkidle", timeout=60000)
        if "/dashboard" not in page.url:
            raise AssertionError(f"Reload lost session, ended at {page.url}")
        sidebar.wait_for(state="visible", timeout=30000)
        _log("reload kept session on /dashboard")

        # 5) Sign out from the profile menu returns to /login.
        page.get_by_role("button", name="Account menu").click()
        sign_out = page.get_by_role("button", name=re.compile(r"Sign out", re.I))
        sign_out.wait_for(state="visible", timeout=15000)
        sign_out.click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.get_by_role("heading", name="Sign in").wait_for(state="visible", timeout=20000)
        _log("sign out returned to /login")

        # App code should not throw uncaught JS/console errors during the flow.
        if errors:
            raise AssertionError("Browser errors during web auth flow:\n" + "\n".join(errors[:10]))
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-auth-flow")
        raise
    finally:
        _close_context(context)


def _check_web_onboarding_flow(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """A newly verified, not-yet-onboarded user lands in the onboarding flow."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        _log(f"login new user {fixtures['new_user_email']} -> /onboarding")
        _login_web(
            page,
            web_url,
            fixtures["new_user_email"],
            fixtures["new_user_password"],
            r"/onboarding",
        )
        page.get_by_role("heading", name="Welcome to Sayvors").wait_for(
            state="visible", timeout=30000
        )
        if "/onboarding" not in page.url:
            raise AssertionError(f"New user did not stay on onboarding: {page.url}")
        _wait_for_react_hydration(page)

        # Multi-step onboarding: advance past the welcome step, then finish
        # via Skip so the app PATCHes onboarded=true and enters the dashboard.
        page.get_by_role("button", name="Let's go").click()
        page.get_by_role("button", name="Skip for now").wait_for(
            state="visible", timeout=15000
        )
        page.get_by_role("button", name="Skip for now").click()
        page.wait_for_url(re.compile(r"/dashboard"), timeout=30000)
        page.wait_for_load_state("networkidle")
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        me = _browser_fetch(page, "GET", "/api/v1/auth/me")
        if me.get("status") != 200 or not (me.get("data") or {}).get("onboarded"):
            raise AssertionError(f"Onboarding did not persist onboarded=true: {me}")
        _log("onboarding skipped; /auth/me.onboarded=true and dashboard rendered")

        if errors:
            raise AssertionError(
                "Browser errors during onboarding flow:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-onboarding-flow")
        raise
    finally:
        _close_context(context)


def _check_auth_lifecycle(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Signup UI -> OTP verify -> forgot/reset password -> login with new password."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    otp_code = "424242"
    try:
        base = web_url.rstrip("/")
        _prepare_otp(runtime, fixtures["signup_email"], otp_code)
        _log(f"prepared Redis OTP for {fixtures['signup_email']} (email delivery suppressed)")

        page.goto(f"{base}/signup", wait_until="networkidle", timeout=60000)
        _wait_for_react_hydration(page)
        page.locator("#firstName").fill("Signup")
        page.locator("#lastName").fill("E2E")
        page.locator("#email").fill(fixtures["signup_email"])
        page.get_by_role("button", name="Continue", exact=True).click()
        page.locator("#password").wait_for(state="visible", timeout=15000)
        page.locator("#password").fill(fixtures["signup_password"])
        page.locator("#confirm").fill(fixtures["signup_password"])
        page.get_by_role("button", name="Continue", exact=True).click()
        page.get_by_role("button", name="Create account", exact=True).click()
        page.wait_for_url(re.compile(r"/verify-otp"), timeout=60000)
        page.get_by_role("heading", name="Check your email").wait_for(
            state="visible", timeout=20000
        )
        _log("signup submitted; verify-otp page rendered")
        page.locator("#otp-code").fill(otp_code)
        page.get_by_role("button", name="Verify email").click()
        page.wait_for_url(re.compile(r"/onboarding"), timeout=60000)
        page.get_by_role("heading", name="Welcome to Sayvors").wait_for(
            state="visible", timeout=30000
        )
        _log("OTP verified; user landed on /onboarding")

        # Forgot-password endpoint via the real UI, then install a known reset
        # token row and complete the reset UI with a new password.
        page.goto(f"{base}/forgot-password", wait_until="networkidle", timeout=60000)
        _wait_for_react_hydration(page)
        page.locator('input[type="email"]').fill(fixtures["signup_email"])
        with page.expect_response(
            lambda r: "/api/v1/auth/forgot-password" in r.url
        ) as forgot_info:
            page.get_by_role("button", name="Send Reset Link").click()
        if forgot_info.value.status != 200:
            raise AssertionError(
                f"forgot-password returned {forgot_info.value.status}"
            )
        _log(f"forgot-password UI -> HTTP {forgot_info.value.status}")
        raw_reset = _seed_reset_token(runtime, fixtures["signup_email"])
        _log("seeded password-reset token row")
        page.goto(
            f"{base}/reset-password?token={raw_reset}",
            wait_until="networkidle",
            timeout=60000,
        )
        _wait_for_react_hydration(page)
        password_inputs = page.locator('input[type="password"]')
        password_inputs.first.wait_for(state="visible", timeout=15000)
        password_inputs.nth(0).fill(fixtures["signup_new_password"])
        password_inputs.nth(1).fill(fixtures["signup_new_password"])
        page.get_by_role("button", name="Reset Password").click()
        page.get_by_text("Password reset successfully!").wait_for(
            state="visible", timeout=30000
        )
        _log("reset-password UI completed with success message")
        if errors:
            raise AssertionError(
                "Browser errors during signup/OTP/reset flow:\n"
                + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "auth-lifecycle-flow")
        raise
    finally:
        _close_context(context)

    # Fresh context: the reset password is the one that now logs in.
    login_context = _new_context(browser, viewport={"width": 1440, "height": 900})
    login_page = login_context.new_page()
    login_errors: list[str] = []
    _attach_error_collectors(
        login_page, login_errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED
    )
    try:
        _login_web(
            login_page,
            web_url,
            fixtures["signup_email"],
            fixtures["signup_new_password"],
            r"/onboarding",
        )
        login_page.get_by_role("heading", name="Welcome to Sayvors").wait_for(
            state="visible", timeout=30000
        )
        _log("fresh login with reset password succeeded")
        if login_errors:
            raise AssertionError(
                "Browser errors after password reset login:\n"
                + "\n".join(login_errors[:10])
            )
    except Exception:
        _save_failure_screenshot(login_page, artifacts_dir, "auth-reset-login")
        raise
    finally:
        _close_context(login_context)


def _check_oauth_callbacks(browser, api_url: str, artifacts_dir: Path) -> None:
    """Channel OAuth callback endpoints reject bad/foreign state without leaking details."""
    context = _new_context(browser, )
    try:
        base = api_url.rstrip("/")
        cases = [
            ("/api/v1/channels/google/callback", "google_error=missing_code"),
            (
                "/api/v1/channels/google/callback?code=x&state=bad",
                "google_error=invalid_state",
            ),
            ("/api/v1/channels/google/callback?error=access_denied", "google_error=access_denied"),
            ("/api/v1/channels/x/callback", "x_error=missing_code"),
            (
                "/api/v1/channels/x/callback?code=x&state=bad",
                "x_error=invalid_state",
            ),
            (
                "/api/v1/meta/facebook/callback?code=x&state=bad",
                "meta_error=invalid_state",
            ),
            ("/api/v1/meta/bogus/callback", "meta_error=unknown_provider"),
            (
                "/api/v1/meta/facebook/callback?error=access_denied",
                "meta_error=access_denied",
            ),
        ]
        for path, expected_query in cases:
            response = context.request.get(f"{base}{path}", max_redirects=0)
            location = response.headers.get("location", "")
            if response.status not in (302, 303, 307, 308):
                raise AssertionError(
                    f"{path} returned {response.status}, expected redirect"
                )
            if expected_query not in location:
                raise AssertionError(
                    f"{path} redirect {location!r} missing {expected_query!r}"
                )
            if "Traceback" in location or "token_exchange" in location:
                raise AssertionError(f"{path} leaked raw error in redirect: {location}")
            _log(f"OAuth callback {path} -> {response.status} location={location}")
    except Exception:
        raise
    finally:
        _close_context(context)

