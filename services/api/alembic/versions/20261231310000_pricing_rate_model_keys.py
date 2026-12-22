"""Widen pricing_rates.key for per-model rate overrides.

Exact ``provider:model`` keys can be up to the catalog model-id length (100
chars), which exceeded the original VARCHAR(64) primary-key column. The
ALTER is idempotent: re-running it is a no-op on an already-widened column.

Revision ID: 20261231310000
Revises: 20261231300000
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231310000"
down_revision = "20261231300000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pricing_rates ALTER COLUMN key TYPE VARCHAR(120)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE pricing_rates ALTER COLUMN key TYPE VARCHAR(64)"
    )
