"""E2E checks for mcp."""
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
    MCP_E2E_CLIENT_NAME,
    MCP_E2E_REDIRECT,
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _count_tickets,
    _create_limited_member,
    _dismiss_first_visit_tour,
    _http_json,
    _log,
    _login_web,
    _mcp_rpc,
    _new_context,
    _pkce_pair,
    _save_failure_screenshot,
    _tool_text,
)


def _check_mcp_oauth_flow(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Full MCP OAuth 2.1 flow through the real consent UI and MCP endpoint.

    This asserts behaviour, not just status codes: the consent page shows the
    registered client and the seeded location, a wrong PKCE verifier must not
    consume the code, read tools return real seeded rows, a read-scoped token
    cannot run a write tool (and leaves no side effect), refresh tokens
    rotate, and revoking the connection kills access immediately.
    """
    base = api_url.rstrip("/")
    web = web_url.rstrip("/")
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        # 1) Dynamic client registration: public client, PKCE only.
        status, _, raw = _http_json(
            "POST",
            f"{base}/api/v1/mcp/oauth/register",
            body={
                "client_name": MCP_E2E_CLIENT_NAME,
                "redirect_uris": [MCP_E2E_REDIRECT],
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        if status != 201:
            raise AssertionError(f"DCR failed: {status} {raw[:300]}")
        client = json.loads(raw)
        client_id = client.get("client_id") or ""
        if not client_id.startswith("sv_mcp_") or "client_secret" in client:
            raise AssertionError(f"DCR returned an unexpected public client: {client}")
        fixtures.setdefault("oauth_client_ids", []).append(client_id)
        _log(f"DCR registered public client {client_id}")

        # An unregistered redirect URI must be rejected, never redirected to.
        status, _, raw = _http_json(
            "POST",
            f"{base}/api/v1/mcp/oauth/register",
            body={"client_name": "Bad", "redirect_uris": ["http://evil.example/cb"]},
        )
        if status != 400 or json.loads(raw).get("error") != "invalid_redirect_uri":
            raise AssertionError(
                f"Unsafe redirect URI was not rejected: {status} {raw[:300]}"
            )

        verifier, challenge = _pkce_pair()
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": MCP_E2E_REDIRECT,
            "state": f"e2e-{uuid.uuid4().hex[:8]}",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "sayvors:read",
            # The resource indicator must match the server's public MCP URL
            # (PUBLIC_API_URL), not the local address we happen to call.
            "resource": (
                f"{runtime['env']['settings'].PUBLIC_API_URL.rstrip('/')}/api/v1/mcp"
            ),
        }

        # 2) The owner sees the real consent screen and approves it in the UI.
        _login_web(
            page, web, fixtures["user_email"], fixtures["user_password"], r"/dashboard"
        )
        _dismiss_first_visit_tour(page)
        page.route(
            "http://localhost:9999/**",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body="<!doctype html><title>e2e callback</title><p>captured</p>",
            ),
        )
        page.goto(
            f"{base}/api/v1/mcp/oauth/authorize?{urlencode(params)}",
            wait_until="networkidle",
            timeout=60000,
        )
        page.get_by_text(MCP_E2E_CLIENT_NAME, exact=False).first.wait_for(
            state="visible", timeout=30000
        )
        page.get_by_text("E2E Google Location", exact=False).first.wait_for(
            state="visible", timeout=15000
        )
        _log("consent page rendered the registered client and the seeded location")
        page.get_by_role("button", name=re.compile(r"^Allow")).click()
        page.wait_for_url(re.compile(re.escape(MCP_E2E_REDIRECT)), timeout=30000)
        callback_qs = parse_qs(urlsplit(page.url).query)
        code = (callback_qs.get("code") or [""])[0]
        if not code.startswith("svo_ac_"):
            raise AssertionError(f"Consent did not return an authorization code: {page.url}")
        if callback_qs.get("state") != [params["state"]]:
            raise AssertionError(f"State was not echoed back: {page.url}")
        if not callback_qs.get("iss"):
            raise AssertionError(f"Missing iss parameter on the callback: {page.url}")
        _log("consent Allow redirected to the registered callback with code/state/iss")

        # 3) Token exchange: a wrong verifier fails WITHOUT consuming the code.
        token_form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": MCP_E2E_REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
        }
        status, _, raw = _http_json(
            "POST",
            f"{base}/api/v1/mcp/oauth/token",
            form={**token_form, "code_verifier": "w" * 64},
        )
        if status != 400 or json.loads(raw).get("error") != "invalid_grant":
            raise AssertionError(
                f"A wrong PKCE verifier was not rejected: {status} {raw[:300]}"
            )
        _log("wrong PKCE verifier rejected without consuming the code")

        status, headers, raw = _http_json(
            "POST", f"{base}/api/v1/mcp/oauth/token", form=token_form
        )
        if status != 200:
            raise AssertionError(f"Token exchange failed: {status} {raw[:300]}")
        tokens = json.loads(raw)
        access = tokens.get("access_token") or ""
        refresh = tokens.get("refresh_token") or ""
        if not access.startswith("svo_at_") or not refresh.startswith("svo_rt_"):
            raise AssertionError(f"Token response has the wrong shape: {tokens}")
        if tokens.get("expires_in") != 3600 or tokens.get("scope") != "sayvors:read":
            raise AssertionError(f"Token response has wrong expiry/scope: {tokens}")
        if (headers.get("cache-control") or "").lower() != "no-store":
            raise AssertionError("Token response is missing Cache-Control: no-store")

        # The authorization code is single-use.
        status, _, raw = _http_json(
            "POST", f"{base}/api/v1/mcp/oauth/token", form=token_form
        )
        if status != 400 or json.loads(raw).get("error") != "invalid_grant":
            raise AssertionError(f"Authorization code was reusable: {status} {raw[:300]}")

        # 4) The token really drives MCP, and read tools return the seeded rows.
        status, _, rpc, raw = _mcp_rpc(base, access, "initialize")
        if status != 200 or not (rpc or {}).get("result", {}).get("serverInfo"):
            raise AssertionError(f"MCP initialize failed: {status} {raw[:300]}")
        status, _, rpc, raw = _mcp_rpc(base, access, "tools/list")
        tool_names = {
            t.get("name") for t in (rpc or {}).get("result", {}).get("tools", [])
        }
        for required in ("sayvors_list_locations", "sayvors_open_ticket"):
            if required not in tool_names:
                raise AssertionError(f"tools/list is missing {required}")
        if any(
            name.startswith("sayvors_publish_") or name.startswith("sayvors_send_")
            for name in tool_names
        ):
            raise AssertionError("A direct publish/send tool leaked into the catalog")

        status, _, rpc, raw = _mcp_rpc(
            base,
            access,
            "tools/call",
            {"name": "sayvors_list_locations", "arguments": {}},
        )
        locations_text = _tool_text(rpc)
        if (
            fixtures["google_channel_id"] not in locations_text
            or "E2E Google Location" not in locations_text
        ):
            raise AssertionError(
                "list_locations did not return the seeded location: "
                f"{locations_text[:500]}"
            )
        status, _, rpc, raw = _mcp_rpc(
            base,
            access,
            "tools/call",
            {"name": "sayvors_business_overview", "arguments": {}},
        )
        overview_text = _tool_text(rpc)
        if "- Locations: 1" not in overview_text:
            raise AssertionError(
                "business_overview did not count the seeded location: "
                f"{overview_text[:500]}"
            )
        _log("MCP read tools returned the seeded location (real data, not placeholder)")

        # 5) A read-scoped token must be denied a write tool, with no side effect.
        before = runtime["run"](_count_tickets(runtime["env"], fixtures["user_id"]))
        status, _, rpc, raw = _mcp_rpc(
            base,
            access,
            "tools/call",
            {
                "name": "sayvors_open_ticket",
                "arguments": {
                    "source": "manual",
                    "source_ref": f"e2e-scope-{uuid.uuid4().hex[:10]}",
                    "subject": "E2E must not exist",
                    "body": "denied by read scope",
                    "severity": "low",
                },
            },
        )
        result = (rpc or {}).get("result") or {}
        if not result.get("isError"):
            raise AssertionError(f"read scope ran a write tool: {raw[:400]}")
        after = runtime["run"](_count_tickets(runtime["env"], fixtures["user_id"]))
        if after != before:
            raise AssertionError("denied write tool still created a ticket")
        _log("read scope denied sayvors_open_ticket with no ticket side effect")

        # 6) Refresh rotation: a new pair is issued and the old one dies.
        status, _, raw = _http_json(
            "POST",
            f"{base}/api/v1/mcp/oauth/token",
            form={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            },
        )
        if status != 200:
            raise AssertionError(f"Refresh failed: {status} {raw[:300]}")
        rotated = json.loads(raw)
        if rotated.get("refresh_token") == refresh:
            raise AssertionError("Refresh token did not rotate")
        status, _, raw = _http_json(
            "POST",
            f"{base}/api/v1/mcp/oauth/token",
            form={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            },
        )
        if status != 400:
            raise AssertionError(f"The old refresh token still works: {status}")
        access2 = rotated["access_token"]

        # 7) Settings lists the grant and revoking it kills access immediately.
        # The consent redirect left us on the stub callback origin, so go back
        # to the Sayvors web app before making relative API calls.
        # domcontentloaded + sidebar: "networkidle" never settles on a page
        # that keeps polling in the background.
        page.goto(f"{web}/dashboard", wait_until="domcontentloaded", timeout=60000)
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=60000)
        connections = _browser_fetch(page, "GET", "/api/v1/mcp/oauth/connections")
        rows = connections.get("data") or []
        row = next(
            (c for c in rows if c.get("client_name") == MCP_E2E_CLIENT_NAME), None
        )
        if connections["status"] != 200 or row is None:
            raise AssertionError(f"Connection not listed in settings: {connections}")
        serialized = json.dumps(rows)
        if access in serialized or access2 in serialized or refresh in serialized:
            raise AssertionError("Connections API leaked a token value")
        revoked = _browser_fetch(
            page, "DELETE", f"/api/v1/mcp/oauth/connections/{row['id']}"
        )
        if revoked["status"] != 204:
            raise AssertionError(f"Connection revoke failed: {revoked}")
        status, _, rpc, raw = _mcp_rpc(base, access2, "initialize")
        if status != 401:
            raise AssertionError(f"Revoked access token still works: {status}")
        _log("connection revoke invalidated the access token immediately")

        # 8) The consent page itself must refuse a non-owner member (UI, not
        # just the API): owner-only message, no Allow action.
        member_run = uuid.uuid4().hex[:10]
        member_email = f"e2e.limited+{member_run}@sayvors.com"
        member_password = f"E2e!Limited-{member_run}-Pass1"
        member_id = runtime["run"](
            _create_limited_member(
                runtime["env"],
                fixtures["user_id"],
                member_email,
                member_password,
            )
        )
        # Global cleanup removes these even if this check dies midway.
        fixtures.setdefault("emails", []).append(member_email)
        fixtures.setdefault("user_ids", []).append(member_id)
        member_context = _new_context(browser, viewport={"width": 1440, "height": 900})
        member_page = member_context.new_page()
        try:
            _login_web(
                member_page, web, member_email, member_password, r"/dashboard"
            )
            _, member_challenge = _pkce_pair()
            member_params = {
                **params,
                "state": f"e2e-member-{uuid.uuid4().hex[:8]}",
                "code_challenge": member_challenge,
            }
            member_page.goto(
                f"{base}/api/v1/mcp/oauth/authorize?{urlencode(member_params)}",
                wait_until="networkidle",
                timeout=60000,
            )
            if "/mcp/authorize" not in member_page.url:
                raise AssertionError(
                    f"Member did not reach the consent page: {member_page.url}"
                )
            member_page.get_by_text(
                "Only the workspace owner can connect apps.", exact=False
            ).first.wait_for(state="visible", timeout=20000)
            if member_page.get_by_role("button", name=re.compile(r"^Allow")).count():
                raise AssertionError(
                    "Member consent page still offers the Allow action"
                )
        except Exception:
            _save_failure_screenshot(
                member_page, artifacts_dir, "mcp-oauth-member-consent"
            )
            raise
        finally:
            _close_context(member_context)
        _log("member consent page refused with the owner-only message")

        if errors:
            raise AssertionError(
                "Browser errors during MCP consent flow:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "mcp-oauth-flow")
        raise
    finally:
        _close_context(context)


def _check_mcp_pat_tokens(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Personal MCP token: create once, list hashed, use, revoke kills access."""
    base = api_url.rstrip("/")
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
        created = _browser_fetch(
            page, "POST", "/api/v1/mcp/tokens", {"name": "E2E PAT"}
        )
        data = created.get("data") or {}
        raw_token = data.get("token") or ""
        token_id = data.get("id") or ""
        if created["status"] != 201 or not raw_token.startswith("svm_") or not token_id:
            raise AssertionError(f"PAT creation failed: {created}")
        _log(f"created PAT {token_id} ({data.get('prefix')}ΓÇª)")

        listed = _browser_fetch(page, "GET", "/api/v1/mcp/tokens")
        if listed["status"] != 200:
            raise AssertionError(f"PAT list failed: {listed}")
        if raw_token in json.dumps(listed.get("data")):
            raise AssertionError("PAT list leaked the raw token value")
        row = next(
            (t for t in listed.get("data") or [] if t.get("id") == token_id), None
        )
        if row is None or not row.get("prefix"):
            raise AssertionError(f"Created PAT missing from list: {listed}")

        status, _, rpc, raw = _mcp_rpc(base, raw_token, "initialize")
        if status != 200 or not (rpc or {}).get("result", {}).get("serverInfo"):
            raise AssertionError(f"PAT could not initialize MCP: {status} {raw[:300]}")

        # A PAT must be able to list and call tools, returning real seeded data.
        status, _, rpc, raw = _mcp_rpc(base, raw_token, "tools/list")
        tool_names = {
            t.get("name") for t in (rpc or {}).get("result", {}).get("tools", [])
        }
        if status != 200 or "sayvors_list_locations" not in tool_names:
            raise AssertionError(f"PAT tools/list is wrong: {status} {raw[:300]}")
        status, _, rpc, raw = _mcp_rpc(
            base,
            raw_token,
            "tools/call",
            {"name": "sayvors_list_locations", "arguments": {}},
        )
        locations_text = _tool_text(rpc)
        if (
            fixtures["google_channel_id"] not in locations_text
            or "E2E Google Location" not in locations_text
        ):
            raise AssertionError(
                "PAT tool call did not return the seeded location: "
                f"{locations_text[:500]}"
            )

        revoked = _browser_fetch(page, "DELETE", f"/api/v1/mcp/tokens/{token_id}")
        if revoked["status"] != 204:
            raise AssertionError(f"PAT revoke failed: {revoked}")
        status, _, rpc, raw = _mcp_rpc(base, raw_token, "initialize")
        if status != 401:
            raise AssertionError(f"Revoked PAT still works: {status}")
        _log("revoked PAT is refused with 401")
        if errors:
            raise AssertionError(
                "Browser errors during PAT flow:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "mcp-pat-tokens")
        raise
    finally:
        _close_context(context)


def _check_mcp_read_tools(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Full MCP sweep: every advertised read tool must answer over a PAT.

    Required arguments are filled from the seeded fixtures where that is
    honest (the Google channel, the seeded review). Tools that need an id we
    cannot invent are reported as skipped, never silently passed. Resources
    and prompts are listed and read too. All failures are aggregated so one
    run shows everything that is broken.
    """
    base = api_url.rstrip("/")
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
    failures: list[str] = []
    skipped: list[str] = []
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        created = _browser_fetch(
            page, "POST", "/api/v1/mcp/tokens", {"name": "E2E MCP sweep"}
        )
        token = (created.get("data") or {}).get("token") or ""
        token_id = (created.get("data") or {}).get("id") or ""
        if created["status"] != 201 or not token:
            raise AssertionError(f"Could not create the sweep PAT: {created}")
        try:
            status, _, rpc, raw = _mcp_rpc(base, token, "tools/list")
            tools = (rpc or {}).get("result", {}).get("tools", [])
            if status != 200 or len(tools) < 100:
                raise AssertionError(
                    f"tools/list returned {len(tools)} tools: {raw[:300]}"
                )
            names = {t.get("name") for t in tools}
            if any(
                n.startswith("sayvors_publish_") or n.startswith("sayvors_send_")
                for n in names
            ):
                raise AssertionError(
                    "A direct publish/send tool leaked into the catalog"
                )

            known_args = {
                "channel_id": fixtures["google_channel_id"],
                "location_id": fixtures["google_channel_id"],
                "listing_id": fixtures["google_channel_id"],
                "review_id": "e2e-review-positive",
                "contact_phone": "966500000001",
                "phone": "966500000001",
                "query": "coffee",
                "text": "coffee",
                "search": "coffee",
                "q": "coffee",
                "days": 7,
                "limit": 5,
            }
            calls = 0
            for tool in sorted(tools, key=lambda t: t.get("name") or ""):
                name = tool.get("name") or ""
                if (tool.get("annotations") or {}).get("readOnlyHint") is not True:
                    continue
                schema = tool.get("inputSchema") or {}
                required = list(schema.get("required") or [])
                args = {p: known_args[p] for p in required if p in known_args}
                unfulfilled = [p for p in required if p not in known_args]
                if unfulfilled:
                    skipped.append(f"{name} (required: {', '.join(unfulfilled)})")
                    continue
                status, _, rpc, raw = _mcp_rpc(
                    base, token, "tools/call", {"name": name, "arguments": args}
                )
                calls += 1
                time.sleep(1.1)  # reads are limited to 60/min per credential
                if status != 200 or (rpc or {}).get("error"):
                    failures.append(
                        f"{name}: transport/JSON-RPC error {status} {raw[:200]}"
                    )
                    continue
                result = (rpc or {}).get("result") or {}
                content = result.get("content") or []
                texts = [
                    item.get("text", "")
                    for item in content
                    if isinstance(item, dict) and item.get("type") == "text"
                ]
                if result.get("isError"):
                    failures.append(f"{name}: isError: {' '.join(texts)[:200]}")
                elif not content:
                    failures.append(f"{name}: returned no content")
                elif texts and not "".join(texts).strip():
                    failures.append(f"{name}: returned empty text")

            # Resources and prompts are part of the MCP surface too.
            status, _, rpc, raw = _mcp_rpc(base, token, "resources/list")
            resources = (rpc or {}).get("result", {}).get("resources", [])
            if status != 200 or len(resources) < 8:
                failures.append(
                    f"resources/list returned {len(resources)}: {raw[:200]}"
                )
            for res in resources[:6]:
                uri = res.get("uri")
                if not uri:
                    continue
                status, _, rpc, raw = _mcp_rpc(
                    base, token, "resources/read", {"uri": uri}
                )
                if status != 200 or (rpc or {}).get("error"):
                    failures.append(f"resources/read {uri}: {status} {raw[:200]}")
            status, _, rpc, raw = _mcp_rpc(base, token, "prompts/list")
            prompts = (rpc or {}).get("result", {}).get("prompts", [])
            if status != 200 or not prompts:
                failures.append(f"prompts/list returned nothing: {raw[:200]}")
            for prompt in prompts:
                name = prompt.get("name")
                if not name:
                    continue
                required = [
                    arg.get("name")
                    for arg in prompt.get("arguments") or []
                    if arg.get("required")
                ]
                prompt_args = {
                    key: known_args[key] for key in required if key in known_args
                }
                if len(prompt_args) != len(required):
                    skipped.append(
                        f"prompt {name} (required: {', '.join(required)})"
                    )
                    continue
                status, _, rpc, raw = _mcp_rpc(
                    base,
                    token,
                    "prompts/get",
                    {"name": name, "arguments": prompt_args},
                )
                if status != 200 or (rpc or {}).get("error"):
                    failures.append(f"prompts/get {name}: {status} {raw[:200]}")

            _log(
                f"MCP sweep: {calls} read tools called, "
                f"{len(skipped)} skipped (unfillable required args)"
            )
            for entry in skipped:
                _log(f"MCP sweep skipped: {entry}")
            if failures:
                raise AssertionError(
                    f"MCP sweep failures ({len(failures)}):\n"
                    + "\n".join(failures[:15])
                )
        finally:
            _browser_fetch(page, "DELETE", f"/api/v1/mcp/tokens/{token_id}")
        if errors:
            raise AssertionError(
                "Browser errors during the MCP sweep:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "mcp-read-tools")
        raise
    finally:
        _close_context(context)

