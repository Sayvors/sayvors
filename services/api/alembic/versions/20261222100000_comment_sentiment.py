"""Stored sentiment on comments

Adds channel_comments.sentiment (positive | neutral | negative) - the model's
read of each comment, stored once so the comments dashboard aggregates it
without re-calling the model.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261222100000
Revises: 20261221100000
Create Date: 2026-12-14
"""
from alembic import op

revision = "20261222100000"
down_revision = "20261221100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE channel_comments ADD COLUMN IF NOT EXISTS sentiment VARCHAR(16)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_channel_comments_sentiment "
        "ON channel_comments (sentiment)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_channel_comments_sentiment")
    op.execute("ALTER TABLE channel_comments DROP COLUMN IF EXISTS sentiment")
