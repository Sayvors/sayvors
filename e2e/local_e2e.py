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
  3. Authenticated API contracts (auth, channels, billing, team, onboarding,
     MCP owner surfaces) + route smoke across tenant surfaces.
  4. New-user onboarding UI completion (onboarded=true persisted).
  5. Signup UI -> OTP verify -> forgot/reset password -> login with new password.
  6. Tenant feature mutations: onboarding checklist + business intake saves,
     billing request create/dedupe/list, MCP draft + executable approval
     (queues durable job), team invite preview/accept UI, inbox send failure
     path + thread history.
  7. MCP OAuth 2.1 through the real consent UI: PKCE token exchange, real
     read-tool data, scope denial without side effects, refresh rotation and
     connection revoke; plus PAT create/list/use/revoke.
  8. Inbox thread state: read/pin/archive/category verified in the database,
     then a destructive delete that must remove every message and thread row.
  9. Review management: seeded reviews through the real list/filters/UI,
     pending-approval replies that must never be marked posted without Google
     access, autoreply settings round-trip and a persisted skip.
 10. Channel OAuth callback safety redirects (Google/Meta/X).
 11. Admin overview + admin route smoke across platform/money/operations.

Fixtures are created in the local development database and removed in a
finally block. The runner refuses to run against a non-development/test
environment or a non-local database host.

Every run also writes a machine-readable summary next to the log:
    e2e/artifacts/local-e2e-<UTC>.results.json

Check selection:
    --list               print the check names and exit
    --only a,b           run only these checks
    --skip c             run everything except these checks

Watching the browser:
    --headed             launch a visible Chromium window
    --headed --slow-mo 300   slow every action down so you can follow it
    PWDEBUG=1 (with --headed) Playwright Inspector: step through actions
    --trace              record a Playwright trace per context
                         (inspect with: playwright show-trace <file>.zip)
    --video              record browser video per context
    Failure screenshots are saved to e2e/artifacts/ automatically.

Logging:
    Every run writes a timestamped step-by-step log to
    e2e/artifacts/local-e2e-<UTC>.log (including the admin dev server log path,
    each check/route step, and full tracebacks on failure). The terminal always
    shows a [RUN ] line per check plus a 15s heartbeat while it runs; pass
    --verbose (-v) to also echo the step lines to stdout. The local API/web
    server logs stay in whatever terminals started them; the runner only
    controls the admin dev server log.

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

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
API_DIR = REPO_ROOT / "services" / "api"
ADMIN_DIR = REPO_ROOT / "apps" / "admin"

# Check registry (also used by --list). Keep in sync with the checks built
# in main().
CHECK_HELP = {
    "api-readyz": "API /readyz + public MCP/OAuth discovery + docs + unauth MCP 401",
    "web-auth-flow": "dashboard redirect, invalid login, login, reload, sign out",
    "web-feature-surfaces": "authenticated API contracts + tenant route smoke",
    "web-onboarding-flow": "new-user onboarding completion (onboarded=true)",
    "auth-lifecycle-flow": "signup -> OTP -> forgot/reset password -> login",
    "tenant-feature-mutations": "onboarding, intake, billing, MCP approvals, invite, inbox",
    "mcp-oauth-flow": "MCP OAuth consent UI -> PKCE tokens -> real tool calls -> revoke",
    "mcp-pat-tokens": "MCP personal token create/list/use/revoke (raw value never re-listed)",
    "inbox-thread-actions": "thread read/pin/archive/category persist; delete removes rows",
    "reviews-management": "review list/filters/UI, pending replies, no fabricated approval",
    "review-requests": "campaign -> review request -> public click -> failed/retry/cancel",
    "account-export": "GDPR export returns real tenant data and no secrets",
    "account-settings": "prefs/sessions/notifications round-trip + 30-day deletion cancel",
    "posts-drafts": "post draft lifecycle + the exact create path the UI uses",
    "databank-upload": "databank create/upload/process/search/UI/delete",
    "team-role-crud": "owner role CRUD + owner-only endpoints refused to a member",
    "inbox-ws-realtime": "one-time WS ticket -> published inbox event reaches the browser",
    "tenant-isolation": "a second tenant's rows are unreachable and never leak",
    "validation-contract": "invalid payloads are rejected with 422, never 500",
    "web-forms": "real form interaction: role builder validates and persists",
    "oauth-callbacks": "Google/Meta/X OAuth callback safety redirects",
    "admin-console-flow": "admin login, overview and route smoke",
}

# Tenant surfaces rendered in the authenticated shell.
WEB_ROUTES = (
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
    "/dashboard/ai-visibility",
    "/dashboard/guard",
    "/dashboard/local-rank",
    "/dashboard/benchmark",
    "/dashboard/posts",
    "/dashboard/customers",
    "/dashboard/leads",
    "/dashboard/tickets",
    "/dashboard/issues",
    "/dashboard/growth",
    "/dashboard/insights",
)

# Authenticated API contracts checked through the browser's cookie jar.
API_CONTRACT_PATHS = (
    "/api/v1/auth/me",
    "/api/v1/channels?limit=100",
    "/api/v1/billing/budget",
    "/api/v1/billing/entitlements",
    "/api/v1/billing/plans",
    "/api/v1/billing/ledger",
    "/api/v1/team/context",
    "/api/v1/team/permissions",
    "/api/v1/onboarding",
    "/api/v1/mcp/access",
    "/api/v1/mcp/tokens",
    "/api/v1/mcp/settings",
    "/api/v1/mcp/scope-options",
    "/api/v1/mcp/oauth/connections",
    "/api/v1/mcp/approvals/pending-count",
    "/api/v1/notifications/unread-count",
)

# Admin console routes rendered after login.
ADMIN_ROUTES = (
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
    "/config-health",
    "/requests",
    "/retention",
    "/billing",
)

