import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, JSON, Boolean, DateTime, Integer, String, Text, Index
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    business_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Canonical vertical key (restaurant, pharmacy, retail, ...). The label in
    # business_type stays for display; this is what the intake cascade and
    # review taxonomy resolve against.
    vertical_key: Mapped[str | None] = mapped_column(String(40), nullable=True)
    intake_sub_focus: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Business context for AI grounding (tenant-owned identity):
    # what the company sells, explicitly does NOT sell, and a 1-line summary.
    business_sells: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_doesnt_sell: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    referral: Mapped[str | None] = mapped_column(String(100), nullable=True)
    newsletter: Mapped[bool] = mapped_column(Boolean, default=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    onboarded: Mapped[bool] = mapped_column(Boolean, default=False)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    theme: Mapped[str] = mapped_column(String(20), default="light")
    language: Mapped[str] = mapped_column(String(10), default="en")
    # How the WhatsApp response renderer delivers one logical AI response:
    # "concise" = a single message, "human" = 1..N natural chat messages.
    # Extensible string, not a boolean — new styles must not need a migration.
    response_style: Mapped[str] = mapped_column(String(16), default="concise", server_default="concise")
    # Voice replies tier for WhatsApp: "off" never sends voice notes;
    # "simple"/"advanced" allow them (when the user seems confused), with the
    # actual engine resolved from the admin-managed voice models. Admin
    # decides which provider powers each tier — tenants never see it.
    voice_replies: Mapped[str] = mapped_column(String(16), default="off", server_default="off")
    # Whether we send the WhatsApp/Instagram typing indicator before an AI
    # reply. Some tenants find the dots distracting on plans that do not bill
    # per conversation. Boolean rather than a tier: there is no third state
    # worth a value, and unlike response_style this has no variants coming.
    typing_indicator: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Cumulative memory: learn reusable, scrubbed business facts from resolved
    # conversations and let them ground future replies once a human approves
    # them in the review queue. On by default because pending memories change
    # nothing; only approved rows reach the prompt, and the queue can be
    # ignored. Turning this off stops both capture and retrieval.
    ai_memory_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    # Lead-conversion knobs, validated/clamped by
    # lead_engine.normalize_lead_settings (NULL = safe defaults). JSON, not
    # columns: a handful of numeric windows, and new knobs must not need a
    # migration. Never free-form prompts or scheduling expressions.
    lead_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Live-toast prefs (new-message popups, lead alerts), validated/clamped
    # by notifications.normalize_notification_settings (NULL = all on).
    # Same JSON pattern as lead_settings: a new toggle must not need a
    # migration, and never free-form content.
    notification_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Chat-voice knobs (reply temperature, linter rollout flag), validated/
    # clamped by chat_voice.normalize_chat_settings (NULL = safe defaults).
    # Same JSON pattern as lead_settings — migration-free per-knob growth.
    chat_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Workspace MCP preferences (Auto Pilot auto_approve_actions etc.),
    # validated by mcp_server.autopilot.normalize_settings; NULL = safe
    # defaults (every action request needs human approval).
    mcp_settings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # "Start here — launch step by step" checklist state: which steps are
    # done, collapsed/expanded, dismissed. NULL = client-side defaults.
    onboarding_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Google identity (sign-in with Google). Non-NULL google_sub ⇒ the account
    # authenticates via Google; password_hash stays a random unusable value.
    google_sub: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    # Set when a SECOND signup targets this still-unverified email: someone
    # other than the pending account's creator may own the mailbox. The next
    # email-ownership proof (OTP or link) then discards the unproven password,
    # closing the signup pre-hijack takeover (2026-12-08 audit H-4). NULL for
    # every normal signup, whose password is untouched.
    reregistered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The effective avatar every surface renders. It mirrors the provider or
    # upload URL selected in avatar_source; keeping it as one column means
    # existing consumers (auth/me, admin, future email templates) never have
    # to know where the picture came from.
    avatar_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Where the effective avatar comes from: google | facebook | upload | none.
    # NULL means "never chosen" - the next provider sign-in may adopt its
    # picture. An explicit choice (including "none") is never overwritten by a
    # later sign-in, so a device upload survives Google/Facebook logins.

    # Last time the tenant authenticated or refreshed a session. Used by the
    # admin dashboard to see who is actually using the product.
    last_active_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    avatar_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Per-source snapshots. Provider URLs are refreshed on every sign-in;
    # upload URLs are written by POST /profile/avatar. The source switcher
    # reads these without a network round-trip to Google or Meta.
    google_avatar_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    facebook_avatar_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    avatar_upload_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Storage keys let a replacement delete the object it supersedes. They are
    # internal only - never serialized.
    avatar_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cover_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    cover_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Facebook identity (Continue with Facebook). Mirrors google_sub.
    facebook_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    # Account-wide country (ISO code) — display/defaults only, never listings.
    country: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Plan + AI credit balance (P0 billing gate): plan ∈ {free, pro};
    # ai_credit_micro_usd is the authoritative wallet in micro-USD (1 cent =
    # 10,000). ai_credit_cents is the whole-cent display/compatibility snapshot
    # derived from it. Nullable for rows created before the micro migration;
    # billing.units.wallet_micro_usd derives from cents when NULL.
    plan: Mapped[str] = mapped_column(String(40), default="free")
    ai_credit_cents: Mapped[int] = mapped_column(Integer, default=0)
    ai_credit_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Access-token generation: bumped on password change / logout-all so
    # previously issued access tokens are rejected (G1 revocation).
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    # Platform-level suspension (admin console). NULL = active. Suspending a
    # tenant blocks every member at authentication, revokes sessions, and
    # keeps the data intact until an operator reactivates or purges it.
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspension_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Workspace attachment (team phase 1): NULL or own id = the owner of
    # their own workspace; someone else's user id = an employee working in
    # that workspace. Tenant-scoped queries must use this, not `id` —
    # resolve it via core.deps.get_context.
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AccountDeletionRequest(Base):
    """A 30-day owner personal-data deletion request.

    The workspace (chats, posts, insights, customer records) is retained as
    business data; this row only schedules and audits the owner-profile
    anonymization. Signing in during the grace window cancels it.
    """

    __tablename__ = "account_deletion_requests"
    __table_args__ = (
        Index("ix_account_deletion_tenant_status", "tenant_id", "status"),
        Index("ix_account_deletion_due", "status", "scheduled_for"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    requested_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # pending | cancelled | completed
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
