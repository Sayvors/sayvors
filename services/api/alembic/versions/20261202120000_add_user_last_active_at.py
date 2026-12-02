"""Add last_active_at to users for admin visibility.

Revision ID: 20261202120000
Revises: 20261201140000

Records when a tenant last authenticated or refreshed a session, so the admin
dashboard can show who is actually using the product. Nullable so existing rows
do not block the migration.
"""

from alembic import op

revision = "20261202120000"
down_revision = "20261201140000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMPTZ"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS last_active_at")
