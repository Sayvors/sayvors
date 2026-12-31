"""P2: explicit draft choice on Connect import sessions.

Reviews are still fetched and analyzed for the selected period, but automatic
draft generation is now an explicit merchant choice (no_drafts / new_only /
shorter_period) shown with a count and estimated cost before it starts.

Idempotent (IF NOT EXISTS).

Revision ID: 20261231420000
Revises: 20261231410000
"""
from alembic import op

revision = "20261231420000"
down_revision = "20261231410000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE connect_import_sessions "
        "ADD COLUMN IF NOT EXISTS draft_choice VARCHAR(24)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE connect_import_sessions DROP COLUMN IF EXISTS draft_choice"
    )
