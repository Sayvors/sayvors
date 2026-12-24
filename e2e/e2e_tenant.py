"""E2E checks for tenant."""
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
    _create_mcp_approval_fixtures,
    _dismiss_first_visit_tour,
    _log,
    _login_web,
    _mcp_job_exists,
    _new_context,
    _save_failure_screenshot,
    _seed_invite_token,
)


def _check_tenant_feature_mutations(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Onboarding/intake saves, billing request, team invite, MCP decisions, inbox send."""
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
        _log(f"login as {fixtures['user_email']} -> /dashboard (feature mutations)")
        _login_web(
            page,
            web_url,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) Onboarding checklist state persists and merges updates.
        r = _browser_fetch(
            page,
            "PUT",
            "/api/v1/onboarding",
            {"dismissed": True, "steps": {"channel": True}},
        )
        if r["status"] != 200 or not (r["data"] or {}).get("dismissed"):
            raise AssertionError(f"onboarding PUT failed: {r}")
        r = _browser_fetch(
            page, "PUT", "/api/v1/onboarding", {"steps": {"databank": True}}
        )
        if r["status"] != 200:
            raise AssertionError(f"onboarding PUT merge failed: {r}")
        state = _browser_fetch(page, "GET", "/api/v1/onboarding")
        steps = (state.get("data") or {}).get("steps") or {}
        if not steps.get("channel") or not steps.get("databank"):
            raise AssertionError(f"onboarding state did not merge: {state}")
        _log("onboarding checklist PUT/GET merge verified")

        # 2) Business intake answers persist outside the facts cache.
        intake_payload = {
            "vertical_key": "restaurant",
            "sub_focus": "dine_in",
            "answers": [
                {"question_key": "dietary", "answer": ["Halal", "Vegan"], "skipped": False},
                {"question_key": "reservations", "answer": ["By phone"], "skipped": False},
                {"question_key": "price_range", "skipped": True},
            ],
        }
        r = _browser_fetch(page, "PUT", "/api/v1/profile/intake", intake_payload)
        if r["status"] != 200:
            raise AssertionError(f"profile intake PUT failed: {r}")
        intake_read = _browser_fetch(page, "GET", "/api/v1/profile/intake")
        if intake_read["status"] != 200:
            raise AssertionError(f"profile intake GET failed: {intake_read}")
        qmap = {
            q.get("key"): q
            for q in (intake_read.get("data") or {}).get("questions", [])
        }
        if (qmap.get("dietary") or {}).get("answer") != ["Halal", "Vegan"]:
            raise AssertionError(f"intake dietary answer did not persist: {qmap.get('dietary')}")
        if (qmap.get("price_range") or {}).get("skipped") is not True:
            raise AssertionError(f"intake skipped answer did not persist: {qmap.get('price_range')}")
        _log("profile intake PUT/GET persistence verified")

        # 3) Billing request create/dedupe/list.
        billing_body = {
            "kind": "messages",
            "amount": 500,
            "note": "E2E local billing request",
        }
        r = _browser_fetch(page, "POST", "/api/v1/billing/requests", billing_body)
        if r["status"] != 200 or not (r["data"] or {}).get("id"):
            raise AssertionError(f"billing request create failed: {r}")
        request_id = r["data"]["id"]
        if r["data"].get("status") != "pending":
            raise AssertionError(f"billing request not pending: {r}")
        dup = _browser_fetch(page, "POST", "/api/v1/billing/requests", billing_body)
        if dup["status"] != 200 or not (dup["data"] or {}).get("duplicate"):
            raise AssertionError(f"billing request dedupe failed: {dup}")
        if dup["data"]["id"] != request_id:
            raise AssertionError(f"billing dedupe returned a different id: {dup}")
        listing = _browser_fetch(page, "GET", "/api/v1/billing/requests")
        ids = [item.get("id") for item in (listing.get("data") or {}).get("items", [])]
        if listing["status"] != 200 or request_id not in ids:
            raise AssertionError(f"billing request not listed: {listing}")
        _log(f"billing request create/dedupe/list verified (id={request_id})")

        # 4) MCP approvals: draft decision + executable approval queues a job.
        draft_id, exec_id = _create_mcp_approval_fixtures(
            runtime, fixtures["user_id"], fixtures["user_id"]
        )
        draft_decision = _browser_fetch(
            page,
            "POST",
            f"/api/v1/mcp/approvals/{draft_id}/decision",
            {"decision": "approve", "note": "E2E approve draft"},
        )
        if (
            draft_decision["status"] != 200
            or (draft_decision.get("data") or {}).get("request", {}).get("status")
            != "approved"
        ):
            raise AssertionError(f"MCP draft approval failed: {draft_decision}")
        exec_decision = _browser_fetch(
            page,
            "POST",
            f"/api/v1/mcp/approvals/{exec_id}/decision",
            {"decision": "approve", "note": "E2E approve executable"},
        )
        if (
            exec_decision["status"] != 200
            or not (exec_decision.get("data") or {}).get("queued")
            or (exec_decision.get("data") or {}).get("request", {}).get("status")
            != "queued"
        ):
            raise AssertionError(f"MCP executable approval failed: {exec_decision}")
        if not _mcp_job_exists(runtime, fixtures["user_id"], exec_id):
            raise AssertionError("MCP executable approval did not create its durable job")
        _log("MCP draft approval + executable approval (queued durable job) verified")

        # 5) Team invite: create via owner API, accept via public UI.
        roles_resp = _browser_fetch(page, "GET", "/api/v1/team/roles")
        roles = (roles_resp.get("data") or {}).get("roles", [])
        if roles_resp["status"] != 200 or not roles:
            raise AssertionError(f"team roles failed: {roles_resp}")
        agent = next((r for r in roles if r.get("name") == "Agent"), roles[0])
        invite = _browser_fetch(
            page,
            "POST",
            "/api/v1/team/invites",
            {"email": fixtures["invite_email"], "role_id": agent["id"]},
        )
        if invite["status"] != 201 or (invite.get("data") or {}).get("status") != "invited":
            raise AssertionError(f"team invite create failed: {invite}")
        raw_invite = f"e2e-invite-{uuid.uuid4().hex[:24]}"
        _seed_invite_token(runtime, fixtures["invite_email"], raw_invite)

        invite_ctx = _new_context(browser, viewport={"width": 1440, "height": 900})
        invite_page = invite_ctx.new_page()
        invite_errors: list[str] = []
        _attach_error_collectors(
            invite_page, invite_errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED
        )
        try:
            invite_page.goto(
                f"{web_url.rstrip('/')}/invite/{raw_invite}",
                wait_until="networkidle",
                timeout=60000,
            )
            invite_page.get_by_role("heading", name="Team invite").wait_for(
                state="visible", timeout=20000
            )
            body_text = invite_page.locator("body").inner_text()
            if fixtures["invite_email"] not in body_text:
                raise AssertionError("Invite preview did not show the invited email")
            if "E2E Smoke Business" not in body_text:
                raise AssertionError("Invite preview did not show the workspace name")
            invite_page.get_by_role("button", name="Accept invite").click()
            invite_page.get_by_role("button", name="Create account & join").wait_for(
                state="visible", timeout=15000
            )
            optional_inputs = invite_page.locator('input[placeholder="Optional"]')
            optional_inputs.nth(0).fill("Invited")
            optional_inputs.nth(1).fill("Member")
            invite_page.locator('input[type="password"]').fill(
                fixtures["invite_password"]
            )
            invite_page.get_by_role("button", name="Create account & join").click()
            invite_page.get_by_text("Welcome to the team!").wait_for(
                state="visible", timeout=30000
            )
            if invite_errors:
                raise AssertionError(
                    "Browser errors during team invite accept:\n"
                    + "\n".join(invite_errors[:10])
                )
        except Exception:
            _save_failure_screenshot(invite_page, artifacts_dir, "team-invite-accept")
            raise
        finally:
            _close_context(invite_ctx)

        members = _browser_fetch(page, "GET", "/api/v1/team/members")
        member_row = next(
            (
                m
                for m in (members.get("data") or {}).get("members", [])
                if (m.get("email") or "").lower() == fixtures["invite_email"].lower()
            ),
            None,
        )
        if members["status"] != 200 or member_row is None or member_row.get("status") != "active":
            raise AssertionError(f"Team invite was not accepted: {members}")
        _log("team invite preview/accept UI -> active member verified")

        # 6) Inbox send: a seeded channel with no provider connection records
        # a truthful failed outbound row (HTTP 200, sent=false) and thread.
        send = _browser_fetch(
            page,
            "POST",
            "/api/v1/inbox/send",
            {
                "channel_id": fixtures["inbox_channel_id"],
                "contact_phone": "966500000001",
                "content": "E2E inbox send",
            },
        )
        send_data = send.get("data") or {}
        if (
            send["status"] != 200
            or send_data.get("sent") is not False
            or "No WhatsApp account is connected" not in (send_data.get("error") or "")
            or (send_data.get("message") or {}).get("status") != "failed"
        ):
            raise AssertionError(f"Inbox send failure path unexpected: {send}")
        thread = _browser_fetch(
            page,
            "GET",
            f"/api/v1/inbox/threads/{fixtures['inbox_channel_id']}/966500000001",
        )
        thread_messages = (thread.get("data") or {}).get("messages", [])
        if (
            thread["status"] != 200
            or not any(m.get("content") == "E2E inbox send" for m in thread_messages)
        ):
            raise AssertionError(f"Inbox thread did not record failed send: {thread}")
        _log("inbox send failure row + thread history verified")

        if server_errors:
            raise AssertionError(
                f"Server errors during feature mutations: {server_errors[:5]}"
            )
        if errors:
            raise AssertionError(
                "Browser errors during feature mutations:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "tenant-feature-mutations")
        raise
    finally:
        _close_context(context)

