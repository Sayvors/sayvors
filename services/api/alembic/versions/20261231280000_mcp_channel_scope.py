"""Add location/channel scope to MCP credentials and approval requests.

Legacy credentials stay NULL (= all locations), preserving existing access.
A non-empty JSON list restricts the credential to the listed channel ids;
approval requests snapshot the requester's scope at creation for execution
re-checks.

Idempotent (ADD COLUMN IF NOT EXISTS).

Revision ID: 20261231280000
Revises: 20261231270000
Create Date: 2026-12-20
"""
from alembic import op

revision = "20261231280000"
down_revision = "20261231270000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS channel_scope JSON"
    )
    op.execute(
        "ALTER TABLE mcp_oauth_codes ADD COLUMN IF NOT EXISTS channel_scope JSON"
    )
    op.execute(
        "ALTER TABLE mcp_oauth_connections "
        "ADD COLUMN IF NOT EXISTS channel_scope JSON"
    )
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "ADD COLUMN IF NOT EXISTS requester_channel_scope JSON"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "DROP COLUMN IF EXISTS requester_channel_scope"
    )
    op.execute(
        "ALTER TABLE mcp_oauth_connections DROP COLUMN IF EXISTS channel_scope"
    )
    op.execute(
        "ALTER TABLE mcp_oauth_codes DROP COLUMN IF EXISTS channel_scope"
    )
    op.execute(
        "ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS channel_scope"
    )
