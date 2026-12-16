"""Personal MCP access tokens: one row per connector a tenant creates.

The raw token is shown once at creation and never stored - only its SHA-256
hash and a short prefix (for the UI to recognise a token). A revoked token is
kept for the audit trail but never accepts a request again.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, Text, text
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
    resource: Mapped[str] = mapped_column(String(500))
    refresh_token_hash: Mapped[str] = mapped_column(String(64))
    refresh_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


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
