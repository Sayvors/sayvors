import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ...database import Base
from ...db_indexes import register_postgres_index_ddl


class Channel(Base):
    __tablename__ = "channels"
    __table_args__ = (
        # One row per location: (user, platform, listing_key). NULL keys
        # (channels with no location identity) never conflict — both
        # Postgres and SQLite treat NULLs as distinct here.
        UniqueConstraint("user_id", "platform", "listing_key", name="uq_channels_user_platform_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    platform: Mapped[str] = mapped_column(
        Enum(
            "facebook",
            "instagram",
            "x",
            "telegram",
            "whatsapp",
            "linkedin",
            "google_reviews",
            name="platform_type",
        )
    )
    platform_user_id: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        Enum("active", "expired", "disconnected", "error", name="channel_status"),
        default="active",
    )
    avatar_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    webhook_secret: Mapped[str | None] = mapped_column(String(100), nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Stable dedupe key: Google location_id for native OAuth channels. NULL
    # for channels with no location identity.
    # Uniqueness is enforced by a partial unique index
    # (user_id, platform, listing_key) WHERE listing_key IS NOT NULL, so a
    # race between workers can never twin a row — the loser reuses the
    # winner's row (get-or-create). Safe at any --workers count.
    listing_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    messages = relationship("ChannelMessage", back_populates="channel", cascade="all, delete-orphan")
    threads = relationship("ChannelThread", back_populates="channel", cascade="all, delete-orphan")
    threads = relationship("ChannelThread", back_populates="channel", cascade="all, delete-orphan")


class ChannelMessage(Base):
    __tablename__ = "channel_messages"
    __table_args__ = (
        # Thread lookup scans (channel_id, contact_phone) newest-first, and the
        # inbox needs it to be a real index rather than a table scan.
        Index("ix_channel_messages_thread", "channel_id", "contact_phone", "created_at"),
        # Inbox GROUP BY on (contact_phone_hash, channel_id) + ORDER BY
        # max(created_at) — composite index avoids full table scan.
        Index("ix_channel_messages_inbox", "channel_id", "contact_phone_hash", "created_at"),
        # Newest-first scan of a whole channel. The two indexes above put
        # contact_phone(_hash) before created_at, so neither can satisfy
        # `WHERE channel_id = ? ORDER BY created_at DESC LIMIT n` without a
        # sort. Search uses exactly that shape, per channel, on every query.
        Index("ix_channel_messages_channel_created", "channel_id", "created_at"),
        # Replay dedupe: a platform message id may be seen more than once, so
        # it must be unique — but NULL is legitimate (locally created rows and
        # pre-column rows), and multiple NULLs must be allowed. The migration
        # encodes exactly this partial unique index; a column-level
        # index=True would create a full, non-unique index instead.
        Index(
            "ix_channel_messages_platform_message_id",
            "platform_message_id",
            unique=True,
            postgresql_where=text("platform_message_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id"), index=True
    )
    platform_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    direction: Mapped[str] = mapped_column(Enum("inbound", "outbound", name="message_direction"))
    content: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(50), default="text")
    status: Mapped[str] = mapped_column(
        Enum("sent", "delivered", "read", "failed", name="message_status"),
        default="sent",
    )
    # Webhook receipt times (Meta status events). `sent` is our own send
    # response; these prove what the provider actually confirmed and when.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Provider status pricing evidence and quota linkage. These are nullable
    # because old rows and non-WhatsApp channels never carry Meta evidence.
    pricing_billable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pricing_model: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    pricing_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    pricing_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    pricing_subtype: Mapped[str | None] = mapped_column(String(50), nullable=True)
    provider_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    quota_idempotency_key: Mapped[str | None] = mapped_column(
        String(160), nullable=True, index=True
    )
    # The wamid this message quotes, for contextual replies. Stored because
    # the inbox renders the quoted bubble from the thread, and because the API
    # needs it to prove the target was in this conversation before sending.
    reply_to_message_id: Mapped[str | None] = mapped_column(
        String(200), nullable=True
    )
    # Stable idempotency key for one part of a multi-part AI reply
    # (`<inbound wamid>:<index>`). A crash/transient failure after part 1 must
    # resume at the first unsent part instead of repeating delivered bubbles.
    reply_part_key: Mapped[str | None] = mapped_column(
        String(220), nullable=True, index=True
    )
    # Encrypted JSON plan of the rendered WhatsApp reply parts. Persisted
    # before the first send so a retry sends the exact remaining parts without
    # re-running the splitter or losing the rendered sequence. Encrypted
    # because it carries the same customer-visible message text as `content`.
    ai_reply_plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set on a failed outbound row once the operator rescinds it via Resend.
    # The old row stays `failed` as audit history; the replacement carries the
    # real provider message id. Non-null means "do not offer Resend again".
    superseded_by_message_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )
    # Local removal from the inbox. Meta's Cloud API has no endpoint to delete
    # a sent message for the customer, so this is deliberately internal: the
    # row stays for audit, is excluded from AI history, and the UI says it was
    # removed rather than pretending it was retracted.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Private attachment storage. Customer receipts/screenshots must not be
    # public URLs; the API serves them through an authenticated inbox route.
    media_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    media_mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    media_filename: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # AI reply lifecycle for an inbound row. `pending` means a reply is owed:
    # a crash or transient provider failure leaves it pending, and the next
    # delivery of the same wamid re-drives instead of deduping to a silent
    # success. `sent` / `skipped` / `failed` are terminal.
    ai_reply_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ai_reply_attempts: Mapped[int] = mapped_column(Integer, default=0)
    ai_reply_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Who the message is with, in the platform's own addressing. Inbound rows
    # carry the sender; outbound rows carry the recipient, which is what lets a
    # reply be threaded under the same contact as the question it answers.
    #
    # NULL means "sender unknown" — rows written before this column existed. The
    # inbox groups those into one "Unknown" thread rather than dropping them,
    # because they still contain the real conversation text.
    contact_phone: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Best-known display name. WhatsApp only sends a profile name on some
    # payloads, so this is often NULL and the UI falls back to the phone.
    contact_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Conversation category: complaint, inquiry, feedback, review, other.
    # Auto-assigned on inbound; manually overridable via the inbox API.
    category: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # Conversation priority: urgent, high, normal, low.
    priority: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    # True when the platform's AI authored this outbound row. Set only by the
    # consumer on rows it writes itself. Drives lead_escalation's counter.
    # Never inferred from message text — that would misclassify a human whose
    # reply happens to read like the AI's.
    is_ai: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", nullable=False
    )
    # Who handled this message: human / ai / system / unknown (old rows).
    # Drives the AI-performance split in analytics (deflection framing). Set
    # at write time by the consumer (ai), inbox reply endpoints (human) and
    # the escalation handover line (system); never inferred from text.
    handled_by: Mapped[str] = mapped_column(
        Enum("human", "ai", "system", "unknown", name="message_handled_by"),
        default="unknown",
        server_default="unknown",
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    channel = relationship("Channel", back_populates="messages")

class ChannelThread(Base):
    """Denormalized per-thread summary for the unified inbox.

    One row per (channel, contact). Maintained by SQLAlchemy event
    listeners on ChannelMessage so every insert site updates it
    without touching 15+ call sites. The inbox reads this table in a
    single query instead of GROUP BY + full message load.

    unread_count = inbound messages after the most recent outbound.
    """
    __tablename__ = "channel_threads"
    __table_args__ = (
        # Unique index (not a UniqueConstraint) because the migration creates
        # it with CREATE UNIQUE INDEX; same object, and the inbox upsert's
        # ON CONFLICT (channel_id, contact_phone_hash) needs it.
        Index(
            "uq_channel_threads_channel_contact",
            "channel_id",
            "contact_phone_hash",
            unique=True,
        ),
        Index("ix_channel_threads_channel_last", "channel_id", "last_message_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # Both columns are covered by the unique index above (channel_id is its
    # leftmost column), so separate single-column indexes would only add
    # write cost.
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE")
    )
    contact_phone: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_direction: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_message_preview: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    unread_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    # Soft-archive: NULL = active inbox thread. Set to a timestamp to hide
    # the thread from the default inbox view; the row (and its messages) are
    # preserved and reappear when unarchived. Distinct from deletion, which
    # removes everything.
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None, index=True
    )
    # Soft-pin: NULL = not pinned. Pinned threads sort to the top of the
    # inbox list (client already does this; server-persisting lets the pin
    # follow the tenant across devices/browsers).
    pinned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None, index=True
    )
    # Who answers this conversation: "ai" (default) or "human". The single
    # source of truth for the AI mute — priority=important is only the
    # automatic path that sets it. Indexed because the reply consumer and the
    # resume sweep both look it up per inbound.
    conversation_mode: Mapped[str] = mapped_column(
        Enum("ai", "human", name="conversation_mode"),
        default="ai",
        server_default="ai",
        nullable=False,
        index=True,
    )
    # Why the mode last changed, and who did it. "system" means the automatic
    # escalation path, which the resume sweep may reverse; any other value
    # (a user id, "human_reply", "resolve") means a human decision that the
    # sweep must not steal back.
    mode_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    mode_changed_by: Mapped[str | None] = mapped_column(
        String(64), nullable=True, default=None
    )
    # Provider-side block. NULL = not blocked. The WhatsApp Cloud API owns the
    # actual state; these columns mirror it so the inbox can show the button
    # state without a Graph call per thread.
    blocked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    blocked_by: Mapped[str | None] = mapped_column(
        String(36), nullable=True, default=None
    )
    # Who owns this conversation right now. NULL = unassigned (the normal
    # state until someone claims an escalated thread). Distinct from
    # conversation_mode: mode says whether the AI may answer, assignment says
    # which human is responsible. Indexed for the "mine" filter; the writer is
    # channels/assignment.py, which also mirrors it onto the lead row.
    assigned_to: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    channel = relationship("Channel", back_populates="threads")


