"""Add the admin-owned benchmark review window.

Revision ID: 20261130120000
Revises: 20261128140000

The window replaces the retired full-history controls as the one thing that
decides how much review history a comparison reads. Existing rows default to
90 days; a value outside the allowed set is normalised so the scraper can never
inherit an unbounded window from a bad write.
"""
from alembic import op

revision = "20261130120000"
down_revision = "20261128140000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE benchmark_config ADD COLUMN IF NOT EXISTS "
        "review_window_days INTEGER NOT NULL DEFAULT 90"
    )
    op.execute(
        "UPDATE benchmark_config SET review_window_days = 90 "
        "WHERE review_window_days NOT IN (30, 60, 90, 365) "
        "OR review_window_days IS NULL"
    )
    # The 250-review ceiling is now a product invariant. Existing admin rows
    # may still carry the retired larger values, so clamp them instead of
    # letting a stale row request an unbounded sample.
    op.execute(
        "UPDATE benchmark_config SET max_reviews_per_place = "
        "LEAST(GREATEST(max_reviews_per_place, 10), 250)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE benchmark_config DROP COLUMN IF EXISTS review_window_days")
