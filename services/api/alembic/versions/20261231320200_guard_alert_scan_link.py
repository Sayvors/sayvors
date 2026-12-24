"""Sayvors Guard: link alerts to the scan that discovered them.

Adds ``guard_alerts.scan_id`` so the scan details page can list every alert
created by a scan without relying on the bounded summary JSON. Idempotent.

Revision ID: 20261231320200
Revises: 20261231320100
Create Date: 2026-12-23
"""
from alembic import op

revision = "20261231320200"
down_revision = "20261231320100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE guard_alerts ADD COLUMN IF NOT EXISTS scan_id VARCHAR(36)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_alerts_scan_id "
        "ON guard_alerts (scan_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_guard_alerts_scan_id")
    op.execute("ALTER TABLE guard_alerts DROP COLUMN IF EXISTS scan_id")
