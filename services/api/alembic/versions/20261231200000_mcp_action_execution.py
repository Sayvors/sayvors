"""MCP Phase 3 action execution markers.

Adds to mcp_approval_requests:
  * execution_kind - non-null only for executable action requests created by
    Phase 3 request tools; legacy Phase 2 drafts stay NULL and are never
    auto-executed.
  * execution_attempts - bounded execution attempt counter.
  * execution_started_at - claim timestamp for in-flight execution.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231200000
Revises: 20261231180000
Create Date: 2026-12-17
"""
from alembic import op

revision = "20261231200000"
down_revision = "20261231180000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "ADD COLUMN IF NOT EXISTS execution_kind VARCHAR(32)"
    )
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "ADD COLUMN IF NOT EXISTS execution_attempts INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "ADD COLUMN IF NOT EXISTS execution_started_at TIMESTAMPTZ"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "DROP COLUMN IF EXISTS execution_started_at"
    )
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "DROP COLUMN IF EXISTS execution_attempts"
    )
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "DROP COLUMN IF EXISTS execution_kind"
    )