class ChannelBridge(Base):
    """A one-time link from an Instagram DM to the tenant's WhatsApp number.

    WhatsApp will not let a business message a number it picked up in an
    Instagram chat before the customer writes first, so the move has to be
    customer-initiated: the DM replies with ``https://wa.me/<our number>?text=<token>``,
    the customer taps it, and the first WhatsApp inbound from that number is
    matched back to the Instagram lead.

    The token is the fallback identity — it survives the customer writing from
    a different phone than the one they typed. ``phone_e164`` is the primary
    match, because it needs no cooperation from the text at all.

    Single use: ``used_at`` is set when a WhatsApp inbound consumes it, so a
    forwarded link cannot merge a second stranger into the same lead.
    """

    __tablename__ = "channel_bridges"
    __table_args__ = (
        # Token lookup is the inbound hot path and must not scan.
        Index("uq_channel_bridges_token", "token", unique=True),
        Index("ix_channel_bridges_tenant_phone", "tenant_id", "phone_e164"),
        Index("ix_channel_bridges_source", "channel_id", "contact_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    # The source thread: the Instagram channel and the IGSID that asked.
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE")
    )
    contact_id: Mapped[str] = mapped_column(String(64))
    # The number the customer typed, already E.164.
    phone_e164: Mapped[str] = mapped_column(String(32))
    token: Mapped[str] = mapped_column(String(16))
    # The WhatsApp number the link points at. Kept so the merge can tell which
    # of several numbers the customer was sent to.
    target_asset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # NULL until a DM with the link was actually delivered. A failed send must
    # retry on the next turn, and a delivered one must not repeat.
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The WhatsApp lead this bridge was merged into.
    used_by_lead_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class ConversationContext(Base):
    """A stored, human-readable summary of one conversation.

    The AI rebuilds its prompt from the last N raw messages every turn, which
    loses everything older than the window and gives a human opening the
    thread no orientation. This table holds point-in-time summaries written on
    mode changes, on resolve, and periodically while a thread runs.

    ``summary`` is encrypted: it paraphrases what the customer said, which is
    the same PII as the messages it came from. History is kept rather than
    overwritten so a bad generation can be replaced without losing the last
    good one — readers always take the newest row.
    """

    __tablename__ = "conversation_contexts"
    __table_args__ = (
        # Latest-context lookup is always "newest row for this thread".
        Index(
            "ix_conversation_contexts_thread",
            "channel_id",
            "contact_phone_hash",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE")
    )
    contact_phone: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary: Mapped[str] = mapped_column(Text)
    # How many messages the summary covers, so a reader can tell a 2-message
    # summary from a 200-message one.
    message_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # mode_change | resolve | escalation | periodic | manual
    reason: Mapped[str] = mapped_column(String(32), default="manual")
    # Which model wrote it. NULL when generation failed and the row records
    # only that an attempt happened.
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )



class ChannelComment(Base):
    """A comment on the tenant's OWN media (Instagram today, FB Pages later).

    The comment section as an inbox: webhook events land here so the tenant
    sees and replies to them from Sayvors with full history. Rows are keyed
    by the platform comment id for replay dedupe; an existing id with new
    text is Meta's "edited" redelivery and updates the row.

    platform_timestamp is when the comment was written on Instagram —
    created_at is only when we stored it. Meta sends no delete webhook: a
    delete via Sayvors sets deleted_at immediately, while a comment removed
    natively in the Instagram app stays in our history as it was last seen.
    """

    __tablename__ = "channel_comments"
    __table_args__ = (
        # Dedupe lookups by platform id, thread lookups (replies of a
        # comment) and per-media feeds all scan — give each a real index.
        Index("ix_channel_comments_platform_id", "platform_comment_id"),
        # The migration enforces replay dedupe with a PARTIAL unique index
        # (NULL platform ids are unsent drafts and may repeat). A column-level
        # unique=True would create a full constraint with a different name.
        Index(
            "uq_channel_comments_platform_id",
            "platform_comment_id",
            unique=True,
            postgresql_where=text("platform_comment_id IS NOT NULL"),
        ),
        Index("ix_channel_comments_parent", "parent_platform_comment_id"),
        Index("ix_channel_comments_media", "channel_id", "media_id", "created_at"),
        Index(
            "ix_channel_comments_action_cap",
            "channel_id", "action_status", "action_started_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id"), index=True
    )
    platform_comment_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    parent_platform_comment_id: Mapped[str | None] = mapped_column(
        String(200), nullable=True
    )
    media_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    direction: Mapped[str] = mapped_column(Enum("inbound", "outbound", name="comment_direction"))
    content: Mapped[str] = mapped_column(Text)
    # Who wrote it, in the platform's own addressing (IGSID + username).
    # Outbound rows carry the tenant as author — the fields stay NULL there
    # and the UI renders the account instead.
    author_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    author_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    like_count: Mapped[int] = mapped_column(Integer, default=0)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(
        Enum("received", "sent", "failed", name="comment_status"),
        default="received",
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    platform_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Autopilot outcome for this comment (same contract as XMention):
    # decision: reply | hide | none | escalate; action_status is claimed
    # atomically before any Meta call so replays cannot act twice.
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decision_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The model's read of the comment: positive | neutral | negative. Stored so
    # the comments dashboard can show the split without re-running the model.
    sentiment: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    action_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    action_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # When Autopilot claimed this row for an action. Both the daily and hourly
    # caps count done/running rows by this timestamp, so a plain edit (which
    # bumps updated_at) cannot be mistaken for an automated action.
    action_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class InstagramAutomationSettings(Base):
    """Per-Instagram-channel Autopilot switches for comment automation.

    Auto Pilot in the profile menu flips ``enabled`` for every Instagram
    channel (like Google and X); the IG hub Comments tab exposes the
    granular switches. ``auto_hide`` only ever applies to spam/abuse - a
    complaint or criticism is answered, never hidden.
    """

    __tablename__ = "instagram_automation_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    auto_reply: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    auto_hide: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.75, server_default="0.75")
    daily_action_cap: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    hourly_action_cap: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    # What the decision may read besides the comment itself: the post it sits
    # on (caption/type) and the parent comment it replies to. Both on by
    # default - context is what makes a triage right - and switchable because
    # reading the post costs one extra API call per comment.
    use_post_context: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    use_thread_context: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # A free deterministic stage before the reply model: emoji-only comments,
    # the account's own comments and thank-yous with no question are settled
    # without a model call. Off = every comment goes to the model.
    use_prefilter: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class FacebookAutomationSettings(Base):
    """Per-Facebook-Page Autopilot switches for comment automation.

    Same contract as the Instagram table: ``auto_hide`` only ever applies to
    spam/abuse, and criticism is answered, never hidden.
    """

    __tablename__ = "facebook_automation_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    auto_reply: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    auto_hide: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.75, server_default="0.75")
    daily_action_cap: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    hourly_action_cap: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    # Same context switches as Instagram (shared executor, shared shape).
    use_post_context: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    use_thread_context: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    use_prefilter: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ContactProfile(Base):
    """Cached profile for one customer on one platform.

    WhatsApp ships the profile name free on every webhook; Instagram and
    Messenger expose name/username/avatar through a Graph read on the
    conversation participant (IGSID/PSID). Avatar URLs are temporary CDN
    links — `profile_fetched_at` drives a weekly refresh on inbound
    traffic so the inbox keeps showing a current picture.
    """

    __tablename__ = "contact_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    platform: Mapped[str] = mapped_column(String(20), index=True)
    # Phone number (whatsapp), IGSID (instagram) or PSID (facebook)
    contact_id: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Temporary CDN URL — never guaranteed long-lived; refresh when stale
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    profile_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "platform", "contact_id",
            name="uq_contact_profiles_identity",
        ),
    )


