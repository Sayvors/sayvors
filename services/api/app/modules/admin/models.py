"""Platform admin operator accounts and audit log.

Replaces the single shared admin password with named operator accounts, each
with its own bcrypt-hashed password, role, and active flag. Every mutation
against /api/v1/admin/* is recorded in admin_audit_logs for accountability.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...database import Base


class PlatformOperator(Base):
    __tablename__ = "platform_operators"
    __table_args__ = (
        # The migrated table has a UNIQUE constraint on username
        # (platform_operators_username_key) plus this plain index. Declaring
        # both keeps a models-only rebuild identical to the migration chain.
        Index("ix_platform_operators_username", "username"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="operator", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PlatformConfig(Base):
    """Single admin-owned row of platform-wide AI/vision settings."""

    __tablename__ = "platform_config"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default="default")
    # "provider:model" catalog id used for the banner/promotion photo check.
    # Empty disables the multimodal verdict (rule-based check only).
    banner_vision_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Optional plain-text model that reads the rule measurements (and the
    # vision verdict, when present) and writes the final suitability call.
    # Any enabled model qualifies; NULL keeps the built-in weighted scoring.
    banner_decision_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Days after a paid term's period_end before plan access stops. Covers a
    # late wire transfer without letting a lapsed tenant ride free. Admin-owned
    # and DB-backed so changing it needs no deploy.
    subscription_grace_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PurgedAccount(Base):
    """Trace of an account the platform removed without the owner asking.

    Unverified accounts are deleted after a grace period so they cannot
    accumulate or be mailed. The row keeps the address, signup time and a small
    metadata snapshot for support/audit; it is not a user and never receives
    email. `tenant_id` columns deliberately do not exist so a tenant purge
    cannot delete this table (it is also in admin.tenant_ops._SYSTEM_TABLES).
    """

    __tablename__ = "purged_accounts"
    __table_args__ = (
        Index("ix_purged_accounts_email", "email"),
        Index("ix_purged_accounts_purged_at", "purged_at"),
    )

    # The original users.id. A new signup gets a new id, so this stays unique.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(320))
    first_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reason: Mapped[str] = mapped_column(String(32), default="unverified")
    # pending | purged | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    signed_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    metadata_json: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=sa_text("'{}'")
    )


class AdminNotification(Base):
    """In-app notification for platform operators.

    `operator_id` NULL = broadcast (visible to every admin). Kinds:
    request (billing/plan), error (delivery/system), finance, system.
    """

    __tablename__ = "admin_notifications"
    __table_args__ = (
        Index("ix_admin_notifications_operator_read_created", "operator_id", "read_at", "created_at"),
        Index("ix_admin_notifications_created", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    operator_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("platform_operators.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(24), default="system", index=True)
    severity: Mapped[str] = mapped_column(String(12), default="info")
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    href: Mapped[str | None] = mapped_column(String(300), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    operator_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("platform_operators.id", ondelete="SET NULL"), nullable=True, index=True
    )
    operator_username: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(256))
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


class EnterpriseRequestRecipient(Base):
    """Sales inboxes that are emailed when a tenant requests Enterprise.

    Platform-level state, not tenant-scoped: operators own the list and it is
    managed from the admin console. Addresses are stored normalized (lowercase)
    and the unique index makes a duplicate add a no-op at the database level,
    so two operators editing the list at once cannot create two copies.
    """

    __tablename__ = "enterprise_request_recipients"
    __table_args__ = (
        Index("ix_enterprise_request_recipients_email", "email", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(320))
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class RetentionConfig(Base):
    """Single-row, admin-editable retention policy.

    The hourly sweep and the admin API both read this row. ``default`` values
    mirror the earlier module constants so an installation that never opens
    the admin console keeps the same behaviour.
    """

    __tablename__ = "retention_config"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default="default")
    review_log_days: Mapped[int] = mapped_column(Integer, default=90)
    connect_event_days: Mapped[int] = mapped_column(Integer, default=30)
    # Archive rows this many days before they become deletable. A slow S3
    # outage must never force "delete unarchived data" or "keep forever".
    backup_lead_days: Mapped[int] = mapped_column(Integer, default=2)
    archive_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # High-water marks: rows older than these were already uploaded. Without
    # them the hourly sweep would re-archive the same lead-window rows forever.
    review_log_archived_through: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    connect_event_archived_through: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class RetentionRun(Base):
    """One archive or clean attempt, manual or scheduled."""

    __tablename__ = "retention_runs"
    __table_args__ = (
        Index("ix_retention_runs_started", "started_at"),
        Index("ix_retention_runs_kind", "kind", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    kind: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(16))  # backup | clean
    s3_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rows: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    trigger_type: Mapped[str] = mapped_column(String(16), default="manual")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminBackupConfig(Base):
    """Single-row scheduler config for automatic database backups.

    The worker loop and the admin API both read this row; ``next_run_at``
    is the next scheduled execution time and is advanced when a backup is
    claimed, so two replicas cannot both fire the same due backup.
    """

    __tablename__ = "admin_backup_config"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default="default")
    # Scheduled backups are on by default: a production deployment must not
    # silently ship with no database dumps until someone opens this page.
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    bucket: Mapped[str | None] = mapped_column(String(255), nullable=True)
    region: Mapped[str] = mapped_column(String(32), default="eu-north-1")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AdminBackupRun(Base):
    """One backup attempt (manual or scheduled), durable audit of S3 state.

    ``status`` is one of running | success | failed | deleted. A deleted run
    means the S3 object was removed from the admin console; the row stays so
    operators can see what was cleaned up and when.
    """

    __tablename__ = "admin_backup_runs"
    __table_args__ = (
        Index("ix_admin_backup_runs_started", "started_at"),
        Index("ix_admin_backup_runs_key", "backup_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    backup_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    trigger_type: Mapped[str] = mapped_column(String(16), default="manual")
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)