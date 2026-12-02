"""Create durable monthly review summary storage.

Revision ID: 20261201130000
Revises: 20261201120000

The summary stores metadata and ranked topic/problem counts per channel month.
It is intentionally not a raw-comment archive: long-term trend endpoints read
this bounded table while recent detailed evidence remains in review_insights.
"""
from alembic import op

revision = "20261201130000"
down_revision = "20261201120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS review_monthly_summaries (
            id VARCHAR(36) PRIMARY KEY,
            user_id VARCHAR(36) NOT NULL,
            channel_id VARCHAR(36) NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
            month_start DATE NOT NULL,
            month_end DATE NOT NULL,
            review_count INTEGER NOT NULL DEFAULT 0,
            avg_rating DOUBLE PRECISION,
            positive_count INTEGER NOT NULL DEFAULT 0,
            neutral_count INTEGER NOT NULL DEFAULT 0,
            negative_count INTEGER NOT NULL DEFAULT 0,
            replied_count INTEGER NOT NULL DEFAULT 0,
            response_rate DOUBLE PRECISION,
            topic_summary JSON NOT NULL DEFAULT '[]',
            problem_summary JSON NOT NULL DEFAULT '[]',
            first_review_at TIMESTAMPTZ,
            last_review_at TIMESTAMPTZ,
            computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_review_monthly_channel_month "
        "ON review_monthly_summaries (channel_id, month_start)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_monthly_summaries_user_id "
        "ON review_monthly_summaries (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_monthly_summaries_channel_id "
        "ON review_monthly_summaries (channel_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_monthly_summaries_month_start "
        "ON review_monthly_summaries (month_start)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_monthly_summaries_user_month "
        "ON review_monthly_summaries (user_id, month_start)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS review_monthly_summaries CASCADE")
