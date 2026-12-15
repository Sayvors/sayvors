"""Report history (versions) and deletion

Regenerating a month keeps the old document: location_reports gains
``version`` and the uniqueness moves from (channel, month) to
(channel, month, version). The archive lists every version; the worker
emails the newest.

Idempotent, safe to re-run.

Revision ID: 20261226100000
Revises: 20261225100000
Create Date: 2026-12-15
"""
from alembic import op

revision = "20261226100000"
down_revision = "20261225100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE location_reports ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1"
    )
    op.execute(
        "ALTER TABLE location_reports "
        "DROP CONSTRAINT IF EXISTS uq_location_reports_channel_month"
    )
    op.execute(
        "ALTER TABLE location_reports "
        "DROP CONSTRAINT IF EXISTS uq_location_reports_channel_month_version"
    )
    op.execute(
        "ALTER TABLE location_reports "
        "ADD CONSTRAINT uq_location_reports_channel_month_version "
        "UNIQUE (channel_id, month, version)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE location_reports "
        "DROP CONSTRAINT IF EXISTS uq_location_reports_channel_month_version"
    )
    op.execute(
        "ALTER TABLE location_reports "
        "ADD CONSTRAINT uq_location_reports_channel_month "
        "UNIQUE (channel_id, month)"
    )
    op.execute("ALTER TABLE location_reports DROP COLUMN IF EXISTS version")
