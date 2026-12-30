"""Shared runner infrastructure for the Sayvors local E2E suite.

Logging/artifacts, browser context helpers (video/trace), HTTP + MCP clients,
database fixtures and cleanup, and the safety guards. Feature checks live in
``e2e_<area>.py`` modules and are wired together by ``cli.py``.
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


CHECK_HELP = {
    "api-readyz": "API /readyz + public MCP/OAuth discovery + docs + unauth MCP 401",
    "web-auth-flow": "dashboard redirect, invalid login, login, reload, sign out",
    "web-feature-surfaces": "authenticated API contracts + tenant route smoke",
    "dashboard-sweep": "every dashboard page, tab, view and filter renders cleanly",
    "web-onboarding-flow": "new-user onboarding completion (onboarded=true)",
    "auth-lifecycle-flow": "signup -> OTP -> forgot/reset password -> login",
    "tenant-feature-mutations": "onboarding, intake, billing, MCP approvals, invite, inbox",
    "mcp-oauth-flow": "MCP OAuth consent UI -> PKCE tokens -> real tool calls -> revoke",
    "mcp-pat-tokens": "MCP personal token create/list/use/revoke (raw value never re-listed)",
    "mcp-read-tools": "every advertised MCP read tool + resources + prompts must answer",
    "inbox-thread-actions": "thread read/pin/archive/category persist; delete removes rows",
    "reviews-management": "review list/filters/UI, pending replies, no fabricated approval",
    "review-requests": "campaign -> review request -> public click -> failed/retry/cancel",
    "review-backfill-policy": "P2: historical reviews stored without auto tickets/alerts/drafts; on-demand classify + draft",
    "account-export": "GDPR export returns real tenant data and no secrets",
    "account-settings": "prefs/sessions/notifications round-trip + 30-day deletion cancel",
    "posts-drafts": "post draft lifecycle + the exact create path the UI uses",
    "databank-upload": "databank create/upload/process/search/UI/delete",
    "team-role-crud": "owner role CRUD + owner-only endpoints refused to a member",
    "inbox-ws-realtime": "one-time WS ticket -> published inbox event reaches the browser",
    "tenant-isolation": "a second tenant's rows are unreachable and never leak",
    "validation-contract": "invalid payloads are rejected with 422, never 500",
    "guard-changes": "seeded Guard change -> acknowledge -> idempotent restore request",
    "guard-brand-protection": "brand overview/keyword/alert status/report guide",
    "guard-ui": "Guard page renders the seeded change and flips to acknowledged",
    "reports-media": "report generate/download/preview/delete + media upload/crop/convert/banner",
    "settings-tabs": "profile/business/notification forms persist and validate",
    "ask-sayvors-chat": "Ask Sayvors answers from live data (API + streamed UI)",
    "ai-visibility-prompts": "prompt CRUD, archive toggle, duplicate rejection, dashboard redirect",
    "notifications-center": "seeded notifications: list/count/categories/read/read-all/UI",
    "services-crud": "business services create/list/update/delete on a Google channel",
    "tickets-queue": "seeded ticket: list/stats/detail/UI/acknowledge/resolve/invalid 422",
    "memory-queue": "seeded pending memory: list, approve, settings toggle",
    "billing-profile": "plans/budget/entitlements/ledger + billing profile save",
    "profile-settings": "avatar upload/delete, business card, style, typing, usage",
    "web-forms": "real form interaction: role builder validates and persists",
    "team-members": "invite preview/resend/revoke + member role/status/removal",
    "team-invite-accept": "invite preview/accept UI -> active member -> member login",
    "oauth-callbacks": "Google/Meta/X OAuth callback safety redirects",
    "admin-console-flow": "admin login, overview and route smoke",
}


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
    "/dashboard/media",
)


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
            Plan,
            TenantSubscription,
        )
        from app.modules.billing.service import grant_trial_credit
        from app.modules.channels.models import (
            AutoReplyConfig,
            BusinessService,
            Channel,
            ChannelMessage,
            ChannelThread,
            ConnectImportSession,
            ReviewReply,
        )
        from app.modules.email.models import EmailOutbox
        from app.modules.guard.models import (
            GuardAlert,
            GuardBrand,
            GuardBrandKeyword,
            GuardBrandScan,
            GuardChange,
            GuardState,
            GuardWhitelistLocation,
        )
        from app.modules.jobs.models import Job
        from app.modules.llm.models import LLMUsageEvent
        from app.modules.memory.models import ConversationMemory
        from app.modules.notifications.models import Notification
        from app.modules.reports.models import LocationReport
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
        from app.modules.profile.models import BusinessProfile, TenantIntakeAnswer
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
        "Plan": Plan,
        "TenantSubscription": TenantSubscription,
        "TenantIntakeAnswer": TenantIntakeAnswer,
        "BusinessProfile": BusinessProfile,
        "LocationPost": LocationPost,
        "Databank": Databank,
        "RagDocument": RagDocument,
        "DocumentChunk": DocumentChunk,
        "IngestJob": IngestJob,
        "AutoReplyConfig": AutoReplyConfig,
        "BusinessService": BusinessService,
        "ConnectImportSession": ConnectImportSession,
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
        "GuardChange": GuardChange,
        "GuardState": GuardState,
        "GuardAlert": GuardAlert,
        "GuardBrand": GuardBrand,
        "GuardBrandKeyword": GuardBrandKeyword,
        "GuardBrandScan": GuardBrandScan,
        "GuardWhitelistLocation": GuardWhitelistLocation,
        "LocationReport": LocationReport,
        "ConversationMemory": ConversationMemory,
        "Notification": Notification,
        "LLMUsageEvent": LLMUsageEvent,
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

    from sqlalchemy import select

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
        # The main fixture tenant is put on the Enterprise plan so every
        # plan-gated surface (Guard, Brand Protection, Review requests, Leads,
        # Voice, Social inbox) is enabled for the checks. The plan alignment
        # made free-trial Core-only; new_user stays on free-trial on purpose.
        enterprise = (
            await db.execute(select(env["Plan"]).where(env["Plan"].slug == "enterprise"))
        ).scalar_one_or_none()
        if enterprise is not None:
            sub = (
                await db.execute(
                    select(env["TenantSubscription"]).where(
                        env["TenantSubscription"].tenant_id == user.id
                    )
                )
            ).scalar_one_or_none()
            if sub is not None:
                now = datetime.now(timezone.utc)
                sub.plan_id = enterprise.id
                sub.status = "active"
                sub.period_start = now
                sub.period_end = now + timedelta(days=365)
            user.plan = "enterprise"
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
        # One detected Guard change with a restorable previous value.
        guard_change = env["GuardChange"](
            tenant_id=user.id,
            channel_id=google_channel_id,
            location_id="e2e-loc-1",
            field="title",
            label="Business name",
            old_value="E2E Old Name",
            new_value="E2E New Name",
            source="scheduled",
        )
        db.add(guard_change)
        # One open Brand Protection alert so status updates and the report
        # guide are exercised deterministically (the scan worker may add more).
        guard_brand = env["GuardBrand"](
            tenant_id=user.id,
            name="E2E Smoke Business",
            normalized_name="e2e smoke business",
        )
        db.add(guard_brand)
        await db.flush()
        guard_alert = env["GuardAlert"](
            tenant_id=user.id,
            brand_id=guard_brand.id,
            alert_type="FAKE_LISTING",
            status="OPEN",
            place_id="e2e-fake-place",
            listing_name="E2E Fake Listing",
            severity="high",
            source="manual",
            source_keyword="E2E Smoke",
            detected_value={"name": "E2E Fake Listing"},
            expected_value={"name": "E2E Smoke Business"},
        )
        db.add(guard_alert)
        # Two unread notifications in different categories for the bell.
        db.add_all(
            [
                env["Notification"](
                    id=str(uuid.uuid4()),
                    user_id=user.id,
                    type="review_pulled",
                    title="E2E notification: new reviews",
                    body="Seeded by the E2E suite.",
                    href="/dashboard/reviews",
                ),
                env["Notification"](
                    id=str(uuid.uuid4()),
                    user_id=user.id,
                    type="guard_change",
                    title="E2E notification: Guard change",
                    body="Seeded by the E2E suite.",
                    href="/dashboard/guard",
                ),
            ]
        )
        # One pending conversation-memory row for the review queue.
        db.add(
            env["ConversationMemory"](
                id=uuid.uuid4().hex,
                tenant_id=user.id,
                channel_id=google_channel_id,
                summary="E2E memory: customer asked about opening hours.",
                outcome="Answered",
                facts=["Opens at 9am"],
                status="pending",
                model="manual",
            )
        )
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
            "guard_change_id": guard_change.id,
            "guard_alert_id": guard_alert.id,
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
    BusinessProfile = env["BusinessProfile"]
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
    BusinessService = env["BusinessService"]
    ConnectImportSession = env["ConnectImportSession"]
    ReviewInsight = env["ReviewInsight"]
    ReviewReply = env["ReviewReply"]
    ReviewCampaign = env["ReviewCampaign"]
    ReviewRequest = env["ReviewRequest"]
    AccountDeletionRequest = env["AccountDeletionRequest"]
    ConversationMemory = env["ConversationMemory"]
    Notification = env["Notification"]
    LLMUsageEvent = env["LLMUsageEvent"]
    GuardChange = env["GuardChange"]
    GuardState = env["GuardState"]
    GuardAlert = env["GuardAlert"]
    GuardBrand = env["GuardBrand"]
    GuardBrandKeyword = env["GuardBrandKeyword"]
    GuardBrandScan = env["GuardBrandScan"]
    GuardWhitelistLocation = env["GuardWhitelistLocation"]
    LocationReport = env["LocationReport"]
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
                delete(BusinessService).where(
                    BusinessService.channel_id.in_(channel_ids)
                )
            )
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
                delete(ConnectImportSession).where(
                    ConnectImportSession.user_id == uid
                )
            )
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
                delete(BusinessProfile).where(BusinessProfile.user_id == uid)
            )
            await db.execute(
                delete(AccountDeletionRequest).where(
                    AccountDeletionRequest.tenant_id == uid
                )
            )
            await db.execute(delete(GuardChange).where(GuardChange.tenant_id == uid))
            await db.execute(delete(GuardState).where(GuardState.tenant_id == uid))
            await db.execute(
                delete(ConversationMemory).where(ConversationMemory.tenant_id == uid)
            )
            await db.execute(
                delete(Notification).where(Notification.user_id == uid)
            )
            await db.execute(
                delete(LLMUsageEvent).where(LLMUsageEvent.tenant_id == uid)
            )
            brand_ids = list(
                (
                    await db.execute(
                        select(GuardBrand.id).where(GuardBrand.tenant_id == uid)
                    )
                ).scalars().all()
            )
            if brand_ids:
                await db.execute(
                    delete(GuardAlert).where(GuardAlert.brand_id.in_(brand_ids))
                )
                await db.execute(
                    delete(GuardBrandScan).where(
                        GuardBrandScan.brand_id.in_(brand_ids)
                    )
                )
                await db.execute(
                    delete(GuardBrandKeyword).where(
                        GuardBrandKeyword.brand_id.in_(brand_ids)
                    )
                )
                await db.execute(
                    delete(GuardWhitelistLocation).where(
                        GuardWhitelistLocation.brand_id.in_(brand_ids)
                    )
                )
                await db.execute(
                    delete(GuardBrand).where(GuardBrand.id.in_(brand_ids))
                )
            await db.execute(
                delete(LocationReport).where(LocationReport.tenant_id == uid)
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


def _http_multipart(
    url: str,
    *,
    fields: dict | None = None,
    files: dict | None = None,
    extra_headers: dict | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict, bytes]:
    """Multipart POST returning raw bytes (media endpoints answer images).

    ``files`` maps a field name to ``(filename, content, content_type)``.
    """
    boundary = f"----e2e{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for name, value in (fields or {}).items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode()
        )
    for name, (filename, content, content_type) in (files or {}).items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode()
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    headers.update(extra_headers or {})
    req = urllib.request.Request(
        url, data=b"".join(parts), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()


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


KNOWN_DEV_PAGE_ERRORS = (
    "Failed to execute 'measure' on 'Performance'",
)


def _attach_error_collectors(page, errors: list[str], allowed_console: list[str]) -> None:
    def _page_error(exc):
        text = str(exc)
        if any(token in text for token in KNOWN_DEV_PAGE_ERRORS):
            return
        errors.append(f"pageerror @ {page.url}: {text}")

    def _console(msg):
        if msg.type != "error":
            return
        text = msg.text
        if any(token in text for token in allowed_console):
            return
        errors.append(f"console.error @ {page.url}: {text}")

    page.on("pageerror", _page_error)
    page.on("console", _console)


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
    (email/password land in the query string) under dev-server load. It is
    not enough to see the input hydrated: React hydrates in DOM order, so the
    submit button can still be inert. Require the input, the submit button and
    the form's onSubmit handler to be attached.
    """
    page.wait_for_function(
        """() => {
            const input = document.querySelector('#email')
                || document.querySelector('form input')
                || document.querySelector('input');
            const submit = document.querySelector('form button[type="submit"]')
                || document.querySelector('button[type="submit"]')
                || document.querySelector('button');
            const hydrated = (el) => !!el && Object.keys(el).some(
                (k) => k.startsWith('__reactFiber$') || k.startsWith('__reactProps$')
            );
            if (!hydrated(submit)) return false;
            // Some pages (e.g. the onboarding welcome step) have no input yet.
            if (!input) return true;
            if (!hydrated(input)) return false;
            const form = input.closest('form');
            if (form) {
                const key = Object.keys(form).find(
                    (k) => k.startsWith('__reactProps$')
                );
                const props = key ? form[key] : null;
                return !!(props && typeof props.onSubmit === 'function');
            }
            return true;
        }""",
        # Generous: the Next dev server can spend a while compiling a page
        # on first visit. A slow compile is not an app failure.
        timeout=60000,
    )


