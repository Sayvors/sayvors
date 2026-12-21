"""Track when an outbox row was published to Kafka for stale-row replay.

Meta events are relayed to Kafka and marked ``published`` before the consumer
processes them. If the broker loses the message (RF=1) or the consumer never
records an outcome, the row previously stayed ``published`` forever. The
least-privilege fix is a timestamp on the row plus a reaper that re-queues
stale published rows through the existing relay; ``published_at`` is set by
``outbox.service.mark_published`` and cleared when the reaper re-queues a row.

Idempotent: ADD COLUMN IF NOT EXISTS / CREATE INDEX IF NOT EXISTS; existing
published rows are backfilled from created_at so the first sweep sees them.

Revision ID: 20261231310300
Revises: 20261231310200
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231310300"
down_revision = "20261231310200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE event_outbox ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ"
    )
    op.execute(
        "UPDATE event_outbox SET published_at = created_at "
        "WHERE status = 'published' AND published_at IS NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_event_outbox_status_published "
        "ON event_outbox (status, published_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_event_outbox_status_published")
    op.execute("ALTER TABLE event_outbox DROP COLUMN IF EXISTS published_at")
