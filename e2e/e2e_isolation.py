"""E2E checks for isolation."""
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
    _browser_fetch,
    _close_context,
    _create_foreign_tenant,
    _dismiss_first_visit_tour,
    _log,
    _login_web,
    _new_context,
    _post_exists,
    _save_failure_screenshot,
)


def _check_tenant_isolation(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Tenant A cannot read or mutate tenant B's rows, and nothing leaks."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    foreign_email = f"e2e.foreign+{uuid.uuid4().hex[:10]}@sayvors.com"
    foreign_password = f"E2e!Foreign-{uuid.uuid4().hex[:8]}-1"
    foreign = runtime["run"](
        _create_foreign_tenant(runtime["env"], foreign_email, foreign_password)
    )
    # Global cleanup removes the foreign workspace even if this check dies.
    fixtures.setdefault("emails", []).append(foreign_email)
    fixtures.setdefault("user_ids", []).append(foreign["user_id"])
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        cases = (
            ("GET", f"/api/v1/inbox/threads/{foreign['channel_id']}/966500000999", None),
            (
                "PATCH",
                f"/api/v1/inbox/threads/{foreign['channel_id']}/966500000999/pin",
                {"pinned": True},
            ),
            ("GET", f"/api/v1/posts/{foreign['post_id']}", None),
            ("DELETE", f"/api/v1/posts/{foreign['post_id']}", None),
            ("GET", f"/api/v1/rag/databanks/{foreign['databank_id']}", None),
            ("GET", f"/api/v1/tickets/{foreign['ticket_id']}", None),
            ("GET", f"/api/v1/channels/{foreign['channel_id']}/autoreply", None),
        )
        foreign_ids = (
            foreign["channel_id"],
            foreign["post_id"],
            foreign["databank_id"],
            foreign["ticket_id"],
        )
        for method, path, payload in cases:
            res = _browser_fetch(page, method, path, payload)
            if res["status"] != 404:
                raise AssertionError(
                    f"{method} {path} -> {res['status']}, expected 404: {res}"
                )
            body = json.dumps(res.get("data") or {})
            if "FOREIGN SECRET" in body or any(fid in body for fid in foreign_ids):
                raise AssertionError(
                    f"{method} {path} leaked foreign data: {body[:300]}"
                )
        if not runtime["run"](_post_exists(runtime["env"], foreign["post_id"])):
            raise AssertionError("Foreign post was deleted across tenants")

        listing = _browser_fetch(
            page,
            "GET",
            f"/api/v1/analytics/reviews/insights?channel_id={foreign['channel_id']}&limit=10",
        )
        if listing["status"] != 200 or (
            (listing.get("data") or {}).get("items") or []
        ):
            raise AssertionError(
                f"Cross-tenant review list returned rows: {listing}"
            )
        _log("cross-tenant reads/writes denied with no data leakage")
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "tenant-isolation")
        raise
    finally:
        _close_context(context)