class WhatsAppQrCode(Base):
    """A locally generated click-to-chat QR, owned by one WhatsApp channel.

    Deliberately not Meta's `message_qrdls`: that endpoint needs the
    `whatsapp_business_management` permission, and a missing permission made
    the settings page show "Failed to fetch" with no way forward. The link is
    the canonical `https://wa.me/<number>?text=<message>`, which works for
    every connected number and never expires. The QR image itself is rendered
    in the browser from this link.
    """

    __tablename__ = "whatsapp_qr_codes"
    __table_args__ = (
        # The code is the list/delete key; scoped to the tenant so two tenants
        # can never collide on the same short code.
        UniqueConstraint(
            "tenant_id", "code", name="uq_whatsapp_qr_tenant_code"
        ),
        Index("ix_whatsapp_qr_channel", "channel_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: uuid.uuid4().hex
    )
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE")
    )
    code: Mapped[str] = mapped_column(String(16))
    prefilled_message: Mapped[str] = mapped_column(String(140))
    deep_link_url: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Lead(Base):
    """A customer the messaging loop is converting.

    One row per (channel, contact): the conversation identity is the key —
    a lead never requires a name or phone number to exist. Capture rides
    the reply LLM call (a trailing ``LEAD: {json}`` line, parsed for free)
    plus cheap deterministic parsing; the merge never overwrites a known
    field with an empty or lower-confidence value, and every captured
    field keeps its provenance in field_provenance.

    stage is the deterministic pipeline state — new -> qualified ->
    follow_up -> converted/lost. `qualified` means the captured category is
    sellable (wholesale/retail/booking/quote by default), not merely that the
    lead has a request; info and support leads stay `new` until they show a
    commercial signal. The engine moves it; the tenant can override to
    won/lost at any point. opt_out suppresses every scheduled action
    regardless of stage. thread_key is the unified-inbox thread identifier,
    so the UI can walk from the lead into the conversation.
    """

    __tablename__ = "leads"
    __table_args__ = (
        # Dashboard list scans (tenant, newest first) and the capture
        # step's open-lead lookup (channel, contact) — one index each.
        Index("ix_leads_tenant_created", "tenant_id", "created_at"),
        Index("ix_leads_channel_contact", "channel_id", "contact_id"),
        # Category filter + recency, the leads board's reporting query.
        Index("ix_leads_tenant_category", "tenant_id", "category", "created_at"),
        # "My leads" scans by owner; tenant first so it stays tenant-scoped.
        Index("ix_leads_tenant_assigned", "tenant_id", "assigned_to"),
        # Board sort: WHERE tenant_id=? ORDER BY priority DESC, updated_at DESC.
        # Stored (not derived in SQL) so this stays an index scan rather than
        # a full sort of the lead table. See lead_escalation.py.
        Index("ix_leads_tenant_priority", "tenant_id", "priority", "updated_at"),
        # Ticket identity. A lead IS the ticket record for WhatsApp; the lead
        # fields below are the sales qualification inside it.
        Index("ix_leads_tenant_ticket", "tenant_id", "ticket_number", unique=True),
        Index("ix_leads_tenant_ticket_status", "tenant_id", "ticket_status"),
        # ix_leads_pending_reminder is a partial index (WHERE
        # priority='important') and cannot be expressed in __table_args__.
        # It is registered as a PostgreSQL-only after_create hook below so a
        # models-only rebuild still gets it; SQLite skips it.
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id"), index=True
    )
    # Denormalized from the channel so the list can filter without a join.
    platform: Mapped[str] = mapped_column(String(20))
    # The platform's own contact addressing (IGSID / phone / PSID) — the
    # tenant-scoped conversation identity, never a global customer id.
    contact_id: Mapped[str] = mapped_column(String(64))
    contact_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    contact_username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # What the customer writes in — templates and localization key off it.
    language: Mapped[str] = mapped_column(String(16), default="en")
    # Buying intent, one of "buying" | "booking" | "quote" | "info".
    intent: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # The canonical lead label shown in every surface (inbox, lead card,
    # digest, escalation email): wholesale | retail | booking | quote |
    # support | info. Classification is one place (`lead_engine.detect_category`
    # plus the reply extraction); the surfaces only render the stored value.
    # `intent` above remains the raw buying signal and is never shown as a
    # label - it cannot express wholesale.
    category: Mapped[str | None] = mapped_column(
        Enum(
            "wholesale", "retail", "booking", "quote", "support", "info",
            name="lead_category",
        ),
        nullable=True,
    )
    # What they need, in the customer's own words.
    request: Mapped[str | None] = mapped_column(Text, nullable=True)
    # One-line UI summary (falls back to request in the API when unset).
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    stage: Mapped[str] = mapped_column(
        Enum("new", "qualified", "follow_up", "converted", "lost", name="lead_stage"),
        default="new",
    )
    # ── Ticket identity (the primary work object) ─────────────────────
    # Every lead is a ticket. The number is human-facing and stable; the
    # status is the work lifecycle, independent from the sales `stage`.
    ticket_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ticket_status: Mapped[str] = mapped_column(
        String(20), default="new", server_default="new", nullable=False
    )
    # whatsapp_support | whatsapp_sales | whatsapp_info | whatsapp_general
    ticket_kind: Mapped[str] = mapped_column(
        String(30), default="whatsapp_general",
        server_default="whatsapp_general", nullable=False,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # A phone number the customer TYPED (never the Meta sender identity,
    # which lives in contact_id). "stated" = validated shape only;
    # "verified" requires a real verification flow (nobody sets it yet).
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phone_status: Mapped[str] = mapped_column(
        Enum("stated", "verified", name="lead_phone_status"),
        default="stated",
    )
    # Deterministic opt-out (customer said stop / توقف). Kills every
    # pending and future scheduled action for this lead.
    opt_out: Mapped[bool] = mapped_column(Boolean, default=False)
    opt_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # {field: {value, confidence, source_message_id, at}} — provenance for
    # every extracted field, so a merge can refuse to downgrade.
    field_provenance: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Platform message id that first created the lead (provenance anchor).
    source_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Staleness guard for scheduled actions: the last inbound we had seen
    # when the action was armed. A different id at send time means the
    # customer replied since — the action is stale.
    last_inbound_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Mirror of the next scheduled follow-up's due_at (cheap UI badge).
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ── Escalation state ──────────────────────────────────────────────
    # Consecutive "AI replied, customer wrote again" cycles. This is the sole
    # input that ever moves `priority` — see lead_escalation.py, which is the
    # only writer of both, so the two cannot drift.
    ai_miss_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # "normal" | "important". Stored and indexed so the board can sort and
    # filter, and so the reminder sweep can query across tenants.
    priority: Mapped[str] = mapped_column(
        Enum("normal", "important", name="lead_priority"),
        default="normal", server_default="normal", nullable=False,
    )
    priority_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # NULL is terminal — "already reminded, or never armed" — NOT "not yet".
    escalation_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The holding line ("let me get my colleague help") has been delivered, so
    # a re-trigger never repeats it.
    handover_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Unified-inbox thread key, for the lead -> conversation deep link.
    thread_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # The human owner of this lead, mirrored from the conversation thread by
    # channels/assignment.py. Stored here as well so the leads board, digest
    # and escalation email do not need a join to answer "whose is this?".
    assigned_to: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    # ── WhatsApp opt-in (Meta requires a recorded basis before any template) ──
    # Set when the customer explicitly agrees to WhatsApp messages: the
    # Instagram bridge (they tapped and wrote), or an operator recording a
    # verbal/other agreement. NULL means "no basis" — templates are refused.
    whatsapp_opt_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # instagram_bridge | operator | import
    whatsapp_opt_in_source: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )
    # The inbound/template message that evidenced the consent, for an audit.
    whatsapp_opt_in_message_id: Mapped[str | None] = mapped_column(
        String(200), nullable=True
    )
    # Set on a lead that was consolidated into another channel's lead. An
    # Instagram lead that moves to WhatsApp keeps its row and its thread, but
    # the WhatsApp lead becomes the one the pipeline works — this pointer lets
    # the list, the digest and the merge code tell the two apart without
    # deleting history.
    merged_into_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LeadAction(Base):
    """One durable, scheduled follow-up for a lead.

    The database is the scheduler — no in-memory timers. A worker claims
    rows with a short lease and never holds a transaction across the Meta
    API call. guard_message_id (the inbound we were answering) is the
    staleness guard: if the thread's newest inbound differs at send time,
    the customer answered and the action cancels itself. Idempotency is
    structural: unique (lead, guard message, attempt) can only exist once,
    however many workers race to arm it.
    """

    __tablename__ = "lead_actions"
    __table_args__ = (
        UniqueConstraint(
            "lead_id", "guard_message_id", "attempt",
            name="uq_lead_actions_step",
        ),
        # The dispatcher's only scan: claimable rows, due first.
        Index("ix_lead_actions_due", "status", "due_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id"), index=True
    )
    channel_id: Mapped[str] = mapped_column(String(36))
    contact_id: Mapped[str] = mapped_column(String(64))
    platform: Mapped[str] = mapped_column(String(20))
    action_type: Mapped[str] = mapped_column(
        Enum("follow_up", name="lead_action_type"), default="follow_up"
    )
    status: Mapped[str] = mapped_column(
        Enum(
            "pending", "claimed", "sent", "cancelled", "failed",
            "ineligible", "ambiguous",
            name="lead_action_status",
        ),
        default="pending",
    )
    # 1-based: 1 = first nudge (minutes), 2 = second (~24h), 3 = final (~72h).
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    # The open question being chased + context for the template.
    question: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="en")
    guard_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Claim lease: a worker owns this row only until claimed_until.
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Why a send never happened: "opt_out", "window_closed", "stage_closed",
    # "answered", "attempt_cap", "guard_stale", ...
    ineligible_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # "transient" (backoff + retry) vs "permanent" (stop, actionable).
    error_category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Bounded transient retries per action — no unbounded background work.
    send_retries: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LeadDigestSend(Base):
    """One pending-leads digest, per tenant, per local calendar day.

    Exists so "email this tenant once a day" is enforced by the database rather
    than by a check-then-insert. Several workers can run the sweep and one can
    restart mid-send; with UNIQUE (tenant_id, digest_date) a second send is not
    a race to be guarded but an insert that cannot happen.

    digest_date is the tenant's LOCAL date. A tenant in Riyadh gets theirs on
    their morning, and "already sent today" stays one indexed lookup.
    """

    __tablename__ = "lead_digest_sends"
    __table_args__ = (
        UniqueConstraint("tenant_id", "digest_date", name="uq_lead_digest_sends_tenant_date"),
        Index("ix_lead_digest_sends_tenant_date", "tenant_id", "digest_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    digest_date: Mapped[date] = mapped_column(Date, nullable=False)
    # How many leads the email listed. Retained so a 0-lead send is visibly
    # wrong rather than a silent no-op.
    lead_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class AutoReplyConfig(Base):
    """Per-channel auto-reply settings (Phase 1: Google Reviews)."""

    __tablename__ = "auto_reply_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Tone preset: friendly, professional, apologetic, playful, ...
    tone: Mapped[str] = mapped_column(String(50), default="friendly")
    # Optional Databank linked for grounding replies in merchant knowledge
    databank_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # Ground customer-facing replies in the databank (retrieval per message,
    # not just the distilled profile card). Default ON: an empty databank
    # retrieves nothing, so the switch only matters once there is content.
    databank_grounding: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    # Reviews with rating below this are queued for human approval, not auto-posted
    min_rating_auto: Mapped[int] = mapped_column(Integer, default=4)
    # "auto" = post above min_rating_auto, queue below.
    # "approval" = every reply waits for human approval.
    approval_mode: Mapped[str] = mapped_column(
        Enum("auto", "approval", name="reply_approval_mode"), default="approval"
    )
    # When a reviewer edits a review we already answered, the follow-up
    # reply waits for human approval by default. True = the follow-up may
    # auto-post, through the same gates as a fresh reply (approval_mode
    # "auto" + rating at/above min_rating_auto).
    edited_review_autopost: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    # Free-text brand voice / house rules injected into every reply prompt
    custom_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    # LLM model id (provider catalog id, e.g. "groq:openai/gpt-oss-120b").
    # NULL = tenant default, resolved from the admin-managed enabled
    # models at generation time. Never a hardcoded provider default.
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Arabic dialect code (review_engine.dialects catalog) or "auto".
    dialect: Mapped[str] = mapped_column(String(30), default="auto")
    # Reply language policy: match the review, or force en/ar.
    reply_language: Mapped[str] = mapped_column(String(10), default="match")
    # Promotional toggles — all default OFF (historical no-promo behavior).
    promo_product_mentions: Mapped[bool] = mapped_column(Boolean, default=False)
    promo_links: Mapped[bool] = mapped_column(Boolean, default=False)
    promo_only_relevant: Mapped[bool] = mapped_column(Boolean, default=True)
    promo_max_ctas: Mapped[int] = mapped_column(Integer, default=1)
    # Offer needs-attention reviewers a wa.me deep link (prefilled with the
    # issue's handoff code) in the public reply, so the WhatsApp assistant
    # greets them with the ticket already known. The link publishes the
    # tenant's WhatsApp number on the listing, so this is opt-out — default ON
    # because the recovery loop is the point, OFF for tenants who must not
    # publish the line.
    handoff_link_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    # Lifetime of a handoff code (days). The wa.me link carries the code as
    # its `text` payload, so expiring the code also expires the link: a stale
    # review reply stops attaching a customer to a ticket months later.
    # Clamped to [1, 30] in review_engine.handoff; default 1 day.
    handoff_code_ttl_days: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1"
    )
    # Polling lease (atomic claim across worker instances)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    polling_locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class VerificationRecord(Base):
    """Sayvors-side verification request state for a Google channel."""

    __tablename__ = "channel_verifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), unique=True, index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="unstarted")
    # Google's resource name for the latest PENDING verification:
    # locations/{location}/verifications/{verification}. Required to complete
    # it with the PIN the merchant received.
    provider_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    contact_target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )


