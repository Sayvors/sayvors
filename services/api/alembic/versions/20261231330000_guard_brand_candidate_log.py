"""Sayvors Guard brand protection: persist the bounded candidate log.

Adds ``guard_brand_scans.candidate_log`` JSON with the per-candidate verdicts
(official / alert / suppressed / not suspicious) for locations and websites,
so the scan detail page can show what was checked and what was fine instead of
only what alerted. Idempotent.

Revision ID: 20261231330000
Revises: 20261231320500
Create Date: 2026-12-24
"""
from alembic import op

revision = "20261231330000"
down_revision = "20261231320500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "candidate_log JSON NOT NULL DEFAULT '{}'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE guard_brand_scans DROP COLUMN IF EXISTS candidate_log")
