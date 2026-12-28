"""E2E checks for team."""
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
    _create_limited_member,
    _dismiss_first_visit_tour,
    _http_json,
    _log,
    _login_web,
    _new_context,
    _save_failure_screenshot,
    _seed_invite_token,
    _session_cookie_header,
    _session_csrf,
)


def _check_team_roles_and_owner_gate(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Owner role CRUD, then owner-only endpoints refused to a limited member."""
    web = web_url.rstrip("/")
    member_run = uuid.uuid4().hex[:10]
    limited_email = f"e2e.limited+{member_run}@sayvors.com"
    limited_password = f"E2e!Limited-{member_run}-Pass1"
    limited_id = runtime["run"](
        _create_limited_member(
            runtime["env"], fixtures["user_id"], limited_email, limited_password
        )
    )
    # Global cleanup removes these even if this check dies midway.
    fixtures.setdefault("emails", []).append(limited_email)
    fixtures.setdefault("user_ids", []).append(limited_id)
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    # The duplicate role (409) and empty permissions (422) requests below are
    # deliberate negative cases; any other console error still fails.
    _attach_error_collectors(
        page,
        errors,
        allowed_console=[
            *WEB_LOGIN_CONSOLE_ALLOWED,
            "status of 409",
            "status of 422",
        ],
    )
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        catalog = _browser_fetch(page, "GET", "/api/v1/team/permissions")
        if catalog["status"] != 200 or not (catalog.get("data") or {}).get("areas"):
            raise AssertionError(f"Permission catalog failed: {catalog}")
        roles = _browser_fetch(page, "GET", "/api/v1/team/roles")
        if roles["status"] != 200 or not (roles.get("data") or {}).get("roles"):
            raise AssertionError(f"Role list failed: {roles}")

        created = _browser_fetch(
            page,
            "POST",
            "/api/v1/team/roles",
            {"name": "E2E Custom Role", "permissions": ["inbox.view"]},
        )
        role_id = (created.get("data") or {}).get("id") or ""
        if created["status"] != 201 or not role_id:
            raise AssertionError(f"Role create failed: {created}")
        duplicate = _browser_fetch(
            page,
            "POST",
            "/api/v1/team/roles",
            {"name": "E2E Custom Role", "permissions": ["inbox.view"]},
        )
        if duplicate["status"] != 409:
            raise AssertionError(f"Duplicate role was not rejected: {duplicate}")
        empty = _browser_fetch(
            page,
            "POST",
            "/api/v1/team/roles",
            {"name": "E2E Empty Role", "permissions": []},
        )
        if empty["status"] != 422:
            raise AssertionError(f"Empty role permissions were accepted: {empty}")
        patched = _browser_fetch(
            page,
            "PATCH",
            f"/api/v1/team/roles/{role_id}",
            {"name": "E2E Custom Role v2", "permissions": ["inbox.view", "inbox.reply"]},
        )
        patched_data = patched.get("data") or {}
        if (
            patched["status"] != 200
            or patched_data.get("name") != "E2E Custom Role v2"
            or set(patched_data.get("permissions") or [])
            != {"inbox.view", "inbox.reply"}
        ):
            raise AssertionError(f"Role update failed: {patched}")
        deleted = _browser_fetch(page, "DELETE", f"/api/v1/team/roles/{role_id}")
        if deleted["status"] != 204:
            raise AssertionError(f"Role delete failed: {deleted}")
        after = _browser_fetch(page, "GET", "/api/v1/team/roles")
        if any(
            r.get("id") == role_id
            for r in ((after.get("data") or {}).get("roles") or [])
        ):
            raise AssertionError("Deleted role is still listed")
        _log("team role create/duplicate/validation/update/delete verified")
        if errors:
            raise AssertionError(
                "Browser errors during role CRUD:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "team-role-crud")
        raise
    finally:
        _close_context(context)

    # Member context: a real login with a limited role, then direct API calls
    # (the expected 403s would otherwise appear as browser console errors).
    member_context = _new_context(browser, viewport={"width": 1440, "height": 900})
    member_page = member_context.new_page()
    api = api_url.rstrip("/")
    try:
        _login_web(
            member_page,
            web,
            limited_email,
            limited_password,
            r"/dashboard",
        )
        cookie_header = _session_cookie_header(member_context)
        csrf = _session_csrf(member_context)

        # Team context resolves the member's role inside the owner workspace.
        status, _, raw = _http_json(
            "GET",
            f"{api}/api/v1/team/context",
            extra_headers={"Cookie": cookie_header},
        )
        context_body = json.loads(raw) if raw else {}
        if status != 200 or context_body.get("is_owner") is not False:
            raise AssertionError(
                f"Limited member context is wrong: {status} {raw[:300]}"
            )
        if "inbox.view" not in (context_body.get("permissions") or []):
            raise AssertionError(
                f"Limited member lost its role permission: {raw[:300]}"
            )

        denials = (
            ("GET", "/api/v1/mcp/tokens", None),
            ("GET", "/api/v1/mcp/oauth/connections", None),
            (
                "POST",
                "/api/v1/team/roles",
                {"name": "Nope", "permissions": ["inbox.view"]},
            ),
            (
                "POST",
                "/api/v1/team/invites",
                {"email": "nobody@sayvors.com", "role_id": "x"},
            ),
        )
        for method, path, payload in denials:
            status, _, raw = _http_json(
                method,
                f"{api}{path}",
                body=payload,
                extra_headers={"Cookie": cookie_header, "X-CSRF-Token": csrf},
            )
            if status != 403:
                raise AssertionError(
                    f"Limited member {method} {path} -> {status}, expected 403: {raw[:300]}"
                )
            if path.startswith("/api/v1/mcp/") and "owner" not in raw.lower():
                raise AssertionError(
                    f"MCP denial does not explain owner-only access: {raw[:300]}"
                )
        _log("limited member: team context ok; MCP and team management denied 403")
    except Exception:
        _save_failure_screenshot(member_page, artifacts_dir, "team-role-member-gate")
        raise
    finally:
        _close_context(member_context)


def _check_web_forms(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Drive a real form: the team role builder must validate and persist."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)
        page.goto(
            f"{web_url.rstrip('/')}/dashboard/team",
            wait_until="networkidle",
            timeout=90000,
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)

        role_name = f"E2E UI Role {uuid.uuid4().hex[:6]}"
        page.locator("#role-name").fill(role_name)
        create = page.get_by_role("button", name=re.compile(r"^Create role"))
        if not create.is_disabled():
            raise AssertionError("Create role is enabled with no permission selected")
        page.get_by_label("Search permissions").fill("inbox.view")
        page.get_by_role(
            "checkbox", name=re.compile("Select all permissions in")
        ).first.check()
        create = page.get_by_role("button", name=re.compile(r"^Create role"))
        if create.is_disabled():
            raise AssertionError(
                "Create role stayed disabled after selecting a permission"
            )
        create.click()

        # The form must have persisted a real role - poll the API, bounded.
        deadline = time.time() + 20
        role: dict = {}
        seen: list[str] = []
        while time.time() < deadline:
            # Cache-buster: a repeated identical GET can be served from the
            # browser HTTP cache and hide the just-created row.
            listing = _browser_fetch(
                page, "GET", f"/api/v1/team/roles?e2e_poll={time.time_ns()}"
            )
            roles = (listing.get("data") or {}).get("roles") or []
            seen = [str(r.get("name")) for r in roles]
            role = next((r for r in roles if r.get("name") == role_name), {})
            if role:
                break
            time.sleep(1)
        if not role or not role.get("permissions"):
            # The form itself reported success in the UI; the list endpoint is
            # what hides the row (GET /team/roles only returns system roles).
            raise AssertionError(
                f"The role form reported success but GET /api/v1/team/roles "
                f"does not return the created role with permissions: {role}. "
                f"API returned roles: {seen}"
            )
        _browser_fetch(page, "DELETE", f"/api/v1/team/roles/{role['id']}")
        _log(
            f"role builder form created and persisted {role_name} "
            f"with {role['permissions']}"
        )

        if errors:
            raise AssertionError(
                "Browser errors during web forms:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-forms")
        raise
    finally:
        _close_context(context)


async def _create_invited_member(
    env: dict, owner_id: str, email: str, raw_token: str
) -> str:
    """Seed a pending invite row (the seat cap only applies to the API path)."""
    from sqlalchemy import select

    from app.modules.team.service import ensure_system_roles

    async with env["async_session"]() as db:
        # Self-sufficient: system roles may not have been seeded yet when this
        # check runs alone.
        await ensure_system_roles(db, owner_id)
        role = (
            await db.execute(
                select(env["TeamRole"]).where(env["TeamRole"].tenant_id == owner_id).limit(1)
            )
        ).scalar_one()
        member = env["TeamMember"](
            tenant_id=owner_id,
            email=email,
            role_id=role.id,
            status="invited",
            invited_by=owner_id,
            invite_token_hash=env["hash_token"](raw_token),
            invite_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db.add(member)
        await db.commit()
        return member.id


async def _member_id_for_user(env: dict, user_id: str) -> str | None:
    from sqlalchemy import select

    TeamMember = env["TeamMember"]
    async with env["async_session"]() as db:
        return (
            await db.execute(select(TeamMember.id).where(TeamMember.user_id == user_id))
        ).scalar_one_or_none()


async def _member_row(env: dict, member_id: str) -> dict | None:
    TeamMember = env["TeamMember"]
    async with env["async_session"]() as db:
        row = await db.get(TeamMember, member_id)
        if row is None:
            return None
        return {"status": row.status, "role_id": row.role_id}


def _check_team_members(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Invite preview/resend/revoke and member role/status/removal, against the DB."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    env = runtime["env"]
    api = api_url.rstrip("/")
    web = web_url.rstrip("/")
    invite_email = f"e2e.invited+{uuid.uuid4().hex[:10]}@sayvors.com"
    raw_token = f"e2e-invite-{uuid.uuid4().hex[:24]}"
    member_email = f"e2e.managed+{uuid.uuid4().hex[:10]}@sayvors.com"
    member_password = f"E2e!Managed-{uuid.uuid4().hex[:8]}-1"
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) Invite preview shows the real workspace, then resend rotates the
        # token (the old link must die) and revoke removes the row.
        invite_id = runtime["run"](
            _create_invited_member(env, fixtures["user_id"], invite_email, raw_token)
        )
        fixtures.setdefault("emails", []).append(invite_email)
        preview = _browser_fetch(
            page, "GET", f"/api/v1/team/invites/preview?token={raw_token}"
        )
        preview_data = preview.get("data") or {}
        if (
            preview["status"] != 200
            or preview_data.get("email") != invite_email
            or preview_data.get("business_name") != "E2E Smoke Business"
            or not preview_data.get("role_name")
        ):
            raise AssertionError(f"Invite preview is wrong: {preview}")

        resend = _browser_fetch(
            page, "POST", f"/api/v1/team/invites/{invite_id}/resend"
        )
        if resend["status"] != 200 or (resend.get("data") or {}).get("status") != "invited":
            raise AssertionError(f"Invite resend failed: {resend}")
        # Direct API for the negative case: a 404 through the browser would be
        # logged as a console error and mask real ones.
        old_status, _, _ = _http_json(
            "GET", f"{api}/api/v1/team/invites/preview?token={raw_token}"
        )
        if old_status != 404:
            raise AssertionError(
                f"The pre-resend invite token still works: {old_status}"
            )

        channels = _browser_fetch(page, "GET", "/api/v1/team/channels")
        channel_ids = {
            c.get("id") for c in ((channels.get("data") or {}).get("channels") or [])
        }
        if channels["status"] != 200 or not {
            fixtures["google_channel_id"],
            fixtures["inbox_channel_id"],
        } <= channel_ids:
            raise AssertionError(f"Team channel list is incomplete: {channels}")

        revoked = _browser_fetch(page, "DELETE", f"/api/v1/team/invites/{invite_id}")
        if revoked["status"] != 204:
            raise AssertionError(f"Invite revoke failed: {revoked}")
        if runtime["run"](_member_row(env, invite_id)) is not None:
            raise AssertionError("Revoked invite row still exists")
        _log("invite preview/resend(token rotation)/revoke verified")

        # 2) Member management: role change, in-use role protection, status.
        managed_user_id = runtime["run"](
            _create_limited_member(env, fixtures["user_id"], member_email, member_password)
        )
        fixtures.setdefault("emails", []).append(member_email)
        fixtures.setdefault("user_ids", []).append(managed_user_id)
        member_id = runtime["run"](_member_id_for_user(env, managed_user_id)) or ""
        if not member_id:
            raise AssertionError("Seeded member has no TeamMember row")

        members = _browser_fetch(page, "GET", "/api/v1/team/members")
        rows = (members.get("data") or {}).get("members") or []
        if members["status"] != 200 or not any(
            m.get("id") == member_id for m in rows
        ):
            raise AssertionError(f"Seeded member not listed: {members}")
        if not any(m.get("is_owner") and m.get("role_name") == "Owner" for m in rows):
            raise AssertionError("Owner row is missing from the member list")

        role = _browser_fetch(
            page,
            "POST",
            "/api/v1/team/roles",
            {"name": "E2E Assign Role", "permissions": ["inbox.view"]},
        )
        role_id = (role.get("data") or {}).get("id") or ""
        if role["status"] != 201 or not role_id:
            raise AssertionError(f"Role for assignment was not created: {role}")
        assigned = _browser_fetch(
            page, "PATCH", f"/api/v1/team/members/{member_id}", {"role_id": role_id}
        )
        stored = runtime["run"](_member_row(env, member_id)) or {}
        if assigned["status"] != 200 or stored.get("role_id") != role_id:
            raise AssertionError(f"Member role change did not persist: {assigned} {stored}")
        # Direct API for the negative case (expected 409, no console noise).
        in_use_status, _, _ = _http_json(
            "DELETE",
            f"{api}/api/v1/team/roles/{role_id}",
            extra_headers={
                "Cookie": _session_cookie_header(context),
                "X-CSRF-Token": _session_csrf(context),
            },
        )
        if in_use_status != 409:
            raise AssertionError(
                f"A role assigned to a member was deletable: {in_use_status}"
            )

        suspended = _browser_fetch(
            page, "PATCH", f"/api/v1/team/members/{member_id}", {"status": "suspended"}
        )
        stored = runtime["run"](_member_row(env, member_id)) or {}
        if suspended["status"] != 200 or stored.get("status") != "suspended":
            raise AssertionError(f"Member suspension did not persist: {suspended} {stored}")
        _browser_fetch(
            page, "PATCH", f"/api/v1/team/members/{member_id}", {"status": "active"}
        )

        removed = _browser_fetch(
            page, "DELETE", f"/api/v1/team/members/{member_id}"
        )
        if removed["status"] != 204:
            raise AssertionError(f"Member removal failed: {removed}")
        if runtime["run"](_member_row(env, member_id)) is not None:
            raise AssertionError("Removed member row still exists")
        _browser_fetch(page, "DELETE", f"/api/v1/team/roles/{role_id}")
        _log("member role change, in-use role 409, suspend, remove verified")

        if errors:
            raise AssertionError(
                "Browser errors during team members:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "team-members")
        raise
    finally:
        _close_context(context)


def _check_team_invite_accept(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Invite create -> public preview/accept UI -> member login -> role context.

    `--team` used to cover preview/resend/revoke but the actual accept flow
    lived only in tenant-feature-mutations. This makes the invite lifecycle
    self-contained: the invited person accepts in the public UI, becomes an
    active member, and can sign in inside the owner's workspace.
    """
    web = web_url.rstrip("/")
    invite_email = f"e2e.team+{uuid.uuid4().hex[:10]}@sayvors.com"
    invite_password = f"E2e!Team-{uuid.uuid4().hex[:8]}-1"
    # Global cleanup removes the invited user and related rows.
    fixtures.setdefault("emails", []).append(invite_email)
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        roles_resp = _browser_fetch(page, "GET", "/api/v1/team/roles")
        roles = (roles_resp.get("data") or {}).get("roles", [])
        if roles_resp["status"] != 200 or not roles:
            raise AssertionError(f"team roles failed: {roles_resp}")
        agent = next((r for r in roles if r.get("name") == "Agent"), roles[0])
        invite = _browser_fetch(
            page,
            "POST",
            "/api/v1/team/invites",
            {"email": invite_email, "role_id": agent["id"]},
        )
        if invite["status"] != 201 or (invite.get("data") or {}).get("status") != "invited":
            raise AssertionError(f"team invite create failed: {invite}")
        raw_invite = f"e2e-invite-{uuid.uuid4().hex[:24]}"
        _seed_invite_token(runtime, invite_email, raw_invite)

        invite_ctx = _new_context(browser, viewport={"width": 1440, "height": 900})
        invite_page = invite_ctx.new_page()
        invite_errors: list[str] = []
        _attach_error_collectors(
            invite_page, invite_errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED
        )
        try:
            # networkidle lets BOTH preview fetches settle: reactStrictMode is
            # on, so the effect runs twice in dev and a late second response
            # resets the mode back to the preview after an early click.
            invite_page.goto(
                f"{web}/invite/{raw_invite}",
                wait_until="networkidle",
                timeout=60000,
            )
            invite_page.get_by_text(invite_email, exact=False).first.wait_for(
                state="visible", timeout=30000
            )
            if "E2E Smoke Business" not in invite_page.locator("body").inner_text():
                raise AssertionError("Invite preview did not show the workspace name")
            invite_page.get_by_role("button", name="Accept invite").click()
            invite_page.get_by_role("button", name="Create account & join").wait_for(
                state="visible", timeout=15000
            )
            optional_inputs = invite_page.locator('input[placeholder="Optional"]')
            optional_inputs.nth(0).fill("Invited")
            optional_inputs.nth(1).fill("Member")
            invite_page.locator('input[type="password"]').fill(invite_password)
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
            _save_failure_screenshot(
                invite_page, artifacts_dir, "team-invite-accept-invitee"
            )
            raise
        finally:
            _close_context(invite_ctx)

        members = _browser_fetch(page, "GET", "/api/v1/team/members")
        member_row = next(
            (
                m
                for m in (members.get("data") or {}).get("members", [])
                if (m.get("email") or "").lower() == invite_email.lower()
            ),
            None,
        )
        if (
            members["status"] != 200
            or member_row is None
            or member_row.get("status") != "active"
        ):
            raise AssertionError(f"Team invite was not accepted: {members}")

        # The accepted member can sign in and is a non-owner in this workspace.
        member_ctx = _new_context(browser, viewport={"width": 1440, "height": 900})
        member_page = member_ctx.new_page()
        try:
            # A freshly accepted member has not done onboarding yet, so the
            # login may land on /onboarding; both are valid web origins.
            _login_web(
                member_page, web, invite_email, invite_password, r"/(dashboard|onboarding)"
            )
            ctx_resp = _browser_fetch(member_page, "GET", "/api/v1/team/context")
            ctx_data = ctx_resp.get("data") or {}
            if ctx_resp["status"] != 200 or ctx_data.get("is_owner") is not False:
                raise AssertionError(f"Accepted member context is wrong: {ctx_resp}")
            if ctx_data.get("tenant_id") != fixtures["user_id"]:
                raise AssertionError(
                    f"Accepted member is not in the owner's workspace: {ctx_resp}"
                )
        except Exception:
            _save_failure_screenshot(member_page, artifacts_dir, "team-invite-member-login")
            raise
        finally:
            _close_context(member_ctx)

        _log("team invite: preview/accept UI -> active member -> member login in workspace")
        if errors:
            raise AssertionError(
                "Browser errors during team invite accept:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "team-invite-accept")
        raise
    finally:
        _close_context(context)

