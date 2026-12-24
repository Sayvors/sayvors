"""E2E checks for surfaces."""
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
    API_CONTRACT_PATHS,
    WEB_LOGIN_CONSOLE_ALLOWED,
    WEB_ROUTES,
    _attach_error_collectors,
    _close_context,
    _dismiss_first_visit_tour,
    _http_get,
    _log,
    _login_web,
    _new_context,
    _save_failure_screenshot,
)


def _check_api_ready(api_url: str) -> None:
    base = api_url.rstrip("/")
    status, body = _http_get(f"{base}/readyz", timeout=10)
    if status != 200:
        raise AssertionError(f"GET /readyz returned {status}: {body[:200]!r}")
    data = json.loads(body)
    if data.get("status") != "ready":
        raise AssertionError(f"/readyz not ready: {data}")
    checks = data.get("checks", {})
    for dep in ("database", "redis"):
        if checks.get(dep) != "ok":
            raise AssertionError(f"/readyz dependency {dep} is {checks.get(dep)!r}")
    _log(f"readyz ok: checks={checks}")

    # Public MCP/OAuth surface: discovery + docs must be available and the
    # protected MCP endpoint must reject unauthenticated requests.
    for path, expected in (
        ("/.well-known/oauth-protected-resource", 200),
        ("/.well-known/oauth-authorization-server", 200),
        ("/api/v1/mcp/docs", 200),
        ("/llms.txt", 200),
        ("/api/v1/mcp", 401),
    ):
        status, body = _http_get(f"{base}{path}", timeout=10)
        if status != expected:
            raise AssertionError(
                f"GET {path} returned {status}, expected {expected}: {body[:200]!r}"
            )
        _log(f"GET {path} -> {status} (expected {expected})")
    discovery_status, discovery_body = _http_get(
        f"{base}/.well-known/oauth-protected-resource", timeout=10
    )
    discovery = json.loads(discovery_body)
    if not discovery.get("resource"):
        raise AssertionError(f"OAuth protected-resource metadata lacks resource: {discovery}")


def _check_web_feature_surfaces(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Logged-in contract + route smoke across the main tenant surfaces."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    server_errors: list[str] = []
    bad_responses: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    page.on(
        "response",
        lambda r: server_errors.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 500
        else None,
    )
    # 401s are the pre-login bootstrap noise; anything else >=400 is a
    # diagnostic for the final failure message.
    page.on(
        "response",
        lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 400 and r.status != 401
        else None,
    )
    try:
        _log(f"login as {fixtures['user_email']} -> /dashboard")
        _login_web(
            page, web_url, fixtures["user_email"], fixtures["user_password"], r"/dashboard"
        )
        _dismiss_first_visit_tour(page)
        base = web_url.rstrip("/")
        _log("session established; checking authenticated API contracts")

        # Authenticated API contract checks through the browser's real cookie jar.
        api_paths = list(API_CONTRACT_PATHS)
        api_results = page.evaluate(
            """async (paths) => {
                const out = {};
                for (const path of paths) {
                    try {
                        const res = await fetch(path, {credentials: "include"});
                        let body = null;
                        try { body = await res.json(); } catch (_) {}
                        out[path] = {status: res.status, body};
                    } catch (err) {
                        out[path] = {status: 0, error: String(err)};
                    }
                }
                return out;
            }""",
            api_paths,
        )
        for path in api_paths:
            result = api_results.get(path) or {}
            if result.get("status") != 200:
                raise AssertionError(
                    f"Authenticated API {path} failed: {result}"
                )
            _log(f"API {path} -> 200")
        me = api_results["/api/v1/auth/me"]["body"] or {}
        if me.get("email") != fixtures["user_email"]:
            raise AssertionError(f"/auth/me returned wrong user: {me}")
        team = api_results["/api/v1/team/context"]["body"] or {}
        if team.get("is_owner") is not True:
            raise AssertionError(f"/team/context did not mark owner: {team}")
        budget = api_results["/api/v1/billing/budget"]["body"] or {}
        if not any(key in budget for key in ("balance_cents", "plan", "plan_slug")):
            raise AssertionError(f"/billing/budget returned unexpected shape: {budget}")

        # Main tenant surfaces: every page renders inside the authenticated
        # shell and performs no 5xx API calls or uncaught JS errors.
        for route in WEB_ROUTES:
            server_errors.clear()
            page.goto(f"{base}{route}", wait_until="networkidle", timeout=90000)
            page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
            if "/login" in page.url or "/onboarding" in page.url:
                raise AssertionError(f"{route} redirected unexpectedly to {page.url}")
            body_text = page.locator("body").inner_text()
            if "Application error" in body_text or "Unhandled Runtime Error" in body_text:
                raise AssertionError(f"{route} rendered a Next.js error boundary")
            if server_errors:
                raise AssertionError(
                    f"{route} triggered server errors: {server_errors[:5]}"
                )
            _log(f"route {route} rendered cleanly")
        if errors:
            raise AssertionError(
                "Browser errors during tenant feature route smoke:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-feature-surfaces")
        raise
    finally:
        _close_context(context)

