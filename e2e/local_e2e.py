#!/usr/bin/env python3
"""Local-only Playwright E2E smoke tests for Sayvors.

This is intentionally NOT wired into GitHub Actions or deploy workflows. Run
it on your machine against the local dev stack:

    # prerequisites: local API on :8000 with local Postgres/Redis, web dev on :3000
    .venv\\Scripts\\python.exe e2e\\local_e2e.py

What it covers right now:
  1. API /readyz + public OAuth/MCP discovery + docs + unauth MCP 401.
  2. Unauthenticated dashboard redirect, invalid login error, seeded user
     login -> dashboard -> reload session -> Sign out.
  3. Authenticated API contracts + route smoke across tenant surfaces.
  4. New-user onboarding UI completion (onboarded=true persisted).
  5. Signup UI -> OTP verify -> forgot/reset password -> login with new password.
  6. Tenant feature mutations: onboarding checklist + business intake saves,
     billing request create/dedupe/list, MCP draft + executable approval
     (queues durable job), team invite preview/accept UI, inbox send failure
     path + thread history.
  7. Channel OAuth callback safety redirects (Google/Meta/X).
  8. Admin overview + admin route smoke across platform/money/operations.

Fixtures are created in the local development database and removed in a
finally block. The runner refuses to run against a non-development/test
environment or a non-local database host.

Logging:
    Every run writes a timestamped step-by-step log to
    e2e/artifacts/local-e2e-<UTC>.log (including the admin dev server log path,
    each check/route step, and full tracebacks on failure). Pass --verbose (-v)
    to also echo those step lines to stdout. The local API/web server logs stay
    in whatever terminals started them; the runner only controls the admin dev
    server log.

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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
API_DIR = REPO_ROOT / "services" / "api"
ADMIN_DIR = REPO_ROOT / "apps" / "admin"

_LOG_PATH: Path | None = None
_LOG_HANDLE = None
_VERBOSE = False


def _log(message: str) -> None:
    """Write a timestamped step line to the run log (and stdout with -v)."""
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    if _VERBOSE:
        print(f"[log] {message}")
    if _LOG_HANDLE is not None:
        try:
            _LOG_HANDLE.write(f"{stamp} {message}\n")
            _LOG_HANDLE.flush()
        except Exception:
            pass


def _open_run_log(artifacts_dir: Path) -> Path:
    global _LOG_PATH, _LOG_HANDLE
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    _LOG_PATH = artifacts_dir / f"local-e2e-{stamp}.log"
    _LOG_HANDLE = _LOG_PATH.open("w", encoding="utf-8", errors="replace")
    return _LOG_PATH


def _close_run_log() -> None:
    global _LOG_HANDLE
    if _LOG_HANDLE is not None:
        try:
            _LOG_HANDLE.close()
        except Exception:
            pass
        _LOG_HANDLE = None


# ---------------------------------------------------------------------------
# Local safety + fixture helpers (run inside services/api cwd so .env loads)
# ---------------------------------------------------------------------------

class FixtureError(RuntimeError):
    pass


class _AsyncRuntime:
    """Background asyncio loop for DB/Redis helpers.

    Playwright's sync API owns an event loop in the main thread while the
    browser is running, so ``asyncio.run`` / ``loop.run_until_complete`` inside
    a browser check raises 'Cannot run the event loop while another loop is
    running'. Keeping one dedicated loop thread lets fixture helpers run while
    Playwright is active.
    """

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _run() -> None:
            asyncio.set_event_loop(self.loop)
            ready.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=_run, name="e2e-async-runtime", daemon=True)
        self.thread.start()
        ready.wait(timeout=5)

    def run(self, coro, timeout: float = 60.0):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return future.result(timeout=timeout)

    def stop(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=5)
        finally:
            try:
                self.loop.close()
            except Exception:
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
        from app.modules.admin.models import (
            AdminAuditLog,
            AdminNotification,
            PlatformOperator,
        )
        from app.modules.auth.models import (
            EmailVerification,
            LoginAttempt,
            PasswordReset,
            RefreshToken,
        )
        from app.modules.billing.models import (
            BillingEvent,
            BillingRequest,
            TenantSubscription,
        )
        from app.modules.billing.service import grant_trial_credit
        from app.modules.channels.models import Channel, ChannelMessage, ChannelThread
        from app.modules.email.models import EmailOutbox
        from app.modules.jobs.models import Job
        from app.modules.mcp_server import approvals as mcp_approvals
        from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest
        from app.modules.profile.models import TenantIntakeAnswer
        from app.modules.redis.client import get_redis
        from app.modules.team.models import TeamMember, TeamMemberChannel, TeamRole
        from app.modules.users.models import User
        from app.security import (
            create_password_reset_token,
            hash_password,
            hash_token,
        )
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
        "AdminNotification": AdminNotification,
        "LoginAttempt": LoginAttempt,
        "RefreshToken": RefreshToken,
        "EmailVerification": EmailVerification,
        "PasswordReset": PasswordReset,
        "BillingEvent": BillingEvent,
        "BillingRequest": BillingRequest,
        "TenantSubscription": TenantSubscription,
        "TenantIntakeAnswer": TenantIntakeAnswer,
        "Channel": Channel,
        "ChannelMessage": ChannelMessage,
        "ChannelThread": ChannelThread,
        "EmailOutbox": EmailOutbox,
        "Job": Job,
        "McpApprovalEvent": McpApprovalEvent,
        "McpApprovalRequest": McpApprovalRequest,
        "mcp_approvals": mcp_approvals,
        "TeamMember": TeamMember,
        "TeamMemberChannel": TeamMemberChannel,
        "TeamRole": TeamRole,
        "get_redis": get_redis,
        "grant_trial_credit": grant_trial_credit,
        "create_password_reset_token": create_password_reset_token,
        "hash_password": hash_password,
        "hash_token": hash_token,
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
    signup_email = f"e2e.signup+{run_id}@sayvors.com"
    signup_password = f"E2e!Signup-{run_id}-Pass1"
    signup_new_password = f"E2e!Reset-{run_id}-Pass1"
    invite_email = f"e2e.member+{run_id}@sayvors.com"
    invite_password = f"E2e!Member-{run_id}-Pass1"
    admin_username = f"e2e_admin_{run_id}"
    admin_password = f"E2e!Admin-{run_id}-Pass1"
    inbox_channel_id = str(uuid.uuid4())

    async with db_mod() as db:
        user = User(
            first_name="E2E",
            last_name="Smoke",
            email=user_email,
            password_hash=hash_password(user_password),
            email_verified=True,
            onboarded=True,
            newsletter=False,
            business_name="E2E Smoke Business",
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
        inbox_channel = env["Channel"](
            id=inbox_channel_id,
            user_id=user.id if getattr(user, "id", None) else "",
            platform="whatsapp",
            platform_user_id="e2e-pn-1",
            display_name="E2E WhatsApp",
            status="active",
        )
        db.add(user)
        db.add(new_user)
        await db.flush()  # assign ids before the trial ledger/subscription rows
        inbox_channel.user_id = user.id
        await env["grant_trial_credit"](user, db)
        await env["grant_trial_credit"](new_user, db)
        db.add(operator)
        db.add(inbox_channel)
        await db.commit()
        return {
            "user_id": user.id,
            "user_email": user_email,
            "user_password": user_password,
            "new_user_id": new_user.id,
            "new_user_email": new_user_email,
            "new_user_password": new_user_password,
            "signup_email": signup_email,
            "signup_password": signup_password,
            "signup_new_password": signup_new_password,
            "invite_email": invite_email,
            "invite_password": invite_password,
            "inbox_channel_id": inbox_channel_id,
            "user_ids": [user.id, new_user.id],
            "emails": [
                user_email,
                new_user_email,
                signup_email,
                invite_email,
            ],
            "admin_username": admin_username,
            "admin_password": admin_password,
            "admin_id": operator.id,
        }


async def _cleanup_fixtures(env: dict, fixtures: dict) -> None:
    from sqlalchemy import delete, or_, select

    db_mod = env["async_session"]
    User = env["User"]
    PlatformOperator = env["PlatformOperator"]
    AdminAuditLog = env["AdminAuditLog"]
    AdminNotification = env["AdminNotification"]
    LoginAttempt = env["LoginAttempt"]
    RefreshToken = env["RefreshToken"]
    EmailVerification = env["EmailVerification"]
    PasswordReset = env["PasswordReset"]
    BillingEvent = env["BillingEvent"]
    BillingRequest = env["BillingRequest"]
    TenantSubscription = env["TenantSubscription"]
    TenantIntakeAnswer = env["TenantIntakeAnswer"]
    Channel = env["Channel"]
    ChannelMessage = env["ChannelMessage"]
    ChannelThread = env["ChannelThread"]
    EmailOutbox = env["EmailOutbox"]
    Job = env["Job"]
    McpApprovalEvent = env["McpApprovalEvent"]
    McpApprovalRequest = env["McpApprovalRequest"]
    TeamMember = env["TeamMember"]
    TeamMemberChannel = env["TeamMemberChannel"]
    TeamRole = env["TeamRole"]

    emails = list(dict.fromkeys(fixtures.get("emails") or [fixtures["user_email"]]))
    user_rows = list(
        (await _query(db_mod, select(User).where(User.email.in_(emails))))
    )
    user_ids = list(
        dict.fromkeys(
            [*fixtures.get("user_ids", []), *fixtures.get("user_ids", [fixtures["user_id"]]), *[u.id for u in user_rows]]
        )
    )

    async with db_mod() as db:
        await db.execute(
            delete(McpApprovalEvent).where(McpApprovalEvent.tenant_id.in_(user_ids))
        )
        await db.execute(
            delete(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id.in_(user_ids)
            )
        )
        await db.execute(delete(Job).where(Job.tenant_id.in_(user_ids)))
        member_rows = list(
            (
                await db.execute(
                    select(TeamMember.id).where(
                        or_(
                            TeamMember.tenant_id.in_(user_ids),
                            TeamMember.user_id.in_(user_ids),
                            TeamMember.email.in_(emails),
                        )
                    )
                )
            ).scalars().all()
        )
        if member_rows:
            await db.execute(
                delete(TeamMemberChannel).where(
                    TeamMemberChannel.member_id.in_(member_rows)
                )
            )
            await db.execute(delete(TeamMember).where(TeamMember.id.in_(member_rows)))
        await db.execute(delete(TeamRole).where(TeamRole.tenant_id.in_(user_ids)))
        channel_ids = list(
            (
                await db.execute(
                    select(Channel.id).where(
                        or_(
                            Channel.id == fixtures.get("inbox_channel_id", ""),
                            Channel.user_id.in_(user_ids),
                        )
                    )
                )
            ).scalars().all()
        )
        if channel_ids:
            await db.execute(
                delete(ChannelMessage).where(
                    ChannelMessage.channel_id.in_(channel_ids)
                )
            )
            await db.execute(
                delete(ChannelThread).where(ChannelThread.channel_id.in_(channel_ids))
            )
            await db.execute(delete(Channel).where(Channel.id.in_(channel_ids)))
        for uid in user_ids:
            await db.execute(
                delete(RefreshToken).where(RefreshToken.user_id == uid)
            )
            await db.execute(
                delete(EmailVerification).where(EmailVerification.user_id == uid)
            )
            await db.execute(
                delete(PasswordReset).where(PasswordReset.user_id == uid)
            )
            await db.execute(
                delete(BillingEvent).where(BillingEvent.tenant_id == uid)
            )
            await db.execute(
                delete(BillingRequest).where(BillingRequest.tenant_id == uid)
            )
            await db.execute(
                delete(TenantSubscription).where(TenantSubscription.tenant_id == uid)
            )
            await db.execute(
                delete(TenantIntakeAnswer).where(TenantIntakeAnswer.tenant_id == uid)
            )
        for email in emails:
            await db.execute(
                delete(LoginAttempt).where(LoginAttempt.email == email)
            )
            await db.execute(
                delete(EmailOutbox).where(EmailOutbox.to_email == email)
            )
            await db.execute(
                delete(AdminNotification).where(
                    AdminNotification.body.contains(email)
                )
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

    try:
        redis = await env["get_redis"]()
        keys: list[str] = []
        for email in emails:
            lowered = email.strip().lower()
            keys.extend(
                [
                    f"otp:{lowered}",
                    f"otp:attempts:{lowered}",
                    f"otp:cooldown:{lowered}",
                    f"otp:daily:{lowered}",
                    f"forgot:cooldown:{lowered}",
                    f"forgot:daily:{lowered}",
                ]
            )
        if keys:
            await redis.delete(*keys)
    except Exception:
        pass


async def _query(db_mod, stmt):
    async with db_mod() as db:
        return (await db.execute(stmt)).scalars().all()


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
    _log(f"starting admin dev server on port {port}; server log: {log_path}")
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
    _log(f"readyz ok: checks={checks}")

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
        _log(f"GET {path} -> {status} (expected {expected})")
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
            const el = document.querySelector('#email')
                || document.querySelector('form input')
                || document.querySelector('button')
                || document.querySelector('input');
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


def _browser_fetch(page, method: str, path: str, body: dict | None = None) -> dict:
    """Call the local API from a logged-in page with the CSRF double-submit."""
    return page.evaluate(
        """async ({method, path, body}) => {
            const parseCsrf = () => {
                const parts = document.cookie.split(';')
                    .map((c) => c.trim())
                    .filter((c) => c.startsWith('csrf_token='));
                if (!parts.length) return '';
                return decodeURIComponent(parts[parts.length - 1].slice('csrf_token='.length));
            };
            let token = parseCsrf();
            if (!token && method !== 'GET') {
                const res = await fetch('/api/v1/auth/csrf-token', {
                    method: 'POST', credentials: 'include',
                });
                if (res.ok) {
                    const data = await res.json().catch(() => ({}));
                    token = data.csrf_token || parseCsrf();
                }
            }
            const headers = {};
            if (body !== null && body !== undefined) headers['Content-Type'] = 'application/json';
            if (method !== 'GET' && method !== 'HEAD') headers['X-CSRF-Token'] = token;
            let res;
            try {
                res = await fetch(path, {
                    method,
                    credentials: 'include',
                    headers,
                    body: body !== null && body !== undefined ? JSON.stringify(body) : undefined,
                });
            } catch (err) {
                return {status: 0, data: null, error: String(err)};
            }
            let data = null;
            try { data = await res.json(); } catch (_) {}
            return {status: res.status, data};
        }""",
        {"method": method, "path": path, "body": body},
    )


def _prepare_otp(runtime: dict, email: str, code: str = "424242") -> None:
    """Block real OTP email delivery and install a known code in local Redis."""
    env = runtime["env"]

    async def _go():
        redis = await env["get_redis"]()
        lowered = email.strip().lower()
        digest = hmac.new(
            env["settings"].JWT_SECRET.encode(),
            f"{lowered}:{code}".encode(),
            hashlib.sha256,
        ).hexdigest()
        # Cooldown key makes send_otp_email return False before it would queue
        # a real email; our known digest remains in the OTP key.
        await redis.set(f"otp:cooldown:{lowered}", "1", ex=600)
        await redis.set(f"otp:{lowered}", digest, ex=600)

    runtime["run"](_go())


def _seed_reset_token(runtime: dict, email: str) -> str:
    """Create a known password-reset JWT + DB row for the signup user."""
    env = runtime["env"]
    from sqlalchemy import delete, select

    async def _go():
        async with env["async_session"]() as db:
            user = (
                await db.execute(select(env["User"]).where(env["User"].email == email.strip().lower()))
            ).scalar_one_or_none()
            if user is None:
                raise RuntimeError(f"Cannot seed reset token: user {email} not found")
            await db.execute(
                delete(env["PasswordReset"]).where(env["PasswordReset"].user_id == user.id)
            )
            raw = env["create_password_reset_token"](user.id)
            db.add(
                env["PasswordReset"](
                    user_id=user.id,
                    token_hash=env["hash_token"](raw),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            await db.commit()
            return raw

    return runtime["run"](_go())


def _seed_invite_token(runtime: dict, email: str, raw_token: str) -> None:
    """Point a pending invite row at a known raw token for the UI accept flow."""
    env = runtime["env"]
    from sqlalchemy import select

    async def _go():
        async with env["async_session"]() as db:
            member = (
                await db.execute(
                    select(env["TeamMember"]).where(
                        env["TeamMember"].email == email.strip().lower(),
                        env["TeamMember"].status == "invited",
                    )
                )
            ).scalar_one_or_none()
            if member is None:
                raise RuntimeError(f"Cannot seed invite token: invite for {email} missing")
            member.invite_token_hash = env["hash_token"](raw_token)
            member.invite_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
            await db.commit()

    runtime["run"](_go())


def _create_mcp_approval_fixtures(runtime: dict, tenant_id: str, actor_id: str) -> tuple[str, str]:
    env = runtime["env"]

    async def _go():
        async with env["async_session"]() as db:
            draft, _ = await env["mcp_approvals"].create_request(
                db,
                tenant_id=tenant_id,
                kind="content_calendar",
                target={},
                payload={"title": "E2E draft calendar", "text": "Draft text"},
                idempotency_key=f"e2e-draft-{uuid.uuid4().hex[:12]}",
                actor_kind="direct",
                actor_id=actor_id,
            )
            executable, _ = await env["mcp_approvals"].create_request(
                db,
                tenant_id=tenant_id,
                kind="report_generate",
                target={"channel_id": "e2e-channel"},
                payload={"month": "2026-12"},
                idempotency_key=f"e2e-exec-{uuid.uuid4().hex[:12]}",
                execution_kind="report_generate",
                actor_kind="direct",
                actor_id=actor_id,
            )
            return draft.id, executable.id

    return runtime["run"](_go())


def _mcp_job_exists(runtime: dict, tenant_id: str, request_id: str) -> bool:
    env = runtime["env"]
    from sqlalchemy import select

    async def _go():
        async with env["async_session"]() as db:
            row = (
                await db.execute(
                    select(env["Job"].id).where(
                        env["Job"].tenant_id == tenant_id,
                        env["Job"].idempotency_key == f"mcp-exec:{request_id}",
                    )
                )
            ).scalar_one_or_none()
            return row is not None

    return runtime["run"](_go())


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
        _log(f"login as {fixtures['user_email']} -> /dashboard")
        _login_web(
            page, web_url, fixtures["user_email"], fixtures["user_password"], r"/dashboard"
        )
        _dismiss_first_visit_tour(page)
        base = web_url.rstrip("/")
        _log("session established; checking authenticated API contracts")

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
            _log(f"API {path} -> 200")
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
            "/dashboard/channels/inbox",
            "/dashboard/reviews",
            "/dashboard/locations",
            "/dashboard/databank",
            "/dashboard/approvals",
            "/dashboard/billing",
            "/dashboard/plans",
            "/dashboard/team",
            "/dashboard/business-intake",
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
            _log(f"route {route} rendered cleanly")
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
        _log(f"login new user {fixtures['new_user_email']} -> /onboarding")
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
        _wait_for_react_hydration(page)

        # Multi-step onboarding: advance past the welcome step, then finish
        # via Skip so the app PATCHes onboarded=true and enters the dashboard.
        page.get_by_role("button", name="Let's go").click()
        page.get_by_role("button", name="Skip for now").wait_for(
            state="visible", timeout=15000
        )
        page.get_by_role("button", name="Skip for now").click()
        page.wait_for_url(re.compile(r"/dashboard"), timeout=30000)
        page.wait_for_load_state("networkidle")
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        me = _browser_fetch(page, "GET", "/api/v1/auth/me")
        if me.get("status") != 200 or not (me.get("data") or {}).get("onboarded"):
            raise AssertionError(f"Onboarding did not persist onboarded=true: {me}")
        _log("onboarding skipped; /auth/me.onboarded=true and dashboard rendered")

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
        _log("unauthenticated /dashboard redirected to /login with form rendered")

        # 2) Invalid credentials show a real inline error, not a silent failure.
        page.locator("#email").fill(fixtures["user_email"])
        page.locator("#password").fill("definitely-wrong-password-1")
        page.get_by_role("button", name="Sign in").click()
        error_locator = page.get_by_text("Invalid email or password", exact=True)
        error_locator.wait_for(state="visible", timeout=20000)
        _log("invalid login showed inline 'Invalid email or password'")

        # 3) Correct credentials log in and land on the dashboard.
        page.locator("#password").fill(fixtures["user_password"])
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(re.compile(r"/dashboard"), timeout=60000)
        page.wait_for_load_state("networkidle")
        sidebar = page.locator("#dashboard-sidebar")
        sidebar.wait_for(state="visible", timeout=30000)
        if "E2E" not in page.locator("body").inner_text():
            raise AssertionError("Seeded user name did not appear on the dashboard.")
        _log("valid login landed on /dashboard with sidebar and user name")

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
        _log("reload kept session on /dashboard")

        # 5) Sign out from the profile menu returns to /login.
        page.get_by_role("button", name="Account menu").click()
        sign_out = page.get_by_role("button", name=re.compile(r"Sign out", re.I))
        sign_out.wait_for(state="visible", timeout=15000)
        sign_out.click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        page.get_by_role("heading", name="Sign in").wait_for(state="visible", timeout=20000)
        _log("sign out returned to /login")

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
            _log(f"admin route {route} rendered cleanly")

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
        context.close()


def _check_auth_lifecycle(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Signup UI -> OTP verify -> forgot/reset password -> login with new password."""
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    otp_code = "424242"
    try:
        base = web_url.rstrip("/")
        _prepare_otp(runtime, fixtures["signup_email"], otp_code)
        _log(f"prepared Redis OTP for {fixtures['signup_email']} (email delivery suppressed)")

        page.goto(f"{base}/signup", wait_until="networkidle", timeout=60000)
        _wait_for_react_hydration(page)
        page.locator("#firstName").fill("Signup")
        page.locator("#lastName").fill("E2E")
        page.locator("#email").fill(fixtures["signup_email"])
        page.get_by_role("button", name="Continue", exact=True).click()
        page.locator("#password").wait_for(state="visible", timeout=15000)
        page.locator("#password").fill(fixtures["signup_password"])
        page.locator("#confirm").fill(fixtures["signup_password"])
        page.get_by_role("button", name="Continue", exact=True).click()
        page.get_by_role("button", name="Create account", exact=True).click()
        page.wait_for_url(re.compile(r"/verify-otp"), timeout=60000)
        page.get_by_role("heading", name="Check your email").wait_for(
            state="visible", timeout=20000
        )
        _log("signup submitted; verify-otp page rendered")
        page.locator("#otp-code").fill(otp_code)
        page.get_by_role("button", name="Verify email").click()
        page.wait_for_url(re.compile(r"/onboarding"), timeout=60000)
        page.get_by_role("heading", name="Welcome to Sayvors").wait_for(
            state="visible", timeout=30000
        )
        _log("OTP verified; user landed on /onboarding")

        # Forgot-password endpoint via the real UI, then install a known reset
        # token row and complete the reset UI with a new password.
        page.goto(f"{base}/forgot-password", wait_until="networkidle", timeout=60000)
        _wait_for_react_hydration(page)
        page.locator('input[type="email"]').fill(fixtures["signup_email"])
        with page.expect_response(
            lambda r: "/api/v1/auth/forgot-password" in r.url
        ) as forgot_info:
            page.get_by_role("button", name="Send Reset Link").click()
        if forgot_info.value.status != 200:
            raise AssertionError(
                f"forgot-password returned {forgot_info.value.status}"
            )
        _log(f"forgot-password UI -> HTTP {forgot_info.value.status}")
        raw_reset = _seed_reset_token(runtime, fixtures["signup_email"])
        _log("seeded password-reset token row")
        page.goto(
            f"{base}/reset-password?token={raw_reset}",
            wait_until="networkidle",
            timeout=60000,
        )
        _wait_for_react_hydration(page)
        password_inputs = page.locator('input[type="password"]')
        password_inputs.first.wait_for(state="visible", timeout=15000)
        password_inputs.nth(0).fill(fixtures["signup_new_password"])
        password_inputs.nth(1).fill(fixtures["signup_new_password"])
        page.get_by_role("button", name="Reset Password").click()
        page.get_by_text("Password reset successfully!").wait_for(
            state="visible", timeout=30000
        )
        _log("reset-password UI completed with success message")
        if errors:
            raise AssertionError(
                "Browser errors during signup/OTP/reset flow:\n"
                + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "auth-lifecycle-flow")
        raise
    finally:
        context.close()

    # Fresh context: the reset password is the one that now logs in.
    login_context = browser.new_context(viewport={"width": 1440, "height": 900})
    login_page = login_context.new_page()
    login_errors: list[str] = []
    _attach_error_collectors(
        login_page, login_errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED
    )
    try:
        _login_web(
            login_page,
            web_url,
            fixtures["signup_email"],
            fixtures["signup_new_password"],
            r"/onboarding",
        )
        login_page.get_by_role("heading", name="Welcome to Sayvors").wait_for(
            state="visible", timeout=30000
        )
        _log("fresh login with reset password succeeded")
        if login_errors:
            raise AssertionError(
                "Browser errors after password reset login:\n"
                + "\n".join(login_errors[:10])
            )
    except Exception:
        _save_failure_screenshot(login_page, artifacts_dir, "auth-reset-login")
        raise
    finally:
        login_context.close()


