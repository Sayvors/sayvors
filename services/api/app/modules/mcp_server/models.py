"""Personal MCP access tokens: one row per connector a tenant creates.

The raw token is shown once at creation and never stored - only its SHA-256
hash and a short prefix (for the UI to recognise a token). A revoked token is
kept for the audit trail but never accepts a request again.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class McpToken(Base):
    __tablename__ = "mcp_tokens"
    __table_args__ = (
        Index("uq_mcp_tokens_hash", "token_hash", unique=True),
        Index("ix_mcp_tokens_tenant", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    # Human label: "ChatGPT", "Claude Desktop", "Gemini", ...
    name: Mapped[str] = mapped_column(String(80))
    # First characters of the raw token, so a tenant can tell two apart.
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64))
    # Space-separated scopes granted to this connector token. Defaults to
    # read-only so every pre-scope token keeps its existing capability.
    scopes: Mapped[str] = mapped_column(
        String(200), default="sayvors:read", server_default="sayvors:read"
    )
    # Optional channel/location restriction. NULL = all locations (legacy
    # behaviour); a non-empty list of owned channel ids limits every MCP tool
    # and resource for this token to those branches/channels.
    channel_scope: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class McpOAuthClient(Base):
    """A dynamically registered MCP OAuth client (Muse, ChatGPT, Claude...).

    Public clients (``token_endpoint_auth_method='none'``) authenticate with
    PKCE only; confidential clients also carry a one-time-shown secret hash.
    Redirect URIs are exact-match registered, never inferred.
    """

    __tablename__ = "mcp_oauth_clients"
    __table_args__ = (
        Index("ix_mcp_oauth_clients_created", "created_at"),
    )

    client_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    client_name: Mapped[str] = mapped_column(String(120))
    redirect_uris: Mapped[list] = mapped_column(JSON, default=list)
    token_endpoint_auth_method: Mapped[str] = mapped_column(
        String(32), default="none", server_default="none"
    )
    client_secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class McpOAuthCode(Base):
    """Short-lived, single-use OAuth authorization code (hash stored only)."""

    __tablename__ = "mcp_oauth_codes"
    __table_args__ = (
        Index("uq_mcp_oauth_codes_hash", "code_hash", unique=True),
        Index("ix_mcp_oauth_codes_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    code_hash: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str] = mapped_column(String(80), index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str] = mapped_column(String(36))
    redirect_uri: Mapped[str] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(128))
    scopes: Mapped[str] = mapped_column(String(200), default="sayvors:read")
    channel_scope: Mapped[list | None] = mapped_column(JSON, nullable=True)
    resource: Mapped[str] = mapped_column(String(500))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class McpOAuthConnection(Base):
    """One user+client authorization grant; owns the rotating refresh token."""

    __tablename__ = "mcp_oauth_connections"
    __table_args__ = (
        Index("uq_mcp_oauth_connections_refresh_hash", "refresh_token_hash", unique=True),
        Index("ix_mcp_oauth_connections_tenant", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    client_id: Mapped[str] = mapped_column(String(80), index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str] = mapped_column(String(36))
    scopes: Mapped[str] = mapped_column(String(200), default="sayvors:read")
    channel_scope: Mapped[list | None] = mapped_column(JSON, nullable=True)
    resource: Mapped[str] = mapped_column(String(500))
    refresh_token_hash: Mapped[str] = mapped_column(String(64))
    refresh_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class McpToolCall(Base):
    """One audit row per MCP tool invocation.

    Tenant-scoped (``tenant_id``) so workspace export/purge includes it. Only
    bounded, redacted argument summaries are kept: ids, filters, limits and
    numeric windows - never review/message bodies or credentials. Read tools
    audit best-effort; draft/write/publish tools persist in the action
    transaction so an unaudited action can never succeed.
    """

    __tablename__ = "mcp_tool_calls"
    __table_args__ = (
        Index("ix_mcp_tool_calls_tenant_created", "tenant_id", "created_at"),
        Index("ix_mcp_tool_calls_tool_created", "tool_name", "created_at"),
        Index("ix_mcp_tool_calls_credential_created", "credential_id", "created_at"),
        # Retention sweeps delete by age across tenants; a single-column index
        # keeps the batched cutoff lookup off a full table scan.
        Index("ix_mcp_tool_calls_created", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36))
    # pat | oauth | direct (direct = in-process call without a credential,
    # e.g. tests invoking the tool function with only tenant context).
    credential_kind: Mapped[str] = mapped_column(String(16), default="direct")
    credential_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    client_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tool_name: Mapped[str] = mapped_column(String(80))
    scope_used: Mapped[str] = mapped_column(String(40))
    args: Mapped[dict] = mapped_column(JSON, default=dict)
    # ok | denied | error
    status: Mapped[str] = mapped_column(String(12), default="ok")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    result_chars: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Reserved for Phase 2/3 approval-request tools: links the audit row to
    # the draft/approval record it created.
    approval_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class McpApprovalRequest(Base):
    """One agent-prepared draft/approval request created by a draft tool.

    Customer-visible draft text lives encrypted in ``payload_encrypted`` as a
    JSON document; ``target`` holds only non-sensitive ids/keys for rendering
    links and permission checks. Draft tools may create rows but can never
    approve or execute them - only a logged-in Sayvors user with the matching
    domain permission can decide. Phase 2 records the decision only; external
    send/publish execution ships in Phase 3.
    """

    __tablename__ = "mcp_approval_requests"
    __table_args__ = (
        Index("ix_mcp_approval_requests_tenant_status", "tenant_id", "status", "created_at"),
        Index("ix_mcp_approval_requests_tenant_kind", "tenant_id", "kind", "created_at"),
        Index(
            "ix_mcp_approval_requests_status_started",
            "status",
            "execution_started_at",
        ),
        Index(
            "uq_mcp_approval_requests_idempotency",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        # Server-side default dedupe for callers that omit idempotency_key:
        # one active request per tenant/content fingerprint. Terminal rows
        # leave the index so a legitimately repeated later action can create
        # a fresh request.
        Index(
            "uq_mcp_approval_requests_active_dedupe",
            "tenant_id",
            "dedupe_hash",
            unique=True,
            postgresql_where=text(
                "status IN ('pending', 'approved', 'queued', 'executing') "
                "AND idempotency_key IS NULL AND dedupe_hash IS NOT NULL"
            ),
            sqlite_where=text(
                "status IN ('pending', 'approved', 'queued', 'executing') "
                "AND idempotency_key IS NULL AND dedupe_hash IS NOT NULL"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    # dm_reply | comment_reply | mention_reply | review_request |
    # content_calendar | campaign_pack (review replies use ReviewReply/Outbox)
    kind: Mapped[str] = mapped_column(String(32))
    target: Mapped[dict] = mapped_column(JSON, default=dict)
    payload_encrypted: Mapped[str] = mapped_column(Text)
    # pending | approved | queued | rejected | executing | executed | failed | cancelled
    status: Mapped[str] = mapped_column(String(16), default="pending")
    scope_required: Mapped[str] = mapped_column(String(40), default="sayvors:draft")
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # SHA-256 fingerprint of (kind, target, payload, execution_kind, scope),
    # used to dedupe identical active requests even when the caller sends no
    # explicit idempotency key. NULL on rows created before this column existed.
    dedupe_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_kind: Mapped[str] = mapped_column(String(16), default="direct")
    created_by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by_client_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Snapshot of the creating credential's location scope (NULL = unrestricted)
    # so execution policy is preserved even after a token scope changes/revokes.
    requester_channel_scope: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Non-null only for Phase 3 action requests (request-only tools). Legacy
    # Phase 2 drafts keep this NULL so approval can never auto-execute them.
    execution_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    execution_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    execution_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Last heartbeat from the executor running this claim. ``execution_started_at``
    # stays the original claim time; stale recovery uses whichever is later so
    # a live but slow provider call is not mistaken for a dead worker.
    execution_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_ref: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class McpExecutionEffect(Base):
    """Durable marker for one approved MCP action's external effect.

    The row is inserted and committed BEFORE the executor invokes the action
    handler. A recovered stale claim that finds ``succeeded`` replays the
    stored result without calling the provider again; one that finds
    ``started`` fails closed with an outcome-unknown error instead of
    double-sending to a provider that has no idempotency key. ``request_id``
    is the primary key, so two concurrent attempts can never both claim the
    effect.
    """

    __tablename__ = "mcp_execution_effects"

    request_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("mcp_approval_requests.id", ondelete="CASCADE"),
        primary_key=True,
    )
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    kind: Mapped[str] = mapped_column(String(32))
    # started | succeeded
    status: Mapped[str] = mapped_column(String(12), default="started", server_default="started")
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class McpApprovalEvent(Base):
    """Append-only audit trail for one approval request's transitions."""

    __tablename__ = "mcp_approval_events"
    __table_args__ = (
        Index("ix_mcp_approval_events_request_created", "request_id", "created_at"),
        Index("ix_mcp_approval_events_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    request_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mcp_approval_requests.id", ondelete="CASCADE"), index=True
    )
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    # created | edited | approved | queued | auto_approved | rejected | cancelled | executing | requeued | executed | failed
    action: Mapped[str] = mapped_column(String(24))
    # mcp | user | system | autopilot
    actor_kind: Mapped[str] = mapped_column(String(16), default="system")
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class McpChartArtifact(Base):
    """Stored PNG rendered by sayvors_create_chart.

    The inline image is delivered directly in the MCP tool result; this row
    backs the short-lived signed download URL and bounded retention cleanup.
    """

    __tablename__ = "mcp_chart_artifacts"
    __table_args__ = (
        Index("ix_mcp_chart_artifacts_tenant_created", "tenant_id", "created_at"),
        Index("ix_mcp_chart_artifacts_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    chart_type: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(160), default="")
    mime_type: Mapped[str] = mapped_column(String(32), default="image/png")
    storage_bucket: Mapped[str] = mapped_column(String(120))
    storage_filename: Mapped[str] = mapped_column(String(80))
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int] = mapped_column(Integer, default=1200)
    height: Mapped[int] = mapped_column(Integer, default=750)
    spec_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class McpOAuthAccessToken(Base):
    """Opaque MCP bearer access token issued from an OAuth connection."""

    __tablename__ = "mcp_oauth_access_tokens"
    __table_args__ = (
        Index("uq_mcp_oauth_access_tokens_hash", "token_hash", unique=True),
        Index("ix_mcp_oauth_access_tokens_connection", "connection_id"),
        Index("ix_mcp_oauth_access_tokens_tenant", "tenant_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    token_hash: Mapped[str] = mapped_column(String(64))
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mcp_oauth_connections.id", ondelete="CASCADE")
    )
    client_id: Mapped[str] = mapped_column(String(80))
    tenant_id: Mapped[str] = mapped_column(String(36))
    user_id: Mapped[str] = mapped_column(String(36))
    scopes: Mapped[str] = mapped_column(String(200), default="sayvors:read")
    resource: Mapped[str] = mapped_column(String(500))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
