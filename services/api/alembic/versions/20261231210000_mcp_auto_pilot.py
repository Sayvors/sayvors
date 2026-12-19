"""Workspace-level MCP Auto Pilot setting.

Adds ``users.mcp_settings`` (nullable JSON) on the workspace owner row.
NULL means the safe default: every executable MCP action request waits for a
human approval in Sayvors. Only an explicit settings.edit toggle sets
``auto_approve_actions: true``; new executable action requests are then
approved and executed through the same executor/policy re-checks without a
click. Draft-only Phase 2 requests never execute under Auto Pilot.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231210000
Revises: 20261231200000
Create Date: 2026-12-19
"""
from alembic import op

revision = "20261231210000"
down_revision = "20261231200000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS mcp_settings JSON"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE users DROP COLUMN IF EXISTS mcp_settings"
    )