def _check_tenant_feature_mutations(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Onboarding/intake saves, billing request, team invite, MCP decisions, inbox send."""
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

        invite_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
            invite_ctx.close()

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
        context.close()


def _check_oauth_callbacks(browser, api_url: str, artifacts_dir: Path) -> None:
    """Channel OAuth callback endpoints reject bad/foreign state without leaking details."""
    context = browser.new_context()
    try:
        base = api_url.rstrip("/")
        cases = [
            ("/api/v1/channels/google/callback", "google_error=missing_code"),
            (
                "/api/v1/channels/google/callback?code=x&state=bad",
                "google_error=invalid_state",
            ),
            ("/api/v1/channels/google/callback?error=access_denied", "google_error=access_denied"),
            ("/api/v1/channels/x/callback", "x_error=missing_code"),
            (
                "/api/v1/channels/x/callback?code=x&state=bad",
                "x_error=invalid_state",
            ),
            (
                "/api/v1/meta/facebook/callback?code=x&state=bad",
                "meta_error=invalid_state",
            ),
            ("/api/v1/meta/bogus/callback", "meta_error=unknown_provider"),
            (
                "/api/v1/meta/facebook/callback?error=access_denied",
                "meta_error=access_denied",
            ),
        ]
        for path, expected_query in cases:
            response = context.request.get(f"{base}{path}", max_redirects=0)
            location = response.headers.get("location", "")
            if response.status not in (302, 303, 307, 308):
                raise AssertionError(
                    f"{path} returned {response.status}, expected redirect"
                )
            if expected_query not in location:
                raise AssertionError(
                    f"{path} redirect {location!r} missing {expected_query!r}"
                )
            if "Traceback" in location or "token_exchange" in location:
                raise AssertionError(f"{path} leaked raw error in redirect: {location}")
            _log(f"OAuth callback {path} -> {response.status} location={location}")
    except Exception:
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
        _log(f"saved failure screenshot: {path}")
    except Exception as exc:  # never mask the real failure
        print(f"[artifact] could not save screenshot: {exc}")
        _log(f"could not save failure screenshot: {exc}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    global _VERBOSE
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
        "--verbose",
        "-v",
        action="store_true",
        help="Also print step-by-step log lines to stdout (full run log is always written)",
    )
    parser.add_argument(
        "--artifacts-dir",
        default=os.environ.get("E2E_ARTIFACTS_DIR", str(SCRIPT_DIR / "artifacts")),
    )
    args = parser.parse_args()
    artifacts_dir = Path(args.artifacts_dir)
    if not artifacts_dir.is_absolute():
        artifacts_dir = REPO_ROOT / artifacts_dir
    _VERBOSE = args.verbose
    log_path = _open_run_log(artifacts_dir)

    started_admin = None
    admin_log_file = None
    env = None
    fixtures = None
    cleanup_ok = False
    runtime = None
    runtime_loop = None
    results: list[tuple[str, bool, str]] = []

    try:
        print(f"Run log: {log_path}")
        _log(f"local E2E run started; artifacts={artifacts_dir}")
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
        _log(
            f"config api={args.api_url} web={args.web_url} admin={args.admin_url} "
            f"env={env['settings'].ENVIRONMENT} db_host={urlsplit(env['settings'].DATABASE_URL).hostname}"
        )

        # Dedicated background event loop for DB/Redis helpers so they can run
        # while Playwright's sync API owns its own loop in the main thread.
        runtime_loop = _AsyncRuntime()
        runtime = {"env": env, "run": runtime_loop.run}
        run_id = uuid.uuid4().hex[:10]
        fixtures = runtime["run"](_seed_fixtures(env, run_id))
        print(f"Created temporary user {fixtures['user_email']} and admin {fixtures['admin_username']}")
        _log(
            f"seeded fixtures run_id={run_id} user={fixtures['user_email']} "
            f"admin={fixtures['admin_username']}"
        )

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
        else:
            _log(f"reusing existing admin server at {args.admin_url}")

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
                    "auth-lifecycle-flow",
                    lambda: _check_auth_lifecycle(
                        browser, args.web_url, runtime, fixtures, artifacts_dir
                    ),
                ),
                (
                    "tenant-feature-mutations",
                    lambda: _check_tenant_feature_mutations(
                        browser, args.web_url, runtime, fixtures, artifacts_dir
                    ),
                ),
                (
                    "oauth-callbacks",
                    lambda: _check_oauth_callbacks(
                        browser, args.api_url, artifacts_dir
                    ),
                ),
                (
                    "admin-console-flow",
                    lambda: _check_admin_login_flow(browser, args.admin_url, fixtures, artifacts_dir),
                ),
            ]
            for name, fn in checks:
                started = time.time()
                _log(f"START {name}")
                try:
                    fn()
                    elapsed = time.time() - started
                    results.append((name, True, f"{elapsed:.1f}s"))
                    print(f"[PASS] {name} ({elapsed:.1f}s)")
                    _log(f"PASS {name} ({elapsed:.1f}s)")
                except Exception as exc:  # noqa: BLE001 - report every check result
                    elapsed = time.time() - started
                    results.append((name, False, f"{elapsed:.1f}s: {exc}"))
                    print(f"[FAIL] {name} ({elapsed:.1f}s): {exc}")
                    _log(
                        f"FAIL {name} ({elapsed:.1f}s): {exc}\n"
                        + traceback.format_exc()
                    )
            browser.close()

        cleanup_ok = True
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] {exc}", file=sys.stderr)
        _log(f"ERROR setup: {exc}\n" + traceback.format_exc())
        results.append(("setup", False, str(exc)))
    finally:
        if env is not None and fixtures is not None:
            try:
                assert runtime is not None and runtime_loop is not None
                runtime_loop.run(_cleanup_fixtures(env, fixtures))
                runtime_loop.run(env["engine"].dispose())
                print("Removed temporary E2E fixtures.")
                _log("removed temporary DB/Redis fixtures and disposed engine")
                cleanup_ok = True
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] Fixture cleanup failed: {exc}", file=sys.stderr)
                _log(f"fixture cleanup failed: {exc}\n" + traceback.format_exc())
        if runtime_loop is not None:
            try:
                runtime_loop.stop()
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
            _log("stopped temporary admin dev server")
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
    _log(
        "summary: "
        + ", ".join(f"{'PASS' if ok else 'FAIL'} {name} ({detail})" for name, ok, detail in results)
    )
    _close_run_log()
    print(f"Log:   {log_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