class BusinessService(Base):
    """Merchant services managed for one connected Google channel."""

    __tablename__ = "channel_services"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(120), default="Custom")
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_offered: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(30), default="custom")
    # Whether the merchant chose this service for their profile.
    #
    # Google-declared rows (source="google") are the CATEGORY's service types
    # — every software company could offer "Data center management", but
    # Google does not list it for this business until the merchant declares
    # it. Undeclared rows are suggestions; declared rows are published to
    # Google as serviceItems and are what the AI may quote as ground truth.
    declared: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )


class ReviewReply(Base):
    """A (candidate or posted) reply to a Google review."""

    __tablename__ = "review_replies"
    # list_review_replies filters by channel + status and orders by created_at
    # DESC. The single-column channel index still forces a sort over every
    # reply on a busy listing; this keeps that page flat as history grows.
    __table_args__ = (
        Index("ix_review_replies_channel_created", "channel_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    # Google review resource name: accounts/{a}/locations/{l}/reviews/{r}
    review_id: Mapped[str] = mapped_column(String(500), index=True)
    rating: Mapped[int] = mapped_column(Integer)
    review_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reply_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        # "approved" = merchant approved a draft that has not been confirmed
        # as posted yet (kept for rows created before native publishing).
        Enum("posted", "pending_approval", "failed", "rejected", "approved",
             name="review_reply_status"),
        default="pending_approval",
    )
    # Google's moderation state for this reply (ReviewReplyState, live
    # 2026-04-01): "pending" | "approved" | "rejected" | None (unknown/legacy).
    # Distinct from `status`, which is Sayvors' own work lifecycle — a reply
    # Sayvors calls "posted" can still be waiting on Google's moderation.
    google_reply_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # How many times a draft has been generated for this review
    # (1 = first draft; regenerate/retry/resume increments it).
    generation_attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set when the row is adopted from a reply Google already shows. Identifies
    # the provider-side reply so a later poll can tell "same reply" from "the
    # business edited it directly in the Google Business Profile".
    reply_external_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    # When that live reply was published, per the provider. Distinct from
    # created_at, which is when Sayvors first learned about the row.
    replied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class RegenerationUsage(Base):
    """Durable per-tenant daily counter for manual reply regenerations.

    One row per (tenant_id, usage_date). The DB is the source of truth (not
    Redis) so a redeploy never silently resets a plan quota. The unique
    index on (tenant_id, usage_date) is the race boundary: concurrent
    regenerations upsert, never twin rows.
    """

    __tablename__ = "regeneration_usage"
    __table_args__ = (
        Index("ix_regeneration_usage_tenant_date", "tenant_id", "usage_date", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    usage_date: Mapped[date] = mapped_column(Date)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ReviewIssue(Base):
    """A classified Google review — issue, subcategory, intent, sentiment,
    priority, status. One row per review that we have parsed.

    This is the atom we later hang the WhatsApp handoff off of. It also lets
    the phone-friendly 'Status: Review' state exist at all — the dashboard can
    show the state of every customer-facing issue without reopening review
    threads.

    primary_category is one of the 12 fixed choices defined in
    review_engine/issues.py. subcategory is tenant-defined (per industry list)
    with 'other' as fallback. subcategory_detail is free text when a tenant
    wants a richer record.
    """

    __tablename__ = "review_issues"
    __table_args__ = (
        # The public wa.me prefill carries no tenant id, so a handoff code
        # must be globally unique. ensure_handoff_code() relies on this index
        # to catch the rare random collision and retry; without it a duplicate
        # can be written and resolve_inbound() would raise MultipleResultsFound.
        Index("ix_review_issues_handoff_code", "handoff_code", unique=True),
        # Ticket numbers are sequential per tenant. The advisory lock is the
        # primary guard; this unique index is the database backstop.
        Index(
            "ix_review_issues_tenant_ticket",
            "tenant_id",
            "ticket_number",
            unique=True,
        ),
        # Ticket queue scans: tenant + status / priority / review.
        Index("ix_review_issues_tenant_status", "tenant_id", "status"),
        Index("ix_review_issues_tenant_priority", "tenant_id", "priority"),
        # "My tickets" scans by owner.
        Index("ix_review_issues_tenant_assigned", "tenant_id", "assigned_to"),
        Index("ix_review_issues_tenant_review_id", "tenant_id", "review_id"),
        # One issue per review per channel. Backstop for the cross-replica
        # race in _handle_fetched_review; the losing insert raises IntegrityError.
        Index("uq_review_issues_channel_review", "channel_id", "review_id", unique=True),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    channel_id: Mapped[str] = mapped_column(String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True, nullable=False)
    review_reply_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("review_replies.id", ondelete="CASCADE"), nullable=True, index=True)
    review_id: Mapped[str] = mapped_column(String(500), index=True, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    primary_category: Mapped[str] = mapped_column(String(60), nullable=False, default="other", server_default="other")
    subcategory: Mapped[str] = mapped_column(String(100), nullable=False, default="other", server_default="other")
    subcategory_detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Defaults must be members of review_engine.classification.INTENTS /
    # SENTIMENTS — "question"/"neutral" are not, and a row holding either would
    # fail ReviewClassification.validate().
    intent: Mapped[str] = mapped_column(String(40), nullable=False, default="ask_question", server_default="ask_question")
    sentiment: Mapped[str] = mapped_column(String(20), nullable=False, default="mixed", server_default="mixed")
    priority: Mapped[str] = mapped_column(String(10), nullable=False, default="normal", server_default="normal")
    needs_attention: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False, index=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="new", server_default="new")
    # The teammate who owns this ticket. NULL = nobody picked it up yet, which
    # is the state every escalated review starts in. Written by the reviews
    # router through channels/assignment.py so the same person is validated
    # against the same channel-access rules as an inbox assignment.
    assigned_to: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    reviewer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    review_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    extractor_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Sequential per tenant, assigned by review_engine.tickets.persist_issue
    # only to issues that need attention. NULL for praise / neutral chatter, so
    # a ticket number always means "a human owes this customer something".
    # Unique per (tenant_id, ticket_number) -- NULLs do not collide in Postgres
    # or SQLite unique indexes, so unnumbered issues stack freely.
    ticket_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Six characters from CODE_ALPHABET. Globally unique (ix_review_issues_
    # handoff_code) because the public wa.me prefill carries no tenant id.
    handoff_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # When the code (and therefore the wa.me link that prefills it) stops
    # resolving. NULL = legacy row minted before TTLs existed: never expires.
    handoff_code_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Single-use redemption: when a code was first spent (NULL = unused).
    # A screenshot taken after redemption is worthless. The wamid of the
    # spending message is recorded so a Meta webhook redelivery of the SAME
    # message still resolves (replay carve-out), while a replay from anyone
    # else is rejected.
    handoff_code_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    handoff_code_used_by_wamid: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def summary_line(self) -> str:
        """One-line ticket summary for a returning customer's short-circuit reply."""
        tag = self.primary_category.replace("_", " ").title()
        return tag if not self.summary else f"{tag} -- {self.summary}"


class HandoffLink(Base):
    """Permanent code → tenant map behind the public short review link.

    ``ReviewIssue.handoff_code`` is rotated in place when it expires, so a
    public review reply printed with the old code would otherwise carry a
    token that matches nothing. A review reply never expires, so its link
    must not either: this table is append-only and rotation only ever adds
    rows. ``code`` is the same non-secret 6-8 character token (globally
    random); ``tenant_id`` is who the chat belongs to; ``issue_id`` is kept
    for support and audit only.
    """

    __tablename__ = "handoff_links"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    issue_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )





class WhatsAppThreadState(Base):
    """Per-conversation stats for one WhatsApp customer.

    A thread is (channel, contact_phone) — the same key the inbox groups on.
    The consumer refreshes `language` and `confused` from a small classifier
    call on every inbound message; `awaiting_since`/`followup_sent` drive the
    ONE gentle follow-up when the AI asked the customer something and they
    went quiet. `followup_sent=True` guarantees a second nudge is never sent
    until the user replies (which resets both fields).
    """

    __tablename__ = "whatsapp_thread_states"
    __table_args__ = (
        UniqueConstraint("channel_id", "contact_phone", name="uq_wa_thread_channel_phone"),
        # Explicit names so a models-only rebuild matches the migrated
        # database (its indexes were created as ix_wa_thread_states_*).
        Index("ix_wa_thread_states_channel_id", "channel_id"),
        Index("ix_wa_thread_states_contact_phone", "contact_phone"),
        Index("ix_wa_thread_states_contact_phone_hash", "contact_phone_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channels.id", ondelete="CASCADE")
    )
    # get_or_create_thread_state() returns None before constructing a row when
    # the phone is missing, so every persisted row has one. The migrated
    # column is NOT NULL; the model must say the same.
    contact_phone: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Customer's language as detected from their own words ("en", "ar",
    # "ur", "ps", "hi", "bn", ...). Drives the voice-note language.
    language: Mapped[str] = mapped_column(String(16), default="en")
    # Language the customer picked on the first-contact buttons. Set once and
    # enforced: the model answers only in it and voice notes are synthesised
    # in it, even if a later message is written in another language.
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confused: Mapped[bool] = mapped_column(Boolean, default=False)
    confused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set when the AI's reply asked the customer something; cleared the
    # moment any inbound message from the contact arrives.
    awaiting_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    followup_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


# The escalation sweep is the only cross-tenant query in the feature; without
# this partial index it scans every lead row. Registered here (not in
# __table_args__) because SQLite cannot express a partial index.
register_postgres_index_ddl(
    Lead.__table__,
    [
        "CREATE INDEX IF NOT EXISTS ix_leads_pending_reminder "
        "ON leads (escalation_reminder_at) WHERE priority = 'important'"
    ],
    names=["ix_leads_pending_reminder"],
)


class ConnectImportSession(Base):
    """One durable first-connect import for a tenant.

    The modal is not a frontend timer: this row owns the fetch/generate/publish
    lifecycle so closing the modal or reloading the page resumes exactly where
    the worker left off.
    """

    __tablename__ = "connect_import_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    # queued | fetching | awaiting_scope | generating | ready | publishing | completed | failed
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    # 30 / 180 / 365 / 0 (all time). Only controls automatic draft generation.
    scope_days: Mapped[int] = mapped_column(Integer, default=180)
    # P2: no_drafts | new_only | shorter_period — explicit choice before drafting.
    draft_choice: Mapped[str | None] = mapped_column(String(24), nullable=True)
    total_locations: Mapped[int] = mapped_column(Integer, default=0)
    fetched_locations: Mapped[int] = mapped_column(Integer, default=0)
    total_reviews: Mapped[int] = mapped_column(Integer, default=0)
    fetched_reviews: Mapped[int] = mapped_column(Integer, default=0)
    total_drafts: Mapped[int] = mapped_column(Integer, default=0)
    drafts_ready: Mapped[int] = mapped_column(Integer, default=0)
    drafts_failed: Mapped[int] = mapped_column(Integer, default=0)
    # Crash-safe worker lease. Expired leases are reclaimable.
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ConnectImportItem(Base):
    """One review inside a connect import session."""

    __tablename__ = "connect_import_items"
    __table_args__ = (
        UniqueConstraint(
            "session_id", "channel_id", "review_id",
            name="uq_connect_import_session_review",
        ),
        Index("ix_connect_import_items_session_status", "session_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("connect_import_sessions.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True
    )
    review_id: Mapped[str] = mapped_column(String(500), index=True)
    location_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rating: Mapped[int] = mapped_column(Integer, default=5)
    review_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # pending | generating | draft_ready | already_replied | outside_scope |
    # failed | published | publish_failed | removed
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    # Draft row in review_replies. Kept until publish so the draft survives a
    # closed modal and appears in Outbox.
    reply_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("review_replies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ConnectImportEvent(Base):
    """Append-only, plain-language progress feed for the connect import modal.

    The modal shows more than a percentage: reviews found, replies ready,
    locations finished and posting results. Keeping the feed in the database
    means closing and reopening the modal (or reloading) preserves the same
    chronological story for every worker that touched the session.
    """

    __tablename__ = "connect_import_events"
    __table_args__ = (
        Index("ix_connect_import_events_session_created", "session_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("connect_import_sessions.id", ondelete="CASCADE"), index=True
    )
    # info | success | warning | error
    level: Mapped[str] = mapped_column(String(16), default="info")
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class XOAuthTransaction(Base):
    """Server-side X OAuth state: tenant binding, PKCE verifier, one-time use.

    The browser carries only an opaque ``state``; the verifier and the tenant
    live here, hashed and expiring, so a crafted callback URL can neither
    choose the tenant nor replay a finished connect.
    """

    __tablename__ = "x_oauth_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_verifier: Mapped[str] = mapped_column(String(128))
    # sha256 of the nonce in the initiating browser's cookie; the callback must
    # present it or the state could be planted on someone else's browser.
    browser_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

class XWebhookEvent(Base):
    """One raw XAA delivery, kept for replay and debugging.

    ``event_uuid`` is X's delivery id and is unique: X retries and can deliver
    duplicates, so the unique index is what makes ingestion idempotent.
    """

    __tablename__ = "x_webhook_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    event_uuid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class XActivitySubscription(Base):
    """One X Activity API subscription per (channel, event type)."""

    __tablename__ = "x_activity_subscriptions"
    __table_args__ = (
        UniqueConstraint("channel_id", "event_type", name="uq_x_activity_channel_event"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(String(36), index=True)
    subscription_id: Mapped[str] = mapped_column(String(64), unique=True)
    event_type: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

class XMention(Base):
    """One Post that mentions, replies to, quotes or reposts this account.

    Kept apart from ChannelMessage on purpose: a public mention is not a
    private conversation, and its reply is a public Post with a draft-first
    approval flow. ``(channel_id, post_id)`` is unique so webhook retries,
    polling backfill and the two paths overlapping can never twin a row.
    """

    __tablename__ = "x_mentions"
    __table_args__ = (
        UniqueConstraint("channel_id", "post_id", name="uq_x_mentions_channel_post"),
        Index("ix_x_mentions_channel_created", "channel_id", "created_at"),
        Index("ix_x_mentions_channel_status", "channel_id", "status"),
        Index(
            "ix_x_mentions_action_cap",
            "channel_id", "action_status", "action_started_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(String(36), index=True)
    post_id: Mapped[str] = mapped_column(String(64))
    author_id: Mapped[str] = mapped_column(String(64))
    author_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    author_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    # mention | reply | quote | repost
    kind: Mapped[str] = mapped_column(String(16), default="mention")
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    in_reply_to_post_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    referenced_post_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    # new -> drafted -> sending -> sent | discarded. ``sending`` is claimed
    # atomically so two workers can never post the same reply twice.
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    draft_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    reply_post_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Autopilot outcome for this mention. The decision is stored before any
    # action runs and action_status is claimed atomically, so a redelivery,
    # a poll overlap or two workers can never act on the same mention twice.
    # decision: like | reply | like_reply | bookmark | none | escalate
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decision_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # NULL = not decided; running -> done | failed | skipped | dry_run
    action_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    liked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When Autopilot claimed this row for a like/reply/bookmark. Both caps
    # count done/running rows by this timestamp; manual replies stay outside
    # the automated action meter.
    action_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    action_error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class XAutomationSettings(Base):
    """Per-X-channel Autopilot switches for mention automation.

    Auto Pilot in the profile menu flips ``enabled`` for every X channel
    (alongside the Google channels it already covers); the X hub Settings tab
    exposes the granular switches. Defaults are the safe side of the product:
    replies and likes only on clearly-classified mentions (min_confidence),
    and a daily cap so one viral mention cannot spend a tenant's month.
    """

    __tablename__ = "x_automation_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    auto_like: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    auto_reply: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # When true the decision is recorded but nothing is sent/liked.
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.75, server_default="0.75")
    daily_action_cap: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    hourly_action_cap: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class XUsageDaily(Base):
    """One row per (tenant, day, metered action): the X money counter.

    X bills the Sayvors app owner per call, so every X API action is counted
    here BEFORE the call is made (see channels/x/budget.reserve), and the
    monthly total is the sum of the day rows. The primary key is the lock:
    reserving takes the row FOR UPDATE inside a transaction, so concurrent
    workers can never both spend the last unit of a tenant's monthly cap.
    Days (not months) keep rows small and let an admin see the trend; the
    month sum reads one indexed range (tenant, action, day).
    """

    __tablename__ = "x_usage_daily"
    __table_args__ = (
        # Month-sum + admin rollups scan (tenant, action) over a day range.
        Index("ix_x_usage_tenant_action_day", "tenant_id", "action", "day"),
    )

    tenant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    # Meter key from channels/x/budget.ACTION_SPECS (dm_create, post_create…).
    action: Mapped[str] = mapped_column(String(32), primary_key=True)
    units: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    # Estimated X bill for these units, in micro-USD (1e-6 USD), so money sums
    # stay exact integers: units * COSTS_USD[action] * 1_000_000.
    cost_micro_usd: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc), nullable=False,
    )
