"""Sayvors Guard brand protection: persist website review/suppression reasons.

Adds ``guard_brand_scans.website_review`` JSON (bounded list of suppressed
candidates with reasons, or shadow-mode findings). Idempotent.

Revision ID: 20261231320500
Revises: 20261231320400
Create Date: 2026-12-24
"""
from alembic import op

revision = "20261231320500"
down_revision = "20261231320400"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "website_review JSON NOT NULL DEFAULT '[]'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE guard_brand_scans DROP COLUMN IF EXISTS website_review")
