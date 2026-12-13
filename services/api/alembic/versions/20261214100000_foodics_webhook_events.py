"""Foodics webhook event ledger

Raw deliveries from Foodics, deduped by a derived key (Foodics sends no
event id). The ingress writes one row + one outbox row, then answers 200.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261214100000
Revises: 20261213100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261214100000"
down_revision = "20261213100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS foodics_webhook_events (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            dedupe_key VARCHAR(200) NOT NULL,
            event_type VARCHAR(64) NOT NULL,
            business_ref VARCHAR(64),
            payload JSON NOT NULL DEFAULT '{}',
            received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            processed_at TIMESTAMPTZ
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_foodics_webhook_events_dedupe_key "
        "ON foodics_webhook_events (dedupe_key)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_foodics_webhook_events_event_type "
        "ON foodics_webhook_events (event_type)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_foodics_webhook_events_business_ref "
        "ON foodics_webhook_events (business_ref)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_foodics_webhook_events_received "
        "ON foodics_webhook_events (received_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS foodics_webhook_events")