_LOG_PATH: Path | None = None
_LOG_HANDLE = None
_VERBOSE = False
# Optional debugging artifacts (--trace / --video).
_TRACE_DIR: Path | None = None
_VIDEO_DIR: Path | None = None
_CONTEXT_SEQ = 0
_CURRENT_CHECK = "check"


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
        from app.modules.analytics.models import (
            ReviewCampaign,
            ReviewInsight,
            ReviewRequest,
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
        from app.modules.channels.models import (
            AutoReplyConfig,
            Channel,
            ChannelMessage,
            ChannelThread,
            ReviewReply,
        )
        from app.modules.email.models import EmailOutbox
        from app.modules.jobs.models import Job
        from app.modules.mcp_server import approvals as mcp_approvals
        from app.modules.mcp_server.models import (
            McpApprovalEvent,
            McpApprovalRequest,
            McpOAuthAccessToken,
            McpOAuthClient,
            McpOAuthCode,
            McpOAuthConnection,
            McpToken,
            McpToolCall,
        )
        from app.modules.posts.models import LocationPost
        from app.modules.profile.models import TenantIntakeAnswer
        from app.modules.rag.models import (
            Databank,
            DocumentChunk,
            IngestJob,
        )
        from app.modules.rag.models import Document as RagDocument
        from app.modules.redis.client import get_redis
        from app.modules.team.models import TeamMember, TeamMemberChannel, TeamRole
        from app.modules.tickets.models import Ticket
        from app.modules.users.models import AccountDeletionRequest, User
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
        "AccountDeletionRequest": AccountDeletionRequest,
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
        "LocationPost": LocationPost,
        "Databank": Databank,
        "RagDocument": RagDocument,
        "DocumentChunk": DocumentChunk,
        "IngestJob": IngestJob,
        "AutoReplyConfig": AutoReplyConfig,
        "Channel": Channel,
        "ChannelMessage": ChannelMessage,
        "ChannelThread": ChannelThread,
        "ReviewInsight": ReviewInsight,
        "ReviewReply": ReviewReply,
        "ReviewCampaign": ReviewCampaign,
        "ReviewRequest": ReviewRequest,
        "EmailOutbox": EmailOutbox,
        "Job": Job,
        "McpApprovalEvent": McpApprovalEvent,
        "McpApprovalRequest": McpApprovalRequest,
        "McpOAuthAccessToken": McpOAuthAccessToken,
        "McpOAuthClient": McpOAuthClient,
        "McpOAuthCode": McpOAuthCode,
        "McpOAuthConnection": McpOAuthConnection,
        "McpToken": McpToken,
        "McpToolCall": McpToolCall,
        "Ticket": Ticket,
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
    google_channel_id = str(uuid.uuid4())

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
        # A Google branch makes location-scoped MCP tools return real rows.
        google_channel = env["Channel"](
            id=google_channel_id,
            user_id=user.id if getattr(user, "id", None) else "",
            platform="google_reviews",
            platform_user_id="e2e-google-1",
            listing_key="e2e-listing-1",
            display_name="E2E Google Location",
            status="active",
        )
        db.add(user)
        db.add(new_user)
        await db.flush()  # assign ids before the trial ledger/subscription rows
        inbox_channel.user_id = user.id
        google_channel.user_id = user.id
        await env["grant_trial_credit"](user, db)
        await env["grant_trial_credit"](new_user, db)
        db.add(operator)
        db.add(inbox_channel)
        db.add(google_channel)
        # Flush the parent rows first: the review fixtures have a database FK
        # to channels but no ORM relationship, so insert order is not inferred.
        await db.flush()

        # Review fixtures: one positive review already replied to, one
        # negative review with a pending-approval draft. The E2E asserts the
        # API/UI return these real rows and that approval never fabricates a
        # "posted" state without Google access.
        positive_review = env["ReviewInsight"](
            user_id=user.id,
            channel_id=google_channel_id,
            review_id="e2e-review-positive",
            rating=5,
            review_text="E2E great service",
            reviewer_name="E2E Reviewer One",
            sentiment="positive",
            sentiment_score=0.9,
            enrichment_status="done",
            replied=True,
        )
        negative_review = env["ReviewInsight"](
            user_id=user.id,
            channel_id=google_channel_id,
            review_id="e2e-review-negative",
            rating=2,
            review_text="E2E slow service",
            reviewer_name="E2E Reviewer Two",
            sentiment="negative",
            sentiment_score=-0.6,
            enrichment_status="done",
            replied=False,
        )
        db.add_all([positive_review, negative_review])
        await db.flush()
        pending_reply = env["ReviewReply"](
            channel_id=google_channel_id,
            review_id=negative_review.review_id,
            rating=2,
            review_text=negative_review.review_text,
            reviewer_name=negative_review.reviewer_name,
            reply_text="E2E pending reply",
            status="pending_approval",
        )
        posted_reply = env["ReviewReply"](
            channel_id=google_channel_id,
            review_id=positive_review.review_id,
            rating=5,
            review_text=positive_review.review_text,
            reviewer_name=positive_review.reviewer_name,
            reply_text="E2E posted reply",
            status="posted",
        )
        db.add_all([pending_reply, posted_reply])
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
            "google_channel_id": google_channel_id,
            "positive_insight_id": positive_review.id,
            "negative_insight_id": negative_review.id,
            "pending_reply_id": pending_reply.id,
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
    McpOAuthAccessToken = env["McpOAuthAccessToken"]
    McpOAuthClient = env["McpOAuthClient"]
    McpOAuthCode = env["McpOAuthCode"]
    McpOAuthConnection = env["McpOAuthConnection"]
    McpToken = env["McpToken"]
    McpToolCall = env["McpToolCall"]
    AutoReplyConfig = env["AutoReplyConfig"]
    ReviewInsight = env["ReviewInsight"]
    ReviewReply = env["ReviewReply"]
    ReviewCampaign = env["ReviewCampaign"]
    ReviewRequest = env["ReviewRequest"]
    AccountDeletionRequest = env["AccountDeletionRequest"]
    LocationPost = env["LocationPost"]
    Databank = env["Databank"]
    RagDocument = env["RagDocument"]
    DocumentChunk = env["DocumentChunk"]
    IngestJob = env["IngestJob"]
    TeamMember = env["TeamMember"]
    TeamMemberChannel = env["TeamMemberChannel"]
    TeamRole = env["TeamRole"]
    Ticket = env["Ticket"]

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
        await db.execute(delete(Ticket).where(Ticket.tenant_id.in_(user_ids)))
        await db.execute(
            delete(McpToolCall).where(McpToolCall.tenant_id.in_(user_ids))
        )
        await db.execute(
            delete(McpOAuthAccessToken).where(
                McpOAuthAccessToken.tenant_id.in_(user_ids)
            )
        )
        await db.execute(
            delete(McpOAuthConnection).where(
                McpOAuthConnection.tenant_id.in_(user_ids)
            )
        )
        await db.execute(
            delete(McpOAuthCode).where(McpOAuthCode.tenant_id.in_(user_ids))
        )
        await db.execute(delete(McpToken).where(McpToken.tenant_id.in_(user_ids)))
        for client_id in fixtures.get("oauth_client_ids") or []:
            await db.execute(
                delete(McpOAuthClient).where(McpOAuthClient.client_id == client_id)
            )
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
        for uid in user_ids:
            await db.execute(
                delete(ReviewRequest).where(ReviewRequest.user_id == uid)
            )
            await db.execute(
                delete(ReviewCampaign).where(ReviewCampaign.tenant_id == uid)
            )
        if channel_ids:
            await db.execute(
                delete(ReviewReply).where(ReviewReply.channel_id.in_(channel_ids))
            )
            await db.execute(
                delete(ReviewInsight).where(ReviewInsight.channel_id.in_(channel_ids))
            )
            await db.execute(
                delete(AutoReplyConfig).where(
                    AutoReplyConfig.channel_id.in_(channel_ids)
                )
            )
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
            await db.execute(
                delete(AccountDeletionRequest).where(
                    AccountDeletionRequest.tenant_id == uid
                )
            )
            await db.execute(delete(LocationPost).where(LocationPost.user_id == uid))
            await db.execute(delete(IngestJob).where(IngestJob.user_id == uid))
            bank_ids = list(
                (
                    await db.execute(
                        select(Databank.id).where(Databank.user_id == uid)
                    )
                ).scalars().all()
            )
            if bank_ids:
                await db.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.databank_id.in_(bank_ids)
                    )
                )
                await db.execute(
                    delete(RagDocument).where(RagDocument.databank_id.in_(bank_ids))
                )
                await db.execute(delete(Databank).where(Databank.id.in_(bank_ids)))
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
        operator_ids = fixtures.get("operator_ids") or [fixtures["admin_id"]]
        await db.execute(
            delete(PlatformOperator).where(PlatformOperator.id.in_(operator_ids))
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


def _http_json(
    method: str,
    url: str,
    *,
    body: dict | None = None,
    form: dict | None = None,
    token: str | None = None,
    extra_headers: dict | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict, str]:
    """JSON/form HTTP call that returns error responses instead of raising.

    Machine endpoints (MCP, OAuth) answer JSON; the MCP transport may wrap it
    in SSE framing, which ``_parse_mcp_body`` handles. ``extra_headers`` is
    for requests that must carry the browser session's Cookie/CSRF pair.
    """
    headers = {"Accept": "application/json, text/event-stream"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read().decode("utf-8", "replace")


def _parse_iso(value: str) -> datetime:
    """Parse an API ISO timestamp; naive values are UTC."""
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _session_cookie_header(context) -> str:
    """The browser context's cookies as a Cookie header (includes httpOnly)."""
    return "; ".join(f"{c['name']}={c['value']}" for c in context.cookies())


def _session_csrf(context) -> str:
    return next(
        (c["value"] for c in context.cookies() if c["name"] == "csrf_token"), ""
    )


def _pkce_pair() -> tuple[str, str]:
    """A fresh PKCE verifier (43-128 chars) and its S256 challenge."""
    verifier = f"e2e-{uuid.uuid4().hex}{uuid.uuid4().hex}"
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


def _parse_mcp_body(content_type: str, raw: str) -> dict | None:
    """Parse a JSON-RPC body, tolerating the MCP SSE transport framing."""
    try:
        if "text/event-stream" in (content_type or "").lower():
            payloads = [
                line[5:].strip()
                for line in raw.splitlines()
                if line.startswith("data:")
            ]
            return json.loads(payloads[-1]) if payloads else None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        return None


def _mcp_initialize_params() -> dict:
    """Spec-compliant initialize params for the installed MCP SDK.

    The SDK rejects an empty params object, so read its current protocol
    version instead of hardcoding one that ages badly.
    """
    try:
        from mcp import types

        version = types.LATEST_PROTOCOL_VERSION
    except Exception:
        version = "2026-07-28"
    return {
        "protocolVersion": version,
        "capabilities": {},
        "clientInfo": {"name": "sayvors-local-e2e", "version": "1.0"},
    }


def _mcp_rpc(
    base: str,
    token: str,
    method: str,
    params: dict | None = None,
    *,
    req_id: int = 1,
) -> tuple[int, dict, dict | None, str]:
    """One JSON-RPC call to the MCP endpoint: (status, headers, parsed, raw)."""
    if method == "initialize" and params is None:
        params = _mcp_initialize_params()
    status, headers, raw = _http_json(
        "POST",
        f"{base.rstrip('/')}/api/v1/mcp",
        body={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        },
        token=token,
    )
    return status, headers, _parse_mcp_body(headers.get("content-type", ""), raw), raw


def _tool_text(rpc: dict | None) -> str:
    """The text content of a successful MCP tool result, or a clear failure."""
    if rpc is None:
        raise AssertionError("MCP returned an empty body")
    if rpc.get("error"):
        raise AssertionError(f"MCP JSON-RPC error: {rpc['error']}")
    result = rpc.get("result") or {}
    if result.get("isError"):
        raise AssertionError(f"MCP tool returned isError: {result}")
    return "\n".join(
        item.get("text", "")
        for item in result.get("content") or []
        if isinstance(item, dict)
    )


async def _create_foreign_tenant(
    env: dict, foreign_email: str, password: str
) -> dict:
    """A second workspace with real rows, to prove tenant A cannot touch B."""
    from app.modules.tickets import service as tickets_service

    async with env["async_session"]() as db:
        user = env["User"](
            first_name="Foreign",
            last_name="Tenant",
            email=foreign_email,
            password_hash=env["hash_password"](password),
            email_verified=True,
            onboarded=True,
            newsletter=False,
        )
        db.add(user)
        await db.flush()
        channel = env["Channel"](
            id=str(uuid.uuid4()),
            user_id=user.id,
            platform="google_reviews",
            platform_user_id="foreign-google-1",
            listing_key="foreign-listing-1",
            display_name="FOREIGN SECRET LOCATION",
            status="active",
        )
        db.add(channel)
        await db.flush()
        post = env["LocationPost"](
            id=str(uuid.uuid4()),
            user_id=user.id,
            listing_id=channel.id,
            title="FOREIGN SECRET POST",
            description="must never cross tenants",
            status="draft",
        )
        bank = env["Databank"](
            id=str(uuid.uuid4()),
            user_id=user.id,
            name="FOREIGN SECRET BANK",
        )
        db.add_all([post, bank])
        ticket = await tickets_service.open_ticket(
            db,
            user.id,
            source="manual",
            source_ref="foreign-1",
            subject="FOREIGN SECRET TICKET",
            body="must never cross tenants",
        )
        await db.commit()
        return {
            "user_id": user.id,
            "channel_id": channel.id,
            "post_id": post.id,
            "databank_id": bank.id,
            "ticket_id": ticket.id,
        }


async def _post_exists(env: dict, post_id: str) -> bool:
    LocationPost = env["LocationPost"]
    async with env["async_session"]() as db:
        return await db.get(LocationPost, post_id) is not None


async def _publish_inbox_event(env: dict, tenant_id: str, event: dict) -> None:
    """Publish through the app's own inbox fan-out (same path as real events)."""
    from app.modules.channels.realtime import publish_inbox_event

    await publish_inbox_event(tenant_id, event)


async def _count_tickets(env: dict, tenant_id: str) -> int:
    from sqlalchemy import func, select

    Ticket = env["Ticket"]
    async with env["async_session"]() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Ticket)
                    .where(Ticket.tenant_id == tenant_id)
                )
            ).scalar_one()
        )


