"""E2E checks for inbox."""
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
    _inbox_message_categories,
    _inbox_thread_state,
    _log,
    _login_web,
    _new_context,
    _publish_inbox_event,
    _save_failure_screenshot,
)


def _check_inbox_thread_actions(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Thread state changes persist in the DB, and deleting really deletes.

    A real send attempt seeds the thread and one failed outbound row (no
    provider is connected locally). Every action is then verified against the
    database, not just the HTTP status.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    channel_id = fixtures["inbox_channel_id"]
    phone = "966500000002"
    thread_path = f"/api/v1/inbox/threads/{channel_id}/{phone}"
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

        send = _browser_fetch(
            page,
            "POST",
            "/api/v1/inbox/send",
            {
                "channel_id": channel_id,
                "contact_phone": phone,
                "content": "E2E thread seed",
            },
        )
        if send["status"] != 200 or (send.get("data") or {}).get("sent") is not False:
            raise AssertionError(f"Thread seed send failed: {send}")
        thread = _browser_fetch(page, "GET", thread_path)
        messages = (thread.get("data") or {}).get("messages") or []
        if thread["status"] != 200 or not messages:
            raise AssertionError(f"Seeded thread has no messages: {thread}")

        read = _browser_fetch(page, "POST", f"{thread_path}/read")
        if read["status"] != 200:
            raise AssertionError(f"Mark-read failed: {read}")

        pinned = _browser_fetch(
            page, "PATCH", f"{thread_path}/pin", {"pinned": True}
        )
        state = runtime["run"](_inbox_thread_state(env, channel_id, phone)) or {}
        if pinned["status"] != 200 or state.get("pinned_at") is None:
            raise AssertionError(f"Pin did not persist: {pinned} {state}")
        unpinned = _browser_fetch(
            page, "PATCH", f"{thread_path}/pin", {"pinned": False}
        )
        state = runtime["run"](_inbox_thread_state(env, channel_id, phone)) or {}
        if unpinned["status"] != 200 or state.get("pinned_at") is not None:
            raise AssertionError(f"Unpin did not persist: {unpinned} {state}")

        archived = _browser_fetch(
            page, "PATCH", f"{thread_path}/archive", {"archived": True}
        )
        state = runtime["run"](_inbox_thread_state(env, channel_id, phone)) or {}
        if archived["status"] != 200 or state.get("archived_at") is None:
            raise AssertionError(f"Archive did not persist: {archived} {state}")
        unarchived = _browser_fetch(
            page, "PATCH", f"{thread_path}/archive", {"archived": False}
        )
        state = runtime["run"](_inbox_thread_state(env, channel_id, phone)) or {}
        if unarchived["status"] != 200 or state.get("archived_at") is not None:
            raise AssertionError(f"Unarchive did not persist: {unarchived} {state}")

        categorized = _browser_fetch(
            page,
            "PATCH",
            f"{thread_path}/category",
            {"category": "e2e-cat", "priority": "high"},
        )
        categories = runtime["run"](_inbox_message_categories(env, channel_id, phone))
        if (
            categorized["status"] != 200
            or not categories
            or any(c != "e2e-cat" for c in categories)
        ):
            raise AssertionError(
                f"Category did not persist on every message: {categorized} {categories}"
            )

        deleted = _browser_fetch(page, "DELETE", thread_path)
        state = runtime["run"](_inbox_thread_state(env, channel_id, phone))
        remaining = runtime["run"](_inbox_message_categories(env, channel_id, phone))
        if deleted["status"] != 204 or state is not None or remaining:
            raise AssertionError(
                f"Thread delete left rows behind: {deleted} {state} {remaining}"
            )
        after = _browser_fetch(page, "GET", thread_path)
        if after["status"] != 200 or ((after.get("data") or {}).get("messages") or []):
            raise AssertionError(f"Deleted thread still returns messages: {after}")
        _log("inbox thread read/pin/archive/category persisted; delete removed every row")

        if errors:
            raise AssertionError(
                "Browser errors during inbox thread actions:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "inbox-thread-actions")
        raise
    finally:
        _close_context(context)


def _check_inbox_ws_realtime(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """The inbox WebSocket delivers a published event; its ticket is one-time.

    The socket is opened from the API origin (its /readyz page), not from
    ``about:blank``: Chromium refuses WebSockets from the opaque origin, and a
    ``ws://`` URL from the HTTPS dashboard would be mixed content. The ticket
    (not a cookie) is the credential, so the page origin does not matter.
    """
    api = api_url.rstrip("/")
    parsed = urlsplit(api)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    ws_url = f"{ws_scheme}://{parsed.netloc}/api/v1/inbox/ws"
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        ticket_resp = _browser_fetch(page, "POST", "/api/v1/inbox/ws-ticket")
        ticket = (ticket_resp.get("data") or {}).get("ticket") or ""
        if ticket_resp["status"] != 200 or not ticket:
            raise AssertionError(f"WS ticket issuance failed: {ticket_resp}")

        page.goto(f"{api}/readyz", wait_until="domcontentloaded", timeout=30000)
        page.evaluate(
            """(url) => {
                window.__e2eWs = {open: false, messages: [], closes: []};
                const ws = new WebSocket(url);
                window.__e2eSocket = ws;
                ws.onopen = () => { window.__e2eWs.open = true; };
                ws.onmessage = (ev) => { window.__e2eWs.messages.push(String(ev.data)); };
                ws.onclose = (ev) => { window.__e2eWs.closes.push(ev.code); };
            }""",
            f"{ws_url}?ticket={ticket}",
        )
        try:
            page.wait_for_function(
                "() => window.__e2eWs && window.__e2eWs.open", timeout=15000
            )
        except Exception:
            state = page.evaluate("() => window.__e2eWs")
            raise AssertionError(f"WebSocket did not open: {state}") from None

        # The ticket was consumed on connect: replaying it must be refused.
        replay = page.evaluate(
            """(url) => new Promise((resolve) => {
                const ws = new WebSocket(url);
                const timer = setTimeout(
                    () => resolve({opened: false, timeout: true, code: null}), 8000
                );
                ws.onopen = () => { clearTimeout(timer); ws.close(); resolve({opened: true, code: null}); };
                ws.onclose = (ev) => { clearTimeout(timer); resolve({opened: false, code: ev.code}); };
            })""",
            f"{ws_url}?ticket={ticket}",
        )
        # A rejected ticket is refused before the handshake completes, so the
        # browser reports 1006 rather than a 4401 close frame. The invariant
        # is that the replay can never open (and is not left hanging).
        if replay.get("opened") or replay.get("timeout"):
            raise AssertionError(f"One-time WS ticket was reusable: {replay}")

        # Publish through the app's fan-out and assert the browser receives it.
        marker = f"e2e-ws-{uuid.uuid4().hex[:10]}"
        runtime["run"](
            _publish_inbox_event(
                runtime["env"],
                fixtures["user_id"],
                {"type": "e2e_ping", "marker": marker},
            )
        )
        try:
            page.wait_for_function(
                "(marker) => (window.__e2eWs?.messages || []).some((m) => m.includes(marker))",
                arg=marker,
                timeout=15000,
            )
        except Exception:
            state = page.evaluate("() => window.__e2eWs")
            raise AssertionError(
                f"Published event did not reach the browser: {state}"
            ) from None
        _log("inbox WebSocket delivered the published event; ticket is single-use")
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "inbox-ws-realtime")
        raise
    finally:
        _close_context(context)

