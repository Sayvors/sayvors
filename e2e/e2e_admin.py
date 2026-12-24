"""E2E checks for admin."""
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
    ADMIN_API_URL,
    ADMIN_ROUTES,
    _attach_error_collectors,
    _close_context,
    _log,
    _new_context,
    _parse_iso,
    _save_failure_screenshot,
)


def _check_admin_login_flow(
    browser,
    admin_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    server_errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=[])
    page.on(
        "response",
        lambda r: server_errors.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 500
        else None,
    )
    try:
        page.goto(f"{admin_url.rstrip('/')}/login", wait_until="networkidle", timeout=120000)
        page.get_by_role("heading", name="Sayvors Admin").wait_for(state="visible", timeout=30000)
        # The admin login labels are not wired with htmlFor, so target the
        # autocomplete attributes rather than get_by_label().
        page.locator('input[autocomplete="username"]').fill(fixtures["admin_username"])
        page.locator('input[autocomplete="current-password"]').fill(fixtures["admin_password"])
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(re.compile(r"/overview"), timeout=60000)
        page.wait_for_load_state("networkidle")
        _log(f"admin {fixtures['admin_username']} logged in -> /overview")
        sign_out = page.get_by_role("button", name="Sign out")
        sign_out.wait_for(state="visible", timeout=30000)
        # Wait for the initial overview fetch skeleton to detach, then verify
        # the page isn't showing its error state.
        skeleton = page.locator('[aria-label="Loading overview"]')
        if skeleton.count() > 0:
            skeleton.first.wait_for(state="detached", timeout=30000)
        bad = page.get_by_text("Couldn't load overview.")
        if bad.count() > 0:
            raise AssertionError("Admin overview loaded its error state.")

        for route in ADMIN_ROUTES:
            server_errors.clear()
            page.goto(
                f"{admin_url.rstrip('/')}{route}",
                wait_until="networkidle",
                timeout=120000,
            )
            if "/login" in page.url:
                raise AssertionError(f"Admin {route} redirected to login")
            page.get_by_role("button", name="Sign out").wait_for(
                state="visible", timeout=30000
            )
            if "Couldn't load" in page.locator("body").inner_text():
                raise AssertionError(f"Admin {route} rendered an error state")
            if route == "/tenants":
                tenants_text = page.locator("body").inner_text()
                if fixtures["user_email"] not in tenants_text:
                    raise AssertionError(
                        "Seeded tenant email was not visible on the admin Tenants page"
                    )
            if server_errors:
                raise AssertionError(
                    f"Admin {route} triggered server errors: {server_errors[:5]}"
                )
            _log(f"admin route {route} rendered cleanly")

        # Operator CRUD through the admin API, then the audit trail it must
        # leave. context.request shares the admin session's cookies.
        api = ADMIN_API_URL.rstrip("/")
        headers = {"X-Requested-With": "XMLHttpRequest"}
        op_username = f"e2e_op_{uuid.uuid4().hex[:8]}"
        op_password = f"E2e!Op-{uuid.uuid4().hex[:8]}-1"
        created = context.request.post(
            f"{api}/api/v1/admin/operators",
            data={"username": op_username, "password": op_password, "role": "operator"},
            headers=headers,
        )
        if created.status != 201:
            raise AssertionError(
                f"Admin operator create failed: {created.status} {created.text()[:300]}"
            )
        op = created.json()
        fixtures.setdefault("operator_ids", []).append(op["id"])
        duplicate = context.request.post(
            f"{api}/api/v1/admin/operators",
            data={"username": op_username, "password": op_password, "role": "operator"},
            headers=headers,
        )
        if duplicate.status != 409:
            raise AssertionError(
                f"Duplicate operator was not rejected: {duplicate.status}"
            )
        updated = context.request.patch(
            f"{api}/api/v1/admin/operators/{op['id']}",
            data={"is_active": False},
            headers=headers,
        )
        if updated.status != 200 or updated.json().get("is_active") is not False:
            raise AssertionError(
                f"Operator update failed: {updated.status} {updated.text()[:300]}"
            )
        operators = context.request.get(
            f"{api}/api/v1/admin/operators", headers=headers
        )
        if not any(r.get("username") == op_username for r in operators.json()):
            raise AssertionError("Created operator is missing from the list")
        # The audit API exposes action/path/operator, not the free-text detail,
        # so tie the rows to this run by timestamp instead of by the new
        # operator's name.
        since = datetime.now(timezone.utc) - timedelta(seconds=10)
        audit = context.request.get(
            f"{api}/api/v1/admin/audit-log?q=operator.&limit=100", headers=headers
        )
        actions = {
            row.get("action")
            for row in audit.json()
            if row.get("action") in ("operator.create", "operator.update")
            and _parse_iso(row.get("created_at") or "") >= since
        }
        if not {"operator.create", "operator.update"} <= actions:
            raise AssertionError(f"Audit log is missing operator actions: {actions}")
        _log(f"admin operator CRUD + audit log verified ({op_username})")

        # The UI must show the same state as the API.
        page.goto(f"{admin_url.rstrip('/')}/operators", wait_until="networkidle", timeout=120000)
        page.get_by_role("button", name="Sign out").wait_for(state="visible", timeout=30000)
        if op_username not in page.locator("body").inner_text():
            raise AssertionError("Operators page does not show the created operator")
        page.goto(f"{admin_url.rstrip('/')}/audit-log", wait_until="networkidle", timeout=120000)
        page.get_by_role("button", name="Sign out").wait_for(state="visible", timeout=30000)
        if "operator.create" not in page.locator("body").inner_text():
            raise AssertionError("Audit-log page does not show operator.create")

        sign_out = page.get_by_role("button", name="Sign out")
        sign_out.wait_for(state="visible", timeout=10000)
        sign_out.click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.get_by_role("heading", name="Sayvors Admin").wait_for(state="visible", timeout=20000)
        _log("admin sign out returned to /login")
        if errors:
            raise AssertionError("Browser errors during admin flow:\n" + "\n".join(errors[:10]))
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "admin-login-flow")
        raise
    finally:
        _close_context(context)

