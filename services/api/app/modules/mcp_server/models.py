"""Personal MCP access tokens: one row per connector a tenant creates.

The raw token is shown once at creation and never stored - only its SHA-256
hash and a short prefix (for the UI to recognise a token). A revoked token is
kept for the audit trail but never accepts a request again.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, String, text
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
