"""E2E checks for rag."""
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
    _browser_upload,
    _close_context,
    _dismiss_first_visit_tour,
    _http_json,
    _log,
    _login_web,
    _new_context,
    _save_failure_screenshot,
    _session_cookie_header,
)


def _check_databank_upload(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Databank create -> real file upload -> processing -> search -> delete."""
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
    api = api_url.rstrip("/")
    web = web_url.rstrip("/")
    marker = "zebra unicorn protocol"
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        created = _browser_fetch(
            page,
            "POST",
            "/api/v1/rag/databanks",
            {"name": "E2E Databank", "description": "E2E upload check"},
        )
        bank_id = (created.get("data") or {}).get("id") or ""
        if created["status"] != 201 or not bank_id:
            raise AssertionError(f"Databank creation failed: {created}")

        listing = _browser_fetch(page, "GET", "/api/v1/rag/databanks")
        names = {
            b.get("name")
            for b in ((listing.get("data") or {}).get("databanks") or [])
        }
        if listing["status"] != 200 or "E2E Databank" not in names:
            raise AssertionError(f"Created databank missing from list: {listing}")

        uploaded = _browser_upload(
            page,
            f"/api/v1/rag/databanks/{bank_id}/documents",
            "e2e-databank.txt",
            f"Sayvors E2E databank document. The {marker} is unique to this run.\n",
        )
        doc = uploaded.get("data") or {}
        doc_id = doc.get("id") or ""
        if uploaded["status"] != 201 or not doc_id:
            raise AssertionError(f"Document upload failed: {uploaded}")

        # Processing is auto-triggered on upload; wait (bounded) for chunks.
        deadline = time.time() + 30
        row: dict = {}
        while time.time() < deadline:
            docs = _browser_fetch(
                page, "GET", f"/api/v1/rag/databanks/{bank_id}/documents"
            )
            rows = (docs.get("data") or {}).get("documents") or []
            row = next((d for d in rows if d.get("id") == doc_id), {})
            if row.get("status") in ("completed", "failed") or int(
                row.get("chunk_count") or 0
            ) > 0:
                break
            time.sleep(2)
        if row.get("status") == "failed":
            raise AssertionError(f"Document processing failed: {row}")
        if int(row.get("chunk_count") or 0) < 1:
            raise AssertionError(f"Document produced no chunks: {row}")

        found = _browser_fetch(
            page,
            "POST",
            f"/api/v1/rag/databanks/{bank_id}/search",
            {"query": "zebra unicorn", "top_k": 5},
        )
        chunks = (found.get("data") or {}).get("chunks") or []
        joined = " ".join(c.get("content") or "" for c in chunks)
        if found["status"] != 200 or "unicorn" not in joined.lower():
            raise AssertionError(
                "Search did not find the uploaded content "
                f"(degraded={(found.get('data') or {}).get('degraded')}): {found}"
            )

        page.goto(
            f"{web}/dashboard/databank",
            wait_until="networkidle",
            timeout=90000,
        )
        page.get_by_text("E2E Databank", exact=False).first.wait_for(
            state="visible", timeout=30000
        )

        deleted = _browser_fetch(page, "DELETE", f"/api/v1/rag/databanks/{bank_id}")
        if deleted["status"] != 204:
            raise AssertionError(f"Databank delete failed: {deleted}")
        # Direct API call for the negative case: a 404 through the browser
        # would be logged as a console error and mask real ones.
        gone_status, _, _ = _http_json(
            "GET",
            f"{api}/api/v1/rag/databanks/{bank_id}",
            extra_headers={"Cookie": _session_cookie_header(context)},
        )
        if gone_status != 404:
            raise AssertionError(f"Deleted databank is still readable: {gone_status}")
        _log("databank create/upload/process/search/UI/delete verified")

        if errors:
            raise AssertionError(
                "Browser errors during databank upload:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "databank-upload")
        raise
    finally:
        _close_context(context)

