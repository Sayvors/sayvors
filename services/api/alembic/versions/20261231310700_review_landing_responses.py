"""Add Sayvors-hosted review landing responses (ratings + private feedback).

One row per ``review_requests`` token, holding the selected 1-5 rating and
encrypted private feedback captured for 1-2 star visits. Kept separate from
the high-volume request log so feedback text never bloats that table and can
be filtered/aggregated by tenant/rating/channel.

Idempotent: CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS.

Revision ID: 20261231310700
Revises: 20261231310600
Create Date: 2026-12-22
"""
from alembic import op

revision = "20261231310700"
down_revision = "20261231310600"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS review_responses (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            review_request_id VARCHAR(36) NOT NULL
                REFERENCES review_requests(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL
                REFERENCES users(id) ON DELETE CASCADE,
            channel_id VARCHAR(36)
                REFERENCES channels(id) ON DELETE SET NULL,
            rating SMALLINT NOT NULL,
            feedback_encrypted TEXT,
            feedback_submitted_at TIMESTAMPTZ,
            google_clicked_at TIMESTAMPTZ,
            rated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_review_responses_request
                UNIQUE (review_request_id),
            CONSTRAINT ck_review_responses_rating
                CHECK (rating >= 1 AND rating <= 5)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_responses_user_created "
        "ON review_responses (user_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_responses_user_rating "
        "ON review_responses (user_id, rating)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_responses_channel_created "
        "ON review_responses (channel_id, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS review_responses")
