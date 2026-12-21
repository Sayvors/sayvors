"""Add MCP execution heartbeat + durable effect ledger (DUR-3).

An approved MCP action runs one external provider call after an atomic claim.
Two gaps allowed a recovered stale claim to double-send:

* No heartbeat refreshed the approval claim while a slow handler ran, so a
  live execution could cross the 240s stale window.
* The external call and the ``executed`` commit were separate, so a worker
  dying in between let the next attempt replay a non-idempotent send
  (Meta comment reply, DM, review request).

``execution_heartbeat_at`` lets the executor keep a live claim fresh.
``mcp_execution_effects`` is a one-row-per-request durable effect ledger
committed BEFORE the handler runs: a recovered attempt replays a recorded
result or fails closed with an outcome-unknown error, never calling the
provider a second time.

Idempotent: ADD COLUMN IF NOT EXISTS / CREATE TABLE IF NOT EXISTS /
CREATE INDEX IF NOT EXISTS.

Revision ID: 20261231310400
Revises: 20261231310300
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231310400"
down_revision = "20261231310300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "ADD COLUMN IF NOT EXISTS execution_heartbeat_at TIMESTAMPTZ"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_execution_effects (
            request_id VARCHAR(36) PRIMARY KEY
                REFERENCES mcp_approval_requests(id) ON DELETE CASCADE,
            tenant_id VARCHAR(36) NOT NULL,
            attempt INTEGER NOT NULL DEFAULT 0,
            kind VARCHAR(32) NOT NULL,
            status VARCHAR(12) NOT NULL DEFAULT 'started',
            result JSON,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_execution_effects_tenant_id "
        "ON mcp_execution_effects (tenant_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_execution_effects")
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "DROP COLUMN IF EXISTS execution_heartbeat_at"
    )
