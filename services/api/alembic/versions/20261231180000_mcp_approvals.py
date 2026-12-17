"""MCP draft approval requests + append-only approval events.

Adds:
  * mcp_approval_requests - encrypted agent-prepared drafts awaiting a human
    decision in Sayvors (Phase 2: decision only; external send/publish is
    Phase 3).
  * mcp_approval_events - append-only transition audit trail.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231180000
Revises: 20261231120000
Create Date: 2026-12-17
"""
from alembic import op

revision = "20261231180000"
down_revision = "20261231120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_approval_requests (
            id VARCHAR(36) PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            kind VARCHAR(32) NOT NULL,
            target JSONB NOT NULL DEFAULT '{}'::jsonb,
            payload_encrypted TEXT NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'pending',
            scope_required VARCHAR(40) NOT NULL DEFAULT 'sayvors:draft',
            idempotency_key VARCHAR(80),
            created_by_kind VARCHAR(16) NOT NULL DEFAULT 'direct',
            created_by_id VARCHAR(36),
            created_by_client_id VARCHAR(80),
            decided_by VARCHAR(36),
            decided_at TIMESTAMPTZ,
            decision_note TEXT,
            executed_at TIMESTAMPTZ,
            result_ref JSONB,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_approval_requests_tenant_status "
        "ON mcp_approval_requests (tenant_id, status, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_approval_requests_tenant_kind "
        "ON mcp_approval_requests (tenant_id, kind, created_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_approval_requests_idempotency "
        "ON mcp_approval_requests (tenant_id, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_approval_events (
            id VARCHAR(36) PRIMARY KEY,
            request_id VARCHAR(36) NOT NULL REFERENCES mcp_approval_requests(id) ON DELETE CASCADE,
            tenant_id VARCHAR(36) NOT NULL,
            action VARCHAR(24) NOT NULL,
            actor_kind VARCHAR(16) NOT NULL DEFAULT 'system',
            actor_id VARCHAR(36),
            note TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_approval_events_request_created "
        "ON mcp_approval_events (request_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_approval_events_tenant_created "
        "ON mcp_approval_events (tenant_id, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_approval_events")
    op.execute("DROP TABLE IF EXISTS mcp_approval_requests")
