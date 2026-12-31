"""Materialized Today â†’ Needs attention items.

Today currently computes its attention list from many per-branch API calls on
every load. This table stores a bounded, idempotently refreshed snapshot so the
page reads one tenant-scoped query. A companion state row tracks freshness even
when the list is empty, and a `dirty` flag lets event hooks request a refresh
without doing heavy work inside request handlers.

Idempotent (IF NOT EXISTS).

Revision ID: 20261231410000
Revises: 20261231400000
"""
from alembic import op

revision = "20261231410000"
down_revision = "20261231400000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS today_attention_state (
            user_id VARCHAR(36) PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            refreshed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            dirty BOOLEAN NOT NULL DEFAULT true,
            item_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS today_attention_items (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            item_key VARCHAR(160) NOT NULL,
            kind VARCHAR(40) NOT NULL,
            severity VARCHAR(10) NOT NULL,
            title TEXT NOT NULL,
            detail TEXT,
            href TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0,
            computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_today_attention_user_key UNIQUE (user_id, item_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_today_attention_user_order "
        "ON today_attention_items (user_id, sort_order, computed_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_today_attention_user_order")
    op.execute("DROP TABLE IF EXISTS today_attention_items")
    op.execute("DROP TABLE IF EXISTS today_attention_state")