# Reusable login sessions per (web_url, email). Each check runs in a fresh
# browser context, so without this every one of the ~39 _login_web calls walked
# the login form again. The cookies come from a real login; a cached session is
# only used when it still lands on the expected page (not /login), otherwise
# the cache entry is dropped and a real login runs.
_SESSION_CACHE: dict[tuple[str, str], list[dict]] = {}


def _login_target(expected_url: str) -> str:
    if "onboarding" in expected_url and "dashboard" not in expected_url:
        return "/onboarding"
    return "/dashboard"


def _login_web(page, web_url: str, email: str, password: str, expected_url: str) -> None:
    base = web_url.rstrip("/")
    key = (base, email.strip().lower())
    cached = _SESSION_CACHE.get(key)
    if cached:
        try:
            page.context.add_cookies(cached)
            page.goto(
                f"{base}{_login_target(expected_url)}",
                wait_until="domcontentloaded",
                timeout=60000,
            )
            # The URL alone is not proof: the auth guard runs client-side and
            # may not have redirected yet. Ask the API with the cached cookie.
            me_status = page.evaluate(
                """async () => {
                    try {
                        const r = await fetch('/api/v1/auth/me', {credentials: 'include'});
                        return r.status;
                    } catch (_) { return 0; }
                }"""
            )
            if me_status == 200 and re.search(expected_url, page.url):
                _log(f"reused cached session for {email}")
                return
        except Exception:  # noqa: BLE001 - stale cache falls back to login
            pass
        _SESSION_CACHE.pop(key, None)
        try:
            page.context.clear_cookies()
        except Exception:  # noqa: BLE001
            pass

    # domcontentloaded + explicit form waits: "networkidle" is flaky against
    # a dev server that keeps compiling/polling in the background.
    page.goto(
        f"{base}/login",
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
    try:
        _SESSION_CACHE[key] = page.context.cookies()
    except Exception:  # noqa: BLE001 - caching is best effort
        pass


def _dismiss_first_visit_tour(page) -> None:
    dialog = page.get_by_role("dialog", name="Welcome to Sayvors")
    if dialog.count() == 0:
        return
    skip_tour = dialog.get_by_role("button", name="Skip & exit")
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


MCP_E2E_CLIENT_NAME = "E2E MCP Client"


MCP_E2E_REDIRECT = "http://localhost:9999/callback"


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


async def _user_prefs(env: dict, user_id: str) -> dict:
    User = env["User"]
    async with env["async_session"]() as db:
        row = await db.get(User, user_id)
        if row is None:
            return {}
        return {"theme": row.theme, "language": row.language}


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

