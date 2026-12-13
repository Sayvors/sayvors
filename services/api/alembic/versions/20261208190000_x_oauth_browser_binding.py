"""x_oauth_transactions.browser_hash

Binds an X OAuth state to the browser that started it (consent phishing /
login CSRF, 2026-12-08 audit medium). Nullable: rows in flight at deploy keep
working for their 10-minute TTL.

Revision ID: 20261208190000
Revises: 20261208160000
Create Date: 2026-12-08
"""
from alembic import op

revision = "20261208190000"
down_revision = "20261208160000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE x_oauth_transactions ADD COLUMN IF NOT EXISTS "
        "browser_hash VARCHAR(64)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE x_oauth_transactions DROP COLUMN IF EXISTS browser_hash")
