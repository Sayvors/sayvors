"""Unified tickets: one queue for complaints from every channel

Creates ``tickets`` (tenant + branch scoped, severity, SLA deadline, status
lifecycle, encrypted body, idempotent per source row). Powers the branch-level
queue and the SLA countdown; X mentions and Instagram comments open tickets
from their automation paths.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261209130000
Revises: 20261209120000
Create Date: 2026-12-09
"""
from alembic import op

revision = "20261209130000"
down_revision = "20261209120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tickets (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            channel_id VARCHAR(36),
            source VARCHAR(16) NOT NULL,
            source_ref VARCHAR(200) NOT NULL,
            subject VARCHAR(300) NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            severity VARCHAR(10) NOT NULL DEFAULT 'medium',
            status VARCHAR(12) NOT NULL DEFAULT 'open',
            sla_minutes INTEGER NOT NULL DEFAULT 1440,
            sla_due_at TIMESTAMPTZ NOT NULL,
            first_response_at TIMESTAMPTZ,
            resolved_at TIMESTAMPTZ,
            assigned_to VARCHAR(36),
            resolution_note TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_tickets_source UNIQUE (tenant_id, source, source_ref)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tickets_tenant_status_sla "
        "ON tickets (tenant_id, status, sla_due_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tickets_channel_created "
        "ON tickets (channel_id, created_at)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_tickets_tenant_id ON tickets (tenant_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tickets_channel_id ON tickets (channel_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tickets_severity ON tickets (severity)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tickets_status ON tickets (status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tickets_assigned_to ON tickets (assigned_to)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tickets")
