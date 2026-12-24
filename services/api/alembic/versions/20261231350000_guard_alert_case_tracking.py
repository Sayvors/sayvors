"""Sayvors Guard Phase 3: case tracking on alerts.

Adds ``guard_alerts.submitted_at``, ``case_id``, ``submission_channel`` and
``outcome`` so manual submissions and their results are auditable.
Idempotent.

Revision ID: 20261231350000
Revises: 20261231340000
Create Date: 2026-12-24
"""
from alembic import op

revision = "20261231350000"
down_revision = "20261231340000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_alerts ADD COLUMN IF NOT EXISTS "
        "submitted_at TIMESTAMPTZ"
    )
    op.execute(
        "ALTER TABLE guard_alerts ADD COLUMN IF NOT EXISTS "
        "case_id VARCHAR(120)"
    )
    op.execute(
        "ALTER TABLE guard_alerts ADD COLUMN IF NOT EXISTS "
        "submission_channel VARCHAR(32)"
    )
    op.execute(
        "ALTER TABLE guard_alerts ADD COLUMN IF NOT EXISTS "
        "outcome VARCHAR(32)"
    )


def downgrade() -> None:
    for column in ("submitted_at", "case_id", "submission_channel", "outcome"):
        op.execute(f"ALTER TABLE guard_alerts DROP COLUMN IF EXISTS {column}")
