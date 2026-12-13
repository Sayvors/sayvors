"""Foodics event normalization: routing and the stored summary

Adds ``connection_id`` and ``normalized`` to foodics_webhook_events - the
worker routes each delivery to its tenant connection and stores the small
PII-light summary there (raw payload stays untouched for replay).

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261215100000
Revises: 20261214100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261215100000"
down_revision = "20261214100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE foodics_webhook_events "
        "ADD COLUMN IF NOT EXISTS connection_id VARCHAR(36)"
    )
    op.execute(
        "ALTER TABLE foodics_webhook_events ADD COLUMN IF NOT EXISTS normalized JSON"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_foodics_webhook_events_connection_id "
        "ON foodics_webhook_events (connection_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_foodics_webhook_events_connection_id")
    op.execute("ALTER TABLE foodics_webhook_events DROP COLUMN IF EXISTS normalized")
    op.execute("ALTER TABLE foodics_webhook_events DROP COLUMN IF EXISTS connection_id")
