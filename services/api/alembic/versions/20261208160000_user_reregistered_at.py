"""users.reregistered_at

Marks an unverified account whose email was targeted by a second signup, so
the next email-ownership proof can discard the unproven pending password
(signup pre-hijacking, 2026-12-08 audit H-4).

Revision ID: 20261208160000
Revises: 20261208150000
Create Date: 2026-12-08
"""
from alembic import op

revision = "20261208160000"
down_revision = "20261208150000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS reregistered_at "
        "TIMESTAMP WITH TIME ZONE"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS reregistered_at")
