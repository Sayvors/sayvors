from datetime import datetime, timezone
import uuid

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ...database import Base


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    model: Mapped[str] = mapped_column(String(100), default="gpt-4")
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    conversation = relationship("Conversation", back_populates="messages")


class ProviderConfig(Base):
    """DB-backed LLM provider key (Fernet-encrypted), managed from admin.

    The database is the single source of truth — env vars are never read.
    enabled=False is a kill-switch even when a key exists.
    """

    __tablename__ = "llm_provider_configs"

    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ModelConfig(Base):
    """Per-model admin curation (test-first workflow) + custom definitions.

    A row exists once an admin touches the model. Columns:
    - enabled / tested_ok / tested_at: curation, applies to catalog AND custom.
    - display_name / provider / api_model / context_window / max_output /
      supports_stream: set ONLY for admin-added custom models. NULL means
      "this is a catalog model, definition lives in code".
    """

    __tablename__ = "llm_model_configs"

    model_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tested_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Custom-model definition (NULL = catalog model, defined in code).
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    api_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    api_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_output: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supports_stream: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Catalog models read this from code (ModelInfo.supports_vision). Custom
    # models set it explicitly; NULL means "no vision support declared".
    supports_vision: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LLMUsageEvent(Base):
    """One metered LLM call — per tenant, per model, with tokens + latency.

    Written fire-and-forget by LLMProvider.complete(); never blocks generation.
    Powers tenant usage dashboards and admin metering.
    """

    __tablename__ = "llm_usage_events"
    __table_args__ = (
        # Tenant monthly finance and usage summaries filter by tenant + time;
        # voice/admin overviews filter by purpose + time. Separate single
        # column indexes still exist, but at millions of rows these composite
        # paths avoid scanning the whole tenant history.
        Index("ix_llm_usage_events_tenant_created", "tenant_id", "created_at"),
        Index("ix_llm_usage_events_purpose_created", "purpose", "created_at"),
        # Pending-row crash recovery sweeps status + age.
        Index("ix_llm_usage_events_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    model_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    api_model: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    channel_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Billing link: the actual charge (USD cents) and the durable hold row.
    # cost_cents is duplicated from the ledger so a lost settle can be
    # recovered from the usage row by the hold reaper.
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)
    # Sayvors Credits accounting (exact, per call). Money is stored in
    # micro-USD integers (1e-6 dollars); credits in micro-SC (1e-6 SC).
    provider_cost_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0)
    infrastructure_cost_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0)
    delivery_cost_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0)
    charge_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0)
    credits_micro: Mapped[int] = mapped_column(BigInteger, default=0)
    margin_bp: Mapped[int] = mapped_column(Integer, default=0)
    sc_per_usd: Mapped[int] = mapped_column(Integer, default=0)
    pricing_version: Mapped[str] = mapped_column(String(16), default="v1.0")
    ledger_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )
