"""Sayvors Guard brand protection: multi-country / worldwide search scope.

Adds ``guard_brands.region_codes`` JSON (ISO alpha-2 list). Empty list means
worldwide searches with no country or area restriction. Idempotent.

Revision ID: 20261231320300
Revises: 20261231320200
Create Date: 2026-12-23
"""
from alembic import op

revision = "20261231320300"
down_revision = "20261231320200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_brands ADD COLUMN IF NOT EXISTS "
        "region_codes JSON NOT NULL DEFAULT '[]'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE guard_brands DROP COLUMN IF EXISTS region_codes")
