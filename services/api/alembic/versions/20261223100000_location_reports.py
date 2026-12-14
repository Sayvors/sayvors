"""Monthly per-location reports

One row per (channel, month) holding the stored HTML/PDF keys, the snapshot
the numbers came from, the email that was sent and when.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261223100000
Revises: 20261222100000
Create Date: 2026-12-14
"""
from alembic import op

revision = "20261223100000"
down_revision = "20261222100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS location_reports (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            channel_id VARCHAR(36) NOT NULL,
            month DATE NOT NULL,
            status VARCHAR(12) NOT NULL DEFAULT 'pending',
            html_key VARCHAR(300),
            pdf_key VARCHAR(300),
            size_bytes INTEGER NOT NULL DEFAULT 0,
            metrics JSON NOT NULL DEFAULT '{}',
            error TEXT,
            emailed_to VARCHAR(255),
            sent_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_location_reports_channel_month UNIQUE (channel_id, month)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_location_reports_tenant_id "
        "ON location_reports (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_location_reports_channel_id "
        "ON location_reports (channel_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_location_reports_tenant_month "
        "ON location_reports (tenant_id, month)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS location_reports")
