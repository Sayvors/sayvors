#!/usr/bin/env python3
"""Local-only Playwright E2E smoke tests for Sayvors.

This is intentionally NOT wired into GitHub Actions or deploy workflows. Run
it on your machine against the local dev stack:

    # prerequisites: local API on :8000 with local Postgres/Redis, web dev on :3000
    .venv\\Scripts\\python.exe e2e\\local_e2e.py

What it covers right now (smoke lane):
  1. API /readyz is healthy (database, redis, kafka).
  2. Unauthenticated /dashboard redirects to /login.
  3. Invalid web login shows the real error state.
  4. Seeded verified user can log in through the UI -> dashboard loads ->
     session survives a reload -> Sign out returns to /login.
  5. Seeded admin operator can log in through the admin UI -> overview loads
     without an error -> Sign out returns to /login.

Fixtures are created in the local development database and removed in a
finally block. The runner refuses to run against a non-development/test
environment or a non-local database host.

Environment overrides:
    E2E_WEB_URL       default https://dev-web.sayvors.com when the API uses
                      shared COOKIE_DOMAIN=.sayvors.com (this repo's local
                      tunnel setup), else http://localhost:3000. Pass
                      http://localhost:3000 explicitly when COOKIE_DOMAIN is
                      empty (host-only cookies).
    E2E_API_URL       default http://127.0.0.1:8000 (direct API health/readiness)
    E2E_ADMIN_URL     default http://localhost:3001
    E2E_NO_START_ADMIN=1  require an already-running admin dev server
    E2E_ARTIFACTS_DIR default e2e/artifacts
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
API_DIR = REPO_ROOT / "services" / "api"
ADMIN_DIR = REPO_ROOT / "apps" / "admin"


# ---------------------------------------------------------------------------
# Local safety + fixture helpers (run inside services/api cwd so .env loads)
# ---------------------------------------------------------------------------

class FixtureError(RuntimeError):
    pass


def _load_api_environment():
    """Import services/api app settings + DB and enforce local-dev safety."""
    original_cwd = os.getcwd()
    os.chdir(API_DIR)
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))
    try:
        from app.config import settings  # noqa: WPS433 (dynamic import)
        from app.database import async_session, engine
        from app.modules.admin.models import AdminAuditLog, PlatformOperator
        from app.modules.auth.models import LoginAttempt, RefreshToken
        from app.modules.billing.models import BillingEvent, TenantSubscription
        from app.modules.billing.service import grant_trial_credit
        from app.modules.users.models import User
        from app.security import hash_password
    except Exception:
        os.chdir(original_cwd)
        raise

    if settings.ENVIRONMENT not in {"development", "test"}:
        os.chdir(original_cwd)
        raise FixtureError(
            f"Refusing E2E fixtures: ENVIRONMENT={settings.ENVIRONMENT!r} "
            "(must be development or test)."
        )
    parsed = urlsplit(settings.DATABASE_URL)
    host = (parsed.hostname or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        os.chdir(original_cwd)
        raise FixtureError(
            f"Refusing E2E fixtures: DATABASE_URL host is not local ({host!r})."
        )
    return {
        "settings": settings,
        "async_session": async_session,
        "engine": engine,
        "User": User,
        "PlatformOperator": PlatformOperator,
        "AdminAuditLog": AdminAuditLog,
        "LoginAttempt": LoginAttempt,
        "RefreshToken": RefreshToken,
        "BillingEvent": BillingEvent,
        "TenantSubscription": TenantSubscription,
        "grant_trial_credit": grant_trial_credit,
        "hash_password": hash_password,
        "original_cwd": original_cwd,
    }


async def _seed_fixtures(env: dict, run_id: str) -> dict:
    db_mod = env["async_session"]
    User = env["User"]
    PlatformOperator = env["PlatformOperator"]
    hash_password = env["hash_password"]

    # Use a real TLD: pydantic's EmailStr rejects special-use domains like
    # .test/.invalid/.example, and login validates the email format.
    user_email = f"e2e.smoke+{run_id}@sayvors.com"
    user_password = f"E2e!User-{run_id}-Pass1"
    new_user_email = f"e2e.new+{run_id}@sayvors.com"
    new_user_password = f"E2e!New-{run_id}-Pass1"
    admin_username = f"e2e_admin_{run_id}"
    admin_password = f"E2e!Admin-{run_id}-Pass1"

    async with db_mod() as db:
        user = User(
            first_name="E2E",
            last_name="Smoke",
            email=user_email,
            password_hash=hash_password(user_password),
            email_verified=True,
            onboarded=True,
            newsletter=False,
        )
        new_user = User(
            first_name="New",
            last_name="User",
            email=new_user_email,
            password_hash=hash_password(new_user_password),
            email_verified=True,
            onboarded=False,
            newsletter=False,
        )
        operator = PlatformOperator(
            username=admin_username,
            password_hash=hash_password(admin_password),
            role="superadmin",
            is_active=True,
        )
        db.add(user)
        db.add(new_user)
        await db.flush()  # assign ids before the trial ledger/subscription rows
        await env["grant_trial_credit"](user, db)
        await env["grant_trial_credit"](new_user, db)
        db.add(operator)
        await db.commit()
        return {
            "user_id": user.id,
            "user_email": user_email,
            "user_password": user_password,
            "new_user_id": new_user.id,
            "new_user_email": new_user_email,
            "new_user_password": new_user_password,
            "user_ids": [user.id, new_user.id],
            "emails": [user_email, new_user_email],
            "admin_username": admin_username,
            "admin_password": admin_password,
            "admin_id": operator.id,
        }


async def _cleanup_fixtures(env: dict, fixtures: dict) -> None:
    from sqlalchemy import delete

    db_mod = env["async_session"]
    User = env["User"]
    PlatformOperator = env["PlatformOperator"]
    AdminAuditLog = env["AdminAuditLog"]
    LoginAttempt = env["LoginAttempt"]
    RefreshToken = env["RefreshToken"]
    BillingEvent = env["BillingEvent"]
    TenantSubscription = env["TenantSubscription"]

    user_ids = fixtures.get("user_ids") or [fixtures["user_id"]]
    emails = fixtures.get("emails") or [fixtures["user_email"]]

    async with db_mod() as db:
        for uid in user_ids:
            await db.execute(
                delete(RefreshToken).where(RefreshToken.user_id == uid)
            )
            await db.execute(
                delete(BillingEvent).where(BillingEvent.tenant_id == uid)
            )
            await db.execute(
                delete(TenantSubscription).where(TenantSubscription.tenant_id == uid)
            )
        for email in emails:
            await db.execute(
                delete(LoginAttempt).where(LoginAttempt.email == email)
            )
        await db.execute(
            delete(AdminAuditLog).where(
                AdminAuditLog.operator_username == fixtures["admin_username"]
            )
        )
        await db.execute(
            delete(PlatformOperator).where(PlatformOperator.id == fixtures["admin_id"])
        )
        for uid in user_ids:
            await db.execute(delete(User).where(User.id == uid))
        await db.commit()


# ---------------------------------------------------------------------------
# Small HTTP + process utilities
# ---------------------------------------------------------------------------

def _http_get(url: str, timeout: float = 5.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _wait_for_http(url: str, timeout: float = 120.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = _http_get(url, timeout=2.0)
            if 200 <= status < 500:
                return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def _start_admin_server(admin_url: str, artifacts_dir: Path) -> tuple[subprocess.Popen, object]:
    parsed = urlsplit(admin_url)
    port = parsed.port or 3001
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise FixtureError("npm is not on PATH; start apps/admin manually or set E2E_NO_START_ADMIN=1.")

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    log_path = artifacts_dir / "admin-dev.log"
    log_file = log_path.open("w", encoding="utf-8", errors="replace")
    env = os.environ.copy()
    env.setdefault("NEXT_PUBLIC_API_URL", "http://localhost:8000")
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [npm, "run", "dev", "--", "-p", str(port)],
        cwd=str(ADMIN_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    if not _wait_for_http(f"{admin_url.rstrip('/')}/login", timeout=240):
        _stop_process_tree(proc)
        log_file.flush()
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        log_file.close()
        raise FixtureError(
            f"Admin dev server did not become ready at {admin_url}. "
            f"Log tail:\n{tail}"
        )
    return proc, log_file


def _stop_process_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=20,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Playwright checks
# ---------------------------------------------------------------------------

def _attach_error_collectors(page, errors: list[str], allowed_console: list[str]) -> None:
    def _page_error(exc):
        errors.append(f"pageerror: {exc}")

    def _console(msg):
        if msg.type != "error":
            return
        text = msg.text
        if any(token in text for token in allowed_console):
            return
        errors.append(f"console.error: {text}")

    page.on("pageerror", _page_error)
    page.on("console", _console)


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

    # Public MCP/OAuth surface: discovery + docs must be available and the
    # protected MCP endpoint must reject unauthenticated requests.
    for path, expected in (
        ("/.well-known/oauth-protected-resource", 200),
        ("/.well-known/oauth-authorization-server", 200),
        ("/api/v1/mcp/docs", 200),
        ("/api/v1/mcp", 401),
    ):
        status, body = _http_get(f"{base}{path}", timeout=10)
        if status != expected:
            raise AssertionError(
                f"GET {path} returned {status}, expected {expected}: {body[:200]!r}"
            )
    discovery_status, discovery_body = _http_get(
        f"{base}/.well-known/oauth-protected-resource", timeout=10
    )
    discovery = json.loads(discovery_body)
    if not discovery.get("resource"):
        raise AssertionError(f"OAuth protected-resource metadata lacks resource: {discovery}")


WEB_LOGIN_CONSOLE_ALLOWED = [
    "status of 401",
    "Failed to load resource: the server responded with a status of 401",
    # The Next.js dev proxy does not upgrade /api/v1/inbox/ws; this is a known
    # local-dev transport limitation, not an app exception.
    "WebSocket connection to 'wss://",
]


def _wait_for_react_hydration(page) -> None:
    """Wait until the login form is hydrated before clicking submit.

    A click before React attaches turns the form into a native GET submit
    (email/password land in the query string) under dev-server load.
    """
    page.wait_for_function(
        """() => {
            const el = document.querySelector('#email') || document.querySelector('input');
            if (!el) return false;
            return Object.keys(el).some(
                (k) => k.startsWith('__reactFiber$') || k.startsWith('__reactProps$')
            );
        }""",
        timeout=30000,
    )


def _login_web(page, web_url: str, email: str, password: str, expected_url: str) -> None:
    page.goto(f"{web_url.rstrip('/')}/login", wait_until="networkidle", timeout=60000)
    _wait_for_react_hydration(page)
    page.locator("#email").fill(email)
    page.locator("#password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(re.compile(expected_url), timeout=60000)
    page.wait_for_load_state("networkidle")


def _dismiss_first_visit_tour(page) -> None:
    skip_tour = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
        "button", name="Skip & exit"
    )
    try:
        skip_tour.wait_for(state="visible", timeout=3000)
        skip_tour.click()
    except Exception:
        pass


def _check_web_feature_surfaces(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Logged-in contract + route smoke across the main tenant surfaces."""
    context = browser.new_context(viewport={"width": 1440, "height": 900})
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
        _login_web(
            page, web_url, fixtures["user_email"], fixtures["user_password"], r"/dashboard"
        )
        _dismiss_first_visit_tour(page)
        base = web_url.rstrip("/")

        # Authenticated API contract checks through the browser's real cookie jar.
        api_paths = [
            "/api/v1/auth/me",
            "/api/v1/channels?limit=100",
            "/api/v1/billing/budget",
            "/api/v1/billing/entitlements",
            "/api/v1/team/context",
            "/api/v1/onboarding",
            "/api/v1/mcp/approvals/pending-count",
            "/api/v1/notifications/unread-count",
        ]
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
        web_routes = [
            "/dashboard/channels",
            "/dashboard/reviews",
            "/dashboard/locations",
            "/dashboard/databank",
            "/dashboard/approvals",
            "/dashboard/billing",
            "/dashboard/usage",
            "/dashboard/settings",
            "/dashboard/analytics",
            "/dashboard/reports",
        ]
        for route in web_routes:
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
        if errors:
            raise AssertionError(
                "Browser errors during tenant feature route smoke:\n"
                + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-feature-surfaces")
        raise
    finally:
        context.close()


def _check_web_onboarding_flow(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """A newly verified, not-yet-onboarded user lands in the onboarding flow."""
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    try:
        _login_web(
            page,
            web_url,
            fixtures["new_user_email"],
            fixtures["new_user_password"],
            r"/onboarding",
        )
        page.get_by_role("heading", name="Welcome to Sayvors").wait_for(
            state="visible", timeout=30000
        )
        if "/onboarding" not in page.url:
            raise AssertionError(f"New user did not stay on onboarding: {page.url}")
        if errors:
            raise AssertionError(
                "Browser errors during onboarding flow:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-onboarding-flow")
        raise
    finally:
        context.close()


def _check_web_auth_flow(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    context = browser.new_context(viewport={"width": 1440, "height": 900})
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
        # 1) Unauthenticated protected route redirects to /login.
        page.goto(f"{web_url.rstrip('/')}/dashboard", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.wait_for_load_state("networkidle")
        _wait_for_react_hydration(page)
        if page.get_by_role("heading", name="Sign in").count() == 0:
            raise AssertionError("Login heading did not render after protected-route redirect.")
        if page.locator("#email").count() == 0 or page.locator("#password").count() == 0:
            raise AssertionError("Login email/password inputs are missing.")

        # 2) Invalid credentials show a real inline error, not a silent failure.
        page.locator("#email").fill(fixtures["user_email"])
        page.locator("#password").fill("definitely-wrong-password-1")
        page.get_by_role("button", name="Sign in").click()
        error_locator = page.get_by_text("Invalid email or password", exact=True)
        error_locator.wait_for(state="visible", timeout=20000)

        # 3) Correct credentials log in and land on the dashboard.
        page.locator("#password").fill(fixtures["user_password"])
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(re.compile(r"/dashboard"), timeout=60000)
        page.wait_for_load_state("networkidle")
        sidebar = page.locator("#dashboard-sidebar")
        sidebar.wait_for(state="visible", timeout=30000)
        if "E2E" not in page.locator("body").inner_text():
            raise AssertionError("Seeded user name did not appear on the dashboard.")

        # First-visit product tour modal: dismiss it so it cannot intercept the
        # account menu on the next interaction.
        skip_tour = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
            "button", name="Skip & exit"
        )
        try:
            skip_tour.wait_for(state="visible", timeout=3000)
            skip_tour.click()
        except Exception:
            pass

        # 4) Session survives a full page reload (cookie/refresh path).
        page.reload(wait_until="networkidle", timeout=60000)
        if "/dashboard" not in page.url:
            raise AssertionError(f"Reload lost session, ended at {page.url}")
        sidebar.wait_for(state="visible", timeout=30000)

        # 5) Sign out from the profile menu returns to /login.
        page.get_by_role("button", name="Account menu").click()
        sign_out = page.get_by_role("button", name=re.compile(r"Sign out", re.I))
        sign_out.wait_for(state="visible", timeout=15000)
        sign_out.click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.get_by_role("heading", name="Sign in").wait_for(state="visible", timeout=20000)

        # App code should not throw uncaught JS/console errors during the flow.
        if errors:
            raise AssertionError("Browser errors during web auth flow:\n" + "\n".join(errors[:10]))
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-auth-flow")
        raise
    finally:
        context.close()


def _check_admin_login_flow(
    browser,
    admin_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    context = browser.new_context(viewport={"width": 1440, "height": 900})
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

        admin_routes = [
            "/tenants",
            "/revenue",
            "/plans-pricing",
            "/usage",
            "/jobs",
            "/logs",
            "/backups",
            "/meta-events",
            "/llms",
            "/voice",
            "/asr",
            "/embeddings",
            "/operators",
            "/audit-log",
        ]
        for route in admin_routes:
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

        sign_out = page.get_by_role("button", name="Sign out")
        sign_out.wait_for(state="visible", timeout=10000)
        sign_out.click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.get_by_role("heading", name="Sayvors Admin").wait_for(state="visible", timeout=20000)
        if errors:
            raise AssertionError("Browser errors during admin flow:\n" + "\n".join(errors[:10]))
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "admin-login-flow")
        raise
    finally:
        context.close()


def _save_failure_screenshot(page, artifacts_dir: Path, name: str) -> None:
    try:
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = artifacts_dir / f"{stamp}-{name}.png"
        page.screenshot(path=str(path), full_page=True)
        print(f"[artifact] failure screenshot: {path}")
    except Exception as exc:  # never mask the real failure
        print(f"[artifact] could not save screenshot: {exc}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True, errors="replace")
        sys.stderr.reconfigure(line_buffering=True, errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Local-only Playwright E2E smoke tests")
    parser.add_argument(
        "--web-url",
        default=os.environ.get("E2E_WEB_URL"),
        help="Web URL (default: E2E_WEB_URL, else https://dev-web.sayvors.com "
        "when COOKIE_DOMAIN is shared, else http://localhost:3000)",
    )
    parser.add_argument("--api-url", default=os.environ.get("E2E_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--admin-url", default=os.environ.get("E2E_ADMIN_URL", "http://localhost:3001"))
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--artifacts-dir",
        default=os.environ.get("E2E_ARTIFACTS_DIR", str(SCRIPT_DIR / "artifacts")),
    )
    args = parser.parse_args()
    artifacts_dir = Path(args.artifacts_dir)
    if not artifacts_dir.is_absolute():
        artifacts_dir = REPO_ROOT / artifacts_dir

    started_admin = None
    admin_log_file = None
    env = None
    fixtures = None
    cleanup_ok = False
    loop = None
    results: list[tuple[str, bool, str]] = []

    try:
        # Preflight: API readiness (direct local API).
        env = _load_api_environment()
        if not args.web_url:
            # This repo's local .env uses shared-domain cookies
            # (COOKIE_DOMAIN=.sayvors.com) and the documented dev tunnel
            # dev-web.sayvors.com. With COOKIE_DOMAIN cleared (host-only),
            # http://localhost:3000 works directly.
            args.web_url = (
                "https://dev-web.sayvors.com"
                if env["settings"].COOKIE_DOMAIN
                else "http://localhost:3000"
            )
        print(f"API:   {args.api_url}")
        print(f"Web:   {args.web_url}")
        print(f"Admin: {args.admin_url}")
        print(f"DB fixture environment: {env['settings'].ENVIRONMENT} ({urlsplit(env['settings'].DATABASE_URL).hostname})")

        # Keep one event loop for seed + cleanup so asyncpg's pool is never
        # reused across closed loops (which made cleanup fail after a test).
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        run_id = uuid.uuid4().hex[:10]
        fixtures = loop.run_until_complete(_seed_fixtures(env, run_id))
        print(f"Created temporary user {fixtures['user_email']} and admin {fixtures['admin_username']}")

        # Admin dev server: reuse if already up, otherwise start and clean up.
        admin_ready = False
        try:
            status, _ = _http_get(f"{args.admin_url.rstrip('/')}/login", timeout=3)
            admin_ready = 200 <= status < 500
        except Exception:
            admin_ready = False
        if not admin_ready:
            if os.environ.get("E2E_NO_START_ADMIN") == "1":
                raise FixtureError(
                    f"Admin app is not reachable at {args.admin_url} and "
                    "E2E_NO_START_ADMIN=1 is set."
                )
            print("Starting admin dev server (temporary, stopped after run)...")
            started_admin, admin_log_file = _start_admin_server(args.admin_url, artifacts_dir)

        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not args.headed)

            checks = [
                ("api-readyz", lambda: _check_api_ready(args.api_url)),
                (
                    "web-auth-flow",
                    lambda: _check_web_auth_flow(browser, args.web_url, fixtures, artifacts_dir),
                ),
                (
                    "web-feature-surfaces",
                    lambda: _check_web_feature_surfaces(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "web-onboarding-flow",
                    lambda: _check_web_onboarding_flow(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "admin-console-flow",
                    lambda: _check_admin_login_flow(browser, args.admin_url, fixtures, artifacts_dir),
                ),
            ]
            for name, fn in checks:
                started = time.time()
                try:
                    fn()
                    elapsed = time.time() - started
                    results.append((name, True, f"{elapsed:.1f}s"))
                    print(f"[PASS] {name} ({elapsed:.1f}s)")
                except Exception as exc:  # noqa: BLE001 - report every check result
                    elapsed = time.time() - started
                    results.append((name, False, f"{elapsed:.1f}s: {exc}"))
                    print(f"[FAIL] {name} ({elapsed:.1f}s): {exc}")
            browser.close()

        cleanup_ok = True
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] {exc}", file=sys.stderr)
        results.append(("setup", False, str(exc)))
    finally:
        if env is not None and fixtures is not None:
            try:
                assert loop is not None
                loop.run_until_complete(_cleanup_fixtures(env, fixtures))
                loop.run_until_complete(env["engine"].dispose())
                print("Removed temporary E2E fixtures.")
                cleanup_ok = True
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] Fixture cleanup failed: {exc}", file=sys.stderr)
        if loop is not None:
            try:
                loop.close()
            except Exception:
                pass
        if env is not None:
            try:
                os.chdir(env["original_cwd"])
            except Exception:
                pass
        if started_admin is not None:
            _stop_process_tree(started_admin)
            print("Stopped temporary admin dev server.")
        if admin_log_file is not None:
            try:
                admin_log_file.close()
            except Exception:
                pass

    failed = [name for name, ok, _ in results if not ok]
    print("\nSummary:")
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")
    if not cleanup_ok:
        print("Note: fixture cleanup did not complete cleanly.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
