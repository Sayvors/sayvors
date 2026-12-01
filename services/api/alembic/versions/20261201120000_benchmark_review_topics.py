"""Add Google review topic chips to saved benchmark places.

Revision ID: 20261201120000
Revises: 20261130120000

The topics are scraped from Google's public Maps place payload. They are stored
as a cache of Google's own topic names and lifetime counts; the comparison
window is applied separately when the topics are recounted.
"""
from alembic import op

revision = "20261201120000"
down_revision = "20261130120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE benchmark_places ADD COLUMN IF NOT EXISTS review_topics JSON"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE benchmark_places DROP COLUMN IF EXISTS review_topics"
    )
