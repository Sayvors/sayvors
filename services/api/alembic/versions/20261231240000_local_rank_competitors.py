"""Rank-grid competitor overlay: store tracked competitor metadata on each run.

Adds ``local_rank_runs.competitors`` so old runs without an overlay remain
readable while new runs carry the tracked competitor snapshot used at sample
time (and each point carries ``competitor_ranks`` in its existing JSON).

Revision ID: 20261231240000
Revises: 20261231230000
Create Date: 2026-12-20
"""
from alembic import op

revision = "20261231240000"
down_revision = "20261231230000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE local_rank_runs "
        "ADD COLUMN IF NOT EXISTS competitors JSON NOT NULL DEFAULT '[]'"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE local_rank_runs DROP COLUMN IF EXISTS competitors"
    )
