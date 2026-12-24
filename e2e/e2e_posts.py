"""E2E checks for posts."""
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
    _http_json,
    _log,
    _login_web,
    _new_context,
    _save_failure_screenshot,
    _session_cookie_header,
    _session_csrf,
)


def _check_posts_drafts(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Post draft lifecycle, plus the exact create path the UI uses.

    The browser session authenticates direct API calls too, because the Next
    proxy normalizes a route's trailing slash.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    api = api_url.rstrip("/")
    web = web_url.rstrip("/")
    draft_body = {
        "listing_id": fixtures["google_channel_id"],
        "location_name": "E2E Google Location",
        "business_name": "E2E Smoke Business",
        "title": "E2E draft post",
        "post_type": "update",
        "description": "E2E draft body",
        "action": "draft",
    }
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # Create through the canonical route (POST /api/v1/posts/),
        # authenticated by the browser's own session.
        status, _, raw = _http_json(
            "POST",
            f"{api}/api/v1/posts/",
            body=draft_body,
            extra_headers={
                "Cookie": _session_cookie_header(context),
                "X-CSRF-Token": _session_csrf(context),
            },
        )
        created = json.loads(raw) if raw else {}
        post = (created or {}).get("post") or {}
        post_id = post.get("id") or ""
        if status != 201 or not post_id or post.get("status") != "draft":
            raise AssertionError(f"Post draft creation failed: {status} {raw[:400]}")
        if post.get("google_post_id"):
            raise AssertionError(f"A local draft must not claim a Google post id: {post}")

        listing = _browser_fetch(page, "GET", "/api/v1/posts")
        rows = listing.get("data") or []
        if listing["status"] != 200 or not any(r.get("id") == post_id for r in rows):
            raise AssertionError(f"Draft missing from the posts list: {listing}")

        stats = _browser_fetch(page, "GET", "/api/v1/posts/stats")
        if stats["status"] != 200 or int((stats.get("data") or {}).get("draft") or 0) < 1:
            raise AssertionError(f"Post stats did not count the draft: {stats}")

        one = _browser_fetch(page, "GET", f"/api/v1/posts/{post_id}")
        if one["status"] != 200 or (one.get("data") or {}).get("title") != "E2E draft post":
            raise AssertionError(f"Post detail mismatch: {one}")

        updated = _browser_fetch(
            page,
            "PUT",
            f"/api/v1/posts/{post_id}",
            {"title": "E2E draft post v2", "description": "E2E draft body v2"},
        )
        updated_post = (updated.get("data") or {}).get("post") or {}
        if (
            updated["status"] != 200
            or updated_post.get("title") != "E2E draft post v2"
            or updated_post.get("status") != "draft"
        ):
            raise AssertionError(f"Post update failed: {updated}")

        # The UI must show the real draft, not a placeholder.
        page.goto(
            f"{web}/dashboard/posts",
            wait_until="networkidle",
            timeout=90000,
        )
        # The page defaults to the Published filter; the draft lives in All.
        page.get_by_role("button", name=re.compile(r"All posts")).click()
        page.get_by_text("E2E draft post v2", exact=False).first.wait_for(
            state="visible", timeout=30000
        )

        deleted = _browser_fetch(page, "DELETE", f"/api/v1/posts/{post_id}")
        if deleted["status"] != 204:
            raise AssertionError(f"Post delete failed: {deleted}")
        # Direct API call for the negative case: a 404 through the browser
        # would be logged as a console error and mask real ones.
        gone_status, _, _ = _http_json(
            "GET",
            f"{api}/api/v1/posts/{post_id}",
            extra_headers={"Cookie": _session_cookie_header(context)},
        )
        if gone_status != 404:
            raise AssertionError(f"Deleted post is still readable: {gone_status}")
        _log("post draft create/list/stats/get/update/UI/delete verified")

        # The exact request the posts UI sends (PostsPage.tsx handleCreate)
        # must be served. Today it is not: only POST /api/v1/posts/ exists.
        ui_create = _browser_fetch(page, "POST", "/api/v1/posts", draft_body)
        if ui_create["status"] not in (200, 201):
            raise AssertionError(
                "The posts UI sends POST /api/v1/posts (no trailing slash) but "
                f"the API answered {ui_create['status']}: it only serves "
                "POST /api/v1/posts/. Creating a post from the UI is broken."
            )
        ui_post = (ui_create.get("data") or {}).get("post") or {}
        if ui_post.get("id"):
            _browser_fetch(page, "DELETE", f"/api/v1/posts/{ui_post['id']}")

        if errors:
            raise AssertionError(
                "Browser errors during posts drafts:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "posts-drafts")
        raise
    finally:
        _close_context(context)

