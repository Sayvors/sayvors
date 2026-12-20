"""Add competitor hours and photo count snapshot fields.

Competitor change monitoring now compares regular hours and photo presence in
addition to rating, review count, name, category and address.

Idempotent (ADD COLUMN IF NOT EXISTS).

Revision ID: 20261231270000
Revises: 20261231260000
Create Date: 2026-12-20
"""
from alembic import op

revision = "20261231270000"
down_revision = "20261231260000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE competitor_snapshots "
        "ADD COLUMN IF NOT EXISTS hours TEXT"
    )
    op.execute(
        "ALTER TABLE competitor_snapshots "
        "ADD COLUMN IF NOT EXISTS photos_count INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE competitor_snapshot_history "
        "ADD COLUMN IF NOT EXISTS hours TEXT"
    )
    op.execute(
        "ALTER TABLE competitor_snapshot_history "
        "ADD COLUMN IF NOT EXISTS photos_count INTEGER NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE competitor_snapshot_history "
        "DROP COLUMN IF EXISTS photos_count"
    )
    op.execute(
        "ALTER TABLE competitor_snapshot_history DROP COLUMN IF EXISTS hours"
    )
    op.execute(
        "ALTER TABLE competitor_snapshots DROP COLUMN IF EXISTS photos_count"
    )
    op.execute(
        "ALTER TABLE competitor_snapshots DROP COLUMN IF EXISTS hours"
    )
