"""E2E checks for validation."""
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
)


def _check_validation_contract(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Invalid payloads must be rejected as 422 JSON - never 500 or accepted."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    # Every case below is a deliberately invalid request.
    _attach_error_collectors(
        page,
        errors,
        allowed_console=[
            *WEB_LOGIN_CONSOLE_ALLOWED,
            "status of 422",
            "status of 400",
        ],
    )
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
        cases = (
            (
                "POST",
                "/api/v1/posts/",
                {"listing_id": "", "title": "x"},
                "empty listing_id",
            ),
            (
                "POST",
                "/api/v1/rag/databanks",
                {"name": ""},
                "empty databank name",
            ),
            (
                "POST",
                "/api/v1/team/roles",
                {"name": "E2E Bad Perm", "permissions": ["not.a.real.permission"]},
                "unknown permission",
            ),
            (
                "PATCH",
                "/api/v1/profile/preferences",
                {"theme": "neon", "language": "en"},
                "invalid theme enum",
            ),
            (
                "PATCH",
                "/api/v1/notifications/settings",
                {"messages": "not-a-bool"},
                "wrong field type",
            ),
            (
                "POST",
                "/api/v1/analytics/campaigns",
                {
                    "name": "",
                    "from_date": today.isoformat(),
                    "to_date": (today + timedelta(days=2)).isoformat(),
                },
                "empty campaign name",
            ),
            (
                "GET",
                "/api/v1/analytics/reviews/insights?rating=9",
                None,
                "rating above the 1-5 bound",
            ),
            (
                "GET",
                "/api/v1/inbox/threads?limit=0",
                None,
                "limit below the minimum",
            ),
            (
                "POST",
                "/api/v1/account/deletion",
                {"confirm": "x"},
                "confirmation too short",
            ),
        )
        failures: list[str] = []
        for method, path, payload, label in cases:
            res = _browser_fetch(page, method, path, payload)
            body = json.dumps(res.get("data") or {})
            if res["status"] != 422:
                failures.append(
                    f"{method} {path} ({label}) -> {res['status']}, expected 422: "
                    f"{body[:250]}"
                )
                # A wrongly-accepted write must not linger in the dev DB.
                created = res.get("data") or {}
                if path == "/api/v1/team/roles" and created.get("id"):
                    _browser_fetch(
                        page, "DELETE", f"/api/v1/team/roles/{created['id']}"
                    )
            if "Traceback" in body:
                failures.append(
                    f"{method} {path} ({label}) leaked a traceback: {body[:250]}"
                )
        if failures:
            raise AssertionError(
                "Validation contract failures:\n" + "\n".join(failures)
            )
        _log(f"{len(cases)} invalid payloads rejected with 422 and no side effects")
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "validation-contract")
        raise
    finally:
        _close_context(context)

