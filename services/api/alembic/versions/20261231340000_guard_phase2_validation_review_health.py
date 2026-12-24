"""Sayvors Guard Phase 2: whitelist validation + review health.

Adds ``guard_whitelist_locations.validation_status`` /
``last_validated_at`` (Google place-id validation) and
``guard_states.review_health`` JSON (aggregate review snapshot for
review-bombing/extortion anomaly detection). Idempotent.

Revision ID: 20261231340000
Revises: 20261231330000
Create Date: 2026-12-24
"""
from alembic import op

revision = "20261231340000"
down_revision = "20261231330000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_whitelist_locations ADD COLUMN IF NOT EXISTS "
        "validation_status VARCHAR(16) NOT NULL DEFAULT 'unchecked'"
    )
    op.execute(
        "ALTER TABLE guard_whitelist_locations ADD COLUMN IF NOT EXISTS "
        "last_validated_at TIMESTAMPTZ"
    )
    op.execute(
        "ALTER TABLE guard_states ADD COLUMN IF NOT EXISTS "
        "review_health JSON NOT NULL DEFAULT '{}'"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE guard_whitelist_locations DROP COLUMN IF EXISTS validation_status"
    )
    op.execute(
        "ALTER TABLE guard_whitelist_locations DROP COLUMN IF EXISTS last_validated_at"
    )
    op.execute("ALTER TABLE guard_states DROP COLUMN IF EXISTS review_health")
