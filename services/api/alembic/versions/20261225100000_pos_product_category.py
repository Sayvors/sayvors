"""Foodics products and menu, plus the branch-link columns for the hub tabs

Adds ``pos_product_links.foodics_category`` so the hub's Menu tab can group
synced products without a live Foodics call.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261225100000
Revises: 20261224100000
Create Date: 2026-12-15
"""
from alembic import op

revision = "20261225100000"
down_revision = "20261224100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pos_product_links "
        "ADD COLUMN IF NOT EXISTS foodics_category VARCHAR(200)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE pos_product_links DROP COLUMN IF EXISTS foodics_category")