async def _inbox_thread_state(
    env: dict, channel_id: str, contact_phone: str
) -> dict | None:
    """Persisted thread flags for one contact, or None if deleted."""
    from sqlalchemy import select

    from app.modules.channels.service import hash_contact_phone

    ChannelThread = env["ChannelThread"]
    async with env["async_session"]() as db:
        row = (
            await db.execute(
                select(ChannelThread).where(
                    ChannelThread.channel_id == channel_id,
                    ChannelThread.contact_phone_hash
                    == hash_contact_phone(contact_phone),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return {
            "pinned_at": row.pinned_at,
            "archived_at": row.archived_at,
            "unread_count": row.unread_count,
        }


async def _inbox_message_categories(
    env: dict, channel_id: str, contact_phone: str
) -> list[str | None]:
    from sqlalchemy import select

    from app.modules.channels.service import hash_contact_phone

    ChannelMessage = env["ChannelMessage"]
    async with env["async_session"]() as db:
        return list(
            (
                await db.execute(
                    select(ChannelMessage.category).where(
                        ChannelMessage.channel_id == channel_id,
                        ChannelMessage.contact_phone_hash
                        == hash_contact_phone(contact_phone),
                    )
                )
            ).scalars().all()
        )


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


def _split_names(raw: str) -> set[str]:
    return {part.strip() for part in raw.split(",") if part.strip()}


def _filter_checks(
    checks: list[tuple[str, Callable[[], None]]], only: str, skip: str
) -> list[tuple[str, Callable[[], None]]]:
    """Apply --only/--skip, rejecting names that do not exist."""
    known = {name for name, _ in checks}
    requested = _split_names(only) | _split_names(skip)
    unknown = requested - known
    if unknown:
        raise FixtureError(
            f"Unknown check name(s): {', '.join(sorted(unknown))}. "
            f"Known: {', '.join(name for name, _ in checks)}"
        )
    only_names = _split_names(only)
    skip_names = _split_names(skip)
    selected = checks
    if only_names:
        selected = [(name, fn) for name, fn in selected if name in only_names]
    if skip_names:
        selected = [(name, fn) for name, fn in selected if name not in skip_names]
    if not selected:
        raise FixtureError("No checks selected; nothing to run.")
    return selected


HEARTBEAT_SECONDS = 15.0


def _new_context(browser, **kwargs):
    """browser.new_context with optional video/trace artifacts."""
    if _VIDEO_DIR is not None:
        kwargs.setdefault("record_video_dir", str(_VIDEO_DIR))
    context = browser.new_context(**kwargs)
    if _TRACE_DIR is not None:
        context.tracing.start(screenshots=True, snapshots=True)
    return context


def _close_context(context) -> None:
    """Save the trace (when enabled) before closing a browser context."""
    global _CONTEXT_SEQ
    if _TRACE_DIR is not None:
        _CONTEXT_SEQ += 1
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        path = _TRACE_DIR / f"{stamp}-{_CONTEXT_SEQ:02d}-{_CURRENT_CHECK}.zip"
        try:
            context.tracing.stop(path=str(path))
            print(f"[artifact] trace: {path}")
            _log(f"saved trace: {path}")
        except Exception as exc:  # noqa: BLE001 - never mask the check result
            print(f"[artifact] could not save trace: {exc}")
    context.close()


def _run_with_progress(name: str, fn: Callable[[], None]) -> None:
    """Run one check while showing that it is alive.

    Browser checks can take minutes; printing a heartbeat makes it obvious
    that the run is progressing rather than hung. Step-level detail still
    goes to the run log (and to stdout with --verbose).
    """
    started = time.time()
    print(f"[RUN ] {name} ...", flush=True)
    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            elapsed = time.time() - started
            print(f"[....] {name} still running ({elapsed:.0f}s)", flush=True)

    thread = threading.Thread(target=_beat, name=f"e2e-heartbeat-{name}", daemon=True)
    thread.start()
    try:
        fn()
    finally:
        stop.set()
        thread.join(timeout=2)


def _write_results_artifact(
    results: list[tuple[str, bool, str]], log_path: Path
) -> Path:
    """Write the machine-readable summary next to the run log."""
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "log": str(log_path),
        "passed": sum(1 for _, ok, _ in results if ok),
        "failed": sum(1 for _, ok, _ in results if not ok),
        "checks": [
            {"name": name, "ok": ok, "detail": detail}
            for name, ok, detail in results
        ],
    }
    out_path = log_path.with_suffix(".results.json")
    out_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return out_path


# ---------------------------------------------------------------------------
# Playwright checks
# ---------------------------------------------------------------------------

# Next.js/React development-only RSC timing bug: when a server component's
# render aborts (redirect()/notFound()) during a soft navigation, React calls
# performance.measure() with a negative end timestamp and Chromium throws.
# Production builds are unaffected; there is nothing to fix in this repo.
# https://github.com/vercel/next.js/issues/99032
KNOWN_DEV_PAGE_ERRORS = (
    "Failed to execute 'measure' on 'Performance'",
)


def _attach_error_collectors(page, errors: list[str], allowed_console: list[str]) -> None:
    def _page_error(exc):
        text = str(exc)
        if any(token in text for token in KNOWN_DEV_PAGE_ERRORS):
            return
        errors.append(f"pageerror: {text}")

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
        ("/llms.txt", 200),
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


# The admin app talks to the API on localhost; admin cookies are host-scoped,
# so a request to 127.0.0.1 would not carry the admin session cookie.
ADMIN_API_URL = os.environ.get("E2E_ADMIN_API_URL", "http://localhost:8000")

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
        # Generous: the Next dev server can spend a while compiling a page
        # on first visit. A slow compile is not an app failure.
        timeout=60000,
    )


def _login_web(page, web_url: str, email: str, password: str, expected_url: str) -> None:
    # domcontentloaded + explicit form waits: "networkidle" is flaky against
    # a dev server that keeps compiling/polling in the background.
    page.goto(
        f"{web_url.rstrip('/')}/login",
        wait_until="domcontentloaded",
        timeout=60000,
    )
    page.locator("#email").wait_for(state="visible", timeout=60000)
    _wait_for_react_hydration(page)
    page.locator("#email").fill(email)
    page.locator("#password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    # A cold dev-server compile of the dashboard can take a while.
    page.wait_for_url(re.compile(expected_url), timeout=120000)
    page.wait_for_load_state("domcontentloaded")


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


def _browser_upload(page, path: str, filename: str, content: str) -> dict:
    """Multipart file upload from a logged-in page (real cookies + CSRF)."""
    return page.evaluate(
        """async ({path, filename, content}) => {
            const parseCsrf = () => {
                const parts = document.cookie.split(';')
                    .map((c) => c.trim())
                    .filter((c) => c.startsWith('csrf_token='));
                if (!parts.length) return '';
                return decodeURIComponent(parts[parts.length - 1].slice('csrf_token='.length));
            };
            const fd = new FormData();
            fd.append('file', new File([content], filename, {type: 'text/plain'}));
            let res;
            try {
                res = await fetch(path, {
                    method: 'POST',
                    credentials: 'include',
                    headers: {'X-CSRF-Token': parseCsrf()},
                    body: fd,
                });
            } catch (err) {
                return {status: 0, data: null, error: String(err)};
            }
            let data = null;
            try { data = await res.json(); } catch (_) {}
            return {status: res.status, data};
        }""",
        {"path": path, "filename": filename, "content": content},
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
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    server_errors: list[str] = []
    bad_responses: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    page.on(
        "response",
        lambda r: server_errors.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 500
        else None,
    )
    # 401s are the pre-login bootstrap noise; anything else >=400 is a
    # diagnostic for the final failure message.
    page.on(
        "response",
        lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 400 and r.status != 401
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
        api_paths = list(API_CONTRACT_PATHS)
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
        for route in WEB_ROUTES:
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
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "web-feature-surfaces")
        raise
    finally:
        _close_context(context)


def _check_web_onboarding_flow(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """A newly verified, not-yet-onboarded user lands in the onboarding flow."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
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
        _close_context(context)


def _check_web_auth_flow(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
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
        _close_context(context)


def _check_admin_login_flow(
    browser,
    admin_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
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

        for route in ADMIN_ROUTES:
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

        # Operator CRUD through the admin API, then the audit trail it must
        # leave. context.request shares the admin session's cookies.
        api = ADMIN_API_URL.rstrip("/")
        headers = {"X-Requested-With": "XMLHttpRequest"}
        op_username = f"e2e_op_{uuid.uuid4().hex[:8]}"
        op_password = f"E2e!Op-{uuid.uuid4().hex[:8]}-1"
        created = context.request.post(
            f"{api}/api/v1/admin/operators",
            data={"username": op_username, "password": op_password, "role": "operator"},
            headers=headers,
        )
        if created.status != 201:
            raise AssertionError(
                f"Admin operator create failed: {created.status} {created.text()[:300]}"
            )
        op = created.json()
        fixtures.setdefault("operator_ids", []).append(op["id"])
        duplicate = context.request.post(
            f"{api}/api/v1/admin/operators",
            data={"username": op_username, "password": op_password, "role": "operator"},
            headers=headers,
        )
        if duplicate.status != 409:
            raise AssertionError(
                f"Duplicate operator was not rejected: {duplicate.status}"
            )
        updated = context.request.patch(
            f"{api}/api/v1/admin/operators/{op['id']}",
            data={"is_active": False},
            headers=headers,
        )
        if updated.status != 200 or updated.json().get("is_active") is not False:
            raise AssertionError(
                f"Operator update failed: {updated.status} {updated.text()[:300]}"
            )
        operators = context.request.get(
            f"{api}/api/v1/admin/operators", headers=headers
        )
        if not any(r.get("username") == op_username for r in operators.json()):
            raise AssertionError("Created operator is missing from the list")
        # The audit API exposes action/path/operator, not the free-text detail,
        # so tie the rows to this run by timestamp instead of by the new
        # operator's name.
        since = datetime.now(timezone.utc) - timedelta(seconds=10)
        audit = context.request.get(
            f"{api}/api/v1/admin/audit-log?q=operator.&limit=100", headers=headers
        )
        actions = {
            row.get("action")
            for row in audit.json()
            if row.get("action") in ("operator.create", "operator.update")
            and _parse_iso(row.get("created_at") or "") >= since
        }
        if not {"operator.create", "operator.update"} <= actions:
            raise AssertionError(f"Audit log is missing operator actions: {actions}")
        _log(f"admin operator CRUD + audit log verified ({op_username})")

        # The UI must show the same state as the API.
        page.goto(f"{admin_url.rstrip('/')}/operators", wait_until="networkidle", timeout=120000)
        page.get_by_role("button", name="Sign out").wait_for(state="visible", timeout=30000)
        if op_username not in page.locator("body").inner_text():
            raise AssertionError("Operators page does not show the created operator")
        page.goto(f"{admin_url.rstrip('/')}/audit-log", wait_until="networkidle", timeout=120000)
        page.get_by_role("button", name="Sign out").wait_for(state="visible", timeout=30000)
        if "operator.create" not in page.locator("body").inner_text():
            raise AssertionError("Audit-log page does not show operator.create")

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
        _close_context(context)


def _check_auth_lifecycle(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Signup UI -> OTP verify -> forgot/reset password -> login with new password."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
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
        _close_context(context)

    # Fresh context: the reset password is the one that now logs in.
    login_context = _new_context(browser, viewport={"width": 1440, "height": 900})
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
        _close_context(login_context)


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


MCP_E2E_CLIENT_NAME = "E2E MCP Client"
MCP_E2E_REDIRECT = "http://localhost:9999/callback"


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
        page.goto(f"{web}/dashboard", wait_until="networkidle", timeout=60000)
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
        _log(f"created PAT {token_id} ({data.get('prefix')}…)")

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


async def _review_reply_status(env: dict, reply_id: str) -> str | None:
    ReviewReply = env["ReviewReply"]
    async with env["async_session"]() as db:
        row = await db.get(ReviewReply, reply_id)
        return row.status if row is not None else None


async def _review_flags(env: dict, insight_id: str) -> dict:
    ReviewInsight = env["ReviewInsight"]
    async with env["async_session"]() as db:
        row = await db.get(ReviewInsight, insight_id)
        if row is None:
            return {}
        return {"skipped": row.skipped, "replied": row.replied}


def _check_reviews_management(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Review list/filters, pending replies and the no-fabrication invariant.

    Seeded reviews must come back from the real list/filter endpoints and
    render in the UI. Approving a reply with no Google access must be refused
    (401/503) and leave the row pending - never mark it posted. The autoreply
    settings round-trip and a skip mutation are verified in the database.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    channel_id = fixtures["google_channel_id"]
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

        # 1) The list returns the seeded rows, and filters actually filter.
        listing = _browser_fetch(
            page, "GET", "/api/v1/analytics/reviews/insights?limit=200"
        )
        items = (listing.get("data") or {}).get("items") or []
        names = {item.get("reviewer_name") for item in items}
        if listing["status"] != 200 or not {
            "E2E Reviewer One",
            "E2E Reviewer Two",
        } <= names:
            raise AssertionError(f"Seeded reviews missing from the list: {listing}")
        for label, query, predicate in (
            (
                "rating",
                "&rating=2",
                lambda item: item.get("rating") == 2,
            ),
            (
                "sentiment",
                "&sentiment=negative",
                lambda item: item.get("sentiment") == "negative",
            ),
            (
                "search",
                "&search=E2E%20Reviewer%20Two",
                lambda item: item.get("reviewer_name") == "E2E Reviewer Two",
            ),
        ):
            filtered = _browser_fetch(
                page,
                "GET",
                f"/api/v1/analytics/reviews/insights?limit=200{query}",
            )
            rows = (filtered.get("data") or {}).get("items") or []
            if filtered["status"] != 200 or not rows or not all(
                predicate(row) for row in rows
            ):
                raise AssertionError(f"Review {label} filter is wrong: {filtered}")
        _log("review list + rating/sentiment/search filters verified")

        # 2) Pending-approval replies are listed for the channel.
        pending = _browser_fetch(
            page,
            "GET",
            f"/api/v1/channels/{channel_id}/reviews?status=pending_approval&limit=100",
        )
        replies = (pending.get("data") or {}).get("replies") or []
        if pending["status"] != 200 or not any(
            row.get("id") == fixtures["pending_reply_id"] for row in replies
        ):
            raise AssertionError(f"Pending reply not listed: {pending}")

        # 3) Approving without Google access must refuse and must not
        # fabricate a posted state.
        approve = _browser_fetch(
            page,
            "POST",
            f"/api/v1/channels/{channel_id}/reviews/{fixtures['pending_reply_id']}/approve",
        )
        if approve["status"] not in (401, 503):
            raise AssertionError(
                f"Approve did not refuse without Google access: {approve}"
            )
        status = runtime["run"](_review_reply_status(env, fixtures["pending_reply_id"]))
        if status != "pending_approval":
            raise AssertionError(
                f"Refused approval still changed the reply status to {status!r}"
            )
        _log(
            f"approve refused with {approve['status']} and the reply stayed pending_approval"
        )

        # 4) Autoreply settings round-trip.
        cfg = _browser_fetch(page, "GET", f"/api/v1/channels/{channel_id}/autoreply")
        if cfg["status"] != 200:
            raise AssertionError(f"Autoreply GET failed: {cfg}")
        put = _browser_fetch(
            page,
            "PUT",
            f"/api/v1/channels/{channel_id}/autoreply",
            {"enabled": True, "approval_mode": "approval"},
        )
        if put["status"] != 200 or (put.get("data") or {}).get("approval_mode") != "approval":
            raise AssertionError(f"Autoreply PUT failed: {put}")
        cfg = _browser_fetch(page, "GET", f"/api/v1/channels/{channel_id}/autoreply")
        if (cfg.get("data") or {}).get("approval_mode") != "approval":
            raise AssertionError(f"Autoreply setting did not persist: {cfg}")
        _log("autoreply settings PUT/GET round-trip verified")

        # 5) Skipping a review persists and stays tenant-visible.
        skipped = _browser_fetch(
            page,
            "POST",
            f"/api/v1/analytics/reviews/insights/{fixtures['negative_insight_id']}/skip",
        )
        flags = runtime["run"](_review_flags(env, fixtures["negative_insight_id"]))
        if skipped["status"] != 200 or flags.get("skipped") is not True:
            raise AssertionError(f"Review skip did not persist: {skipped} {flags}")
        _log("review skip persisted in the database")

        # 6) Downstream contracts the page depends on.
        for path in (
            "/api/v1/analytics/review-intelligence",
            "/api/v1/analytics/review-requests",
        ):
            resp = _browser_fetch(page, "GET", path)
            if resp["status"] != 200:
                raise AssertionError(f"{path} failed: {resp}")

        # 7) The UI renders the seeded reviews (real data, not a placeholder).
        page.goto(
            f"{web_url.rstrip('/')}/dashboard/reviews",
            wait_until="networkidle",
            timeout=90000,
        )
        page.get_by_text("E2E slow service", exact=False).first.wait_for(
            state="visible", timeout=30000
        )
        page.get_by_text("E2E Reviewer One", exact=False).first.wait_for(
            state="visible", timeout=30000
        )
        _log("reviews page rendered the seeded review text and reviewer name")

        if errors:
            raise AssertionError(
                "Browser errors during reviews management:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "reviews-management")
        raise
    finally:
        _close_context(context)


async def _user_prefs(env: dict, user_id: str) -> dict:
    User = env["User"]
    async with env["async_session"]() as db:
        row = await db.get(User, user_id)
        if row is None:
            return {}
        return {"theme": row.theme, "language": row.language}


def _check_review_requests(
    browser,
    api_url: str,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Campaign -> request -> public click -> failed -> retry -> cancel."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    api = api_url.rstrip("/")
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
        campaign = _browser_fetch(
            page,
            "POST",
            "/api/v1/analytics/campaigns",
            {
                "name": "E2E Review Campaign",
                "from_date": today.isoformat(),
                # The free-trial plan allows campaigns of up to 7 days.
                "to_date": (today + timedelta(days=3)).isoformat(),
                "channel_id": fixtures["google_channel_id"],
            },
        )
        campaign_id = (campaign.get("data") or {}).get("id") or ""
        if campaign["status"] != 201 or not campaign_id:
            raise AssertionError(f"Campaign creation failed: {campaign}")

        created = _browser_fetch(
            page,
            "POST",
            "/api/v1/analytics/review-requests",
            {
                "channel_id": fixtures["google_channel_id"],
                "contact": "+966500000777",
                "contact_name": "E2E Review Customer",
                "channel": "whatsapp",
                "trigger": "manual",
                "deliver": False,
                "campaign_id": campaign_id,
            },
        )
        row = created.get("data") or {}
        request_id = row.get("id") or ""
        link = row.get("link") or ""
        if created["status"] != 200 or not request_id or "/review/" not in link:
            raise AssertionError(f"Review request creation failed: {created}")
        token = link.rsplit("/review/", 1)[1]

        failed = _browser_fetch(
            page,
            "POST",
            f"/api/v1/analytics/review-requests/{request_id}/failed",
            {"error": "E2E provider refused"},
        )
        if failed["status"] != 200 or (failed.get("data") or {}).get("status") != "failed":
            raise AssertionError(f"Mark-failed failed: {failed}")
        retried = _browser_fetch(
            page, "POST", f"/api/v1/analytics/review-requests/{request_id}/retry"
        )
        if retried["status"] != 200 or (retried.get("data") or {}).get("retried") != 1:
            raise AssertionError(f"Retry failed: {retried}")
        cancelled = _browser_fetch(
            page, "POST", f"/api/v1/analytics/review-requests/{request_id}/cancel"
        )
        if cancelled["status"] != 200:
            raise AssertionError(f"Cancel failed: {cancelled}")

        # The public (unauthenticated) click endpoint redirects to the hosted
        # page and records the click, even on a terminal row.
        click = context.request.get(
            f"{api}/api/v1/analytics/review-requests/{token}/click",
            max_redirects=0,
        )
        if click.status != 302 or "/review/" not in (click.headers.get("location") or ""):
            raise AssertionError(
                f"Public click did not redirect: {click.status} {dict(click.headers)}"
            )

        listing = _browser_fetch(
            page, "GET", "/api/v1/analytics/review-requests?limit=50"
        )
        items = (listing.get("data") or {}).get("items") or []
        item = next((i for i in items if i.get("id") == request_id), None)
        if (
            listing["status"] != 200
            or item is None
            or item.get("status") != "cancelled"
            or not item.get("clicked_at")
        ):
            raise AssertionError(
                f"Request list does not reflect click/cancel: {item or listing}"
            )

        ended = _browser_fetch(
            page, "POST", f"/api/v1/analytics/campaigns/{campaign_id}/cancel"
        )
        if ended["status"] != 200 or (ended.get("data") or {}).get("status") != "cancelled":
            raise AssertionError(f"Campaign cancel failed: {ended}")
        _log("review campaign + request click/failed/retry/cancel verified")

        if errors:
            raise AssertionError(
                "Browser errors during review requests:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "review-requests")
        raise
    finally:
        _close_context(context)


def _check_account_export(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """GDPR export returns the tenant's real data and no secret material."""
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
        exported = _browser_fetch(page, "GET", "/api/v1/account/export")
        if exported["status"] != 200:
            raise AssertionError(f"Account export failed: {exported}")
        data = exported.get("data") or {}
        if (data.get("user") or {}).get("email") != fixtures["user_email"]:
            raise AssertionError(
                f"Export does not identify the user: {data.get('user')}"
            )
        channel_ids = {row.get("id") for row in data.get("channels") or []}
        if fixtures["google_channel_id"] not in channel_ids:
            raise AssertionError("Export is missing the seeded Google channel")
        serialized = json.dumps(data)
        for forbidden in (
            "password_hash",
            "access_token",
            "refresh_token",
            "token_hash",
            "CHANNEL_ENCRYPTION_KEY",
        ):
            if forbidden in serialized:
                raise AssertionError(f"Export leaked secret material: {forbidden}")
        _log("GDPR export returned real tenant data with no secret fields")
        if errors:
            raise AssertionError(
                "Browser errors during account export:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "account-export")
        raise
    finally:
        _close_context(context)


def _check_account_settings(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Preferences/sessions/notifications persist; the 30-day deletion flow works."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    # The wrong-confirmation deletion request is an expected 422; every other
    # console error still fails the check.
    _attach_error_collectors(
        page,
        errors,
        allowed_console=[*WEB_LOGIN_CONSOLE_ALLOWED, "status of 422"],
    )
    env = runtime["env"]
    base = web_url.rstrip("/")
    try:
        _login_web(
            page,
            base,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) Notification settings round-trip.
        initial = _browser_fetch(page, "GET", "/api/v1/notifications/settings")
        if initial["status"] != 200:
            raise AssertionError(f"Notification settings GET failed: {initial}")
        toggled = _browser_fetch(
            page, "PATCH", "/api/v1/notifications/settings", {"messages": False}
        )
        if toggled["status"] != 200 or (toggled.get("data") or {}).get(
            "messages"
        ) is not False:
            raise AssertionError(f"Notification settings PATCH failed: {toggled}")
        reread = _browser_fetch(page, "GET", "/api/v1/notifications/settings")
        if (reread.get("data") or {}).get("messages") is not False:
            raise AssertionError(f"Notification toggle did not persist: {reread}")
        _browser_fetch(
            page, "PATCH", "/api/v1/notifications/settings", {"messages": True}
        )

        # 2) Sessions are listed with metadata only - never token values.
        sessions = _browser_fetch(page, "GET", "/api/v1/auth/sessions")
        rows = (sessions.get("data") or {}).get("sessions") or []
        if sessions["status"] != 200 or not rows:
            raise AssertionError(f"Session list is empty or failed: {sessions}")
        for row in rows:
            for key in ("id", "device", "ip", "created_at"):
                if key not in row:
                    raise AssertionError(f"Session row is missing {key}: {row}")
        if "token" in json.dumps(rows).lower():
            raise AssertionError("Session list leaked a token value")

        # 3) Profile preferences persist in the database.
        prefs = _browser_fetch(
            page,
            "PATCH",
            "/api/v1/profile/preferences",
            {"theme": "dark", "language": "ar"},
        )
        stored = runtime["run"](_user_prefs(env, fixtures["user_id"]))
        if (
            prefs["status"] != 200
            or stored.get("theme") != "dark"
            or stored.get("language") != "ar"
        ):
            raise AssertionError(f"Preferences did not persist: {prefs} {stored}")
        _browser_fetch(
            page,
            "PATCH",
            "/api/v1/profile/preferences",
            {"theme": "light", "language": "en"},
        )
        _log("notification toggle, sessions and preferences verified")

        # 4) Deletion requires the literal confirmation.
        bad = _browser_fetch(
            page, "POST", "/api/v1/account/deletion", {"confirm": "nope"}
        )
        if bad["status"] != 422:
            raise AssertionError(f"Wrong confirmation was accepted: {bad}")

        # 5) A valid request schedules exactly one grace period (~30 days).
        requested = _browser_fetch(
            page, "POST", "/api/v1/account/deletion", {"confirm": "DELETE"}
        )
        state = requested.get("data") or {}
        if requested["status"] != 202 or state.get("status") != "pending":
            raise AssertionError(f"Deletion request failed: {requested}")
        scheduled = datetime.fromisoformat(state["scheduled_for"])
        days = (scheduled - datetime.now(timezone.utc)).total_seconds() / 86400
        if not 29 <= days <= 30.1:
            raise AssertionError(f"scheduled_for is not ~30 days out: {state}")

        # 6) Explicit cancel.
        cancelled = _browser_fetch(page, "DELETE", "/api/v1/account/deletion")
        if (cancelled.get("data") or {}).get("status") != "cancelled":
            raise AssertionError(f"Deletion cancel failed: {cancelled}")

        # 7) Request again: signing in must cancel it automatically.
        again = _browser_fetch(
            page, "POST", "/api/v1/account/deletion", {"confirm": "DELETE"}
        )
        if (again.get("data") or {}).get("status") != "pending":
            raise AssertionError(f"Second deletion request failed: {again}")
        page.get_by_role("button", name="Account menu").click()
        page.get_by_role("button", name=re.compile(r"Sign out", re.I)).click()
        page.wait_for_url(re.compile(r"/login"), timeout=30000)
        _login_web(
            page,
            base,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        after = _browser_fetch(page, "GET", "/api/v1/account/deletion")
        if (after.get("data") or {}).get("status") != "cancelled":
            raise AssertionError(
                f"Sign-in did not cancel the pending deletion: {after}"
            )
        _log("30-day deletion: confirm gate, schedule, explicit cancel, sign-in auto-cancel")

        if errors:
            raise AssertionError(
                "Browser errors during account settings:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "account-settings")
        raise
    finally:
        _close_context(context)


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


async def _create_limited_member(
    env: dict, owner_id: str, email: str, password: str
) -> str:
    """Create an active member in the owner's workspace with inbox.view only.

    Created inside the team check (not the global fixtures) because an active
    member consumes the plan's team-member slot and would break the invite
    check. The caller registers the ids with the global cleanup.
    """
    async with env["async_session"]() as db:
        user = env["User"](
            first_name="Limited",
            last_name="Member",
            email=email,
            password_hash=env["hash_password"](password),
            email_verified=True,
            onboarded=True,
            newsletter=False,
            tenant_id=owner_id,
        )
        db.add(user)
        await db.flush()
        role = env["TeamRole"](
            tenant_id=owner_id,
            name=f"E2E Limited Role {uuid.uuid4().hex[:8]}",
            is_system=False,
            permissions=["inbox.view"],
        )
        db.add(role)
        await db.flush()
        db.add(
            env["TeamMember"](
                tenant_id=owner_id,
                user_id=user.id,
                email=email,
                role_id=role.id,
                status="active",
                invited_by=owner_id,
                accepted_at=datetime.now(timezone.utc),
            )
        )
        await db.commit()
        return user.id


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


def _check_inbox_ws_realtime(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """The inbox WebSocket delivers a published event; its ticket is one-time.

    The socket is opened from ``about:blank`` on purpose: a ``ws://`` URL from
    the HTTPS dashboard is subject to mixed-content rules, and the ticket (not
    a cookie) is the credential, so the page origin is irrelevant here.
    """
    api = api_url.rstrip("/")
    ws_url = "ws://" + (urlsplit(api).netloc or "127.0.0.1:8000") + "/api/v1/inbox/ws"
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

        page.goto("about:blank")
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
        if replay.get("opened") or replay.get("code") != 4401:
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


def _check_oauth_callbacks(browser, api_url: str, artifacts_dir: Path) -> None:
    """Channel OAuth callback endpoints reject bad/foreign state without leaking details."""
    context = _new_context(browser, )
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
        _close_context(context)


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
    global _VERBOSE, _TRACE_DIR, _VIDEO_DIR, _CURRENT_CHECK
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
        "--slow-mo",
        type=int,
        default=int(os.environ.get("E2E_SLOW_MO_MS", "0")),
        metavar="MS",
        help="Delay each Playwright action by MS milliseconds "
        "(use with --headed to watch the browser)",
    )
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
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Record a Playwright trace per browser context "
        "(open with: playwright show-trace <file>.zip)",
    )
    parser.add_argument(
        "--video",
        action="store_true",
        help="Record browser video per context (WebM files in the artifacts dir)",
    )
    parser.add_argument(
        "--only",
        default="",
        metavar="NAMES",
        help="Comma-separated check names to run (see --list)",
    )
    parser.add_argument(
        "--skip",
        default="",
        metavar="NAMES",
        help="Comma-separated check names to skip (see --list)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List check names and exit",
    )
    args = parser.parse_args()
    if args.list:
        for name, description in CHECK_HELP.items():
            print(f"{name:26} {description}")
        return 0
    artifacts_dir = Path(args.artifacts_dir)
    if not artifacts_dir.is_absolute():
        artifacts_dir = REPO_ROOT / artifacts_dir
    _VERBOSE = args.verbose
    if args.trace:
        _TRACE_DIR = artifacts_dir / "traces"
        _TRACE_DIR.mkdir(parents=True, exist_ok=True)
    if args.video:
        _VIDEO_DIR = artifacts_dir / "videos"
        _VIDEO_DIR.mkdir(parents=True, exist_ok=True)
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
        if not _wait_for_http(f"{args.web_url.rstrip('/')}/login", timeout=30):
            raise FixtureError(
                f"Web app is not reachable at {args.web_url}/login. "
                "Start it (or fix E2E_WEB_URL) before running."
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

        # Admin dev server: only needed by the admin check. Reuse if already
        # up, otherwise start it temporarily and stop it after the run.
        selected_only = _split_names(args.only)
        selected_skip = _split_names(args.skip)
        runs_admin_check = (
            ("admin-console-flow" in selected_only or not selected_only)
            and "admin-console-flow" not in selected_skip
        )
        if not runs_admin_check:
            _log("admin-console-flow not selected; not starting the admin dev server")
        else:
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
                started_admin, admin_log_file = _start_admin_server(
                    args.admin_url, artifacts_dir
                )
            else:
                _log(f"reusing existing admin server at {args.admin_url}")

        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=not args.headed, slow_mo=args.slow_mo
            )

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
                    "mcp-oauth-flow",
                    lambda: _check_mcp_oauth_flow(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "mcp-pat-tokens",
                    lambda: _check_mcp_pat_tokens(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "inbox-thread-actions",
                    lambda: _check_inbox_thread_actions(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "reviews-management",
                    lambda: _check_reviews_management(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "review-requests",
                    lambda: _check_review_requests(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "account-export",
                    lambda: _check_account_export(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "account-settings",
                    lambda: _check_account_settings(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "posts-drafts",
                    lambda: _check_posts_drafts(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "databank-upload",
                    lambda: _check_databank_upload(
                        browser,
                        args.api_url,
                        args.web_url,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "team-role-crud",
                    lambda: _check_team_roles_and_owner_gate(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "inbox-ws-realtime",
                    lambda: _check_inbox_ws_realtime(
                        browser,
                        args.api_url,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "tenant-isolation",
                    lambda: _check_tenant_isolation(
                        browser,
                        args.web_url,
                        runtime,
                        fixtures,
                        artifacts_dir,
                    ),
                ),
                (
                    "validation-contract",
                    lambda: _check_validation_contract(
                        browser, args.web_url, fixtures, artifacts_dir
                    ),
                ),
                (
                    "web-forms",
                    lambda: _check_web_forms(
                        browser, args.web_url, fixtures, artifacts_dir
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
            checks = _filter_checks(checks, args.only, args.skip)
            for name, fn in checks:
                started = time.time()
                _CURRENT_CHECK = name
                _log(f"START {name}")
                try:
                    _run_with_progress(name, fn)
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
    try:
        results_path = _write_results_artifact(results, log_path)
        print(f"Results: {results_path}")
    except Exception as exc:  # noqa: BLE001 - the log is the primary artifact
        print(f"[WARN] Could not write results artifact: {exc}", file=sys.stderr)
    _close_run_log()
    print(f"Log:   {log_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
