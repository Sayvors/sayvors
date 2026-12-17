"""MCP tool scopes + per-call audit trail.

Adds:
  * mcp_tokens.scopes - space-separated granted scopes (default
    'sayvors:read') so existing PATs remain read-only.
  * mcp_tool_calls - bounded audit row per MCP tool invocation (tenant,
    credential, tool, scope, redacted args, status, duration, result size).

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231120000
Revises: 20261230120000
Create Date: 2026-12-17
"""
from alembic import op

revision = "20261231120000"
down_revision = "20261230120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_tokens "
        "ADD COLUMN IF NOT EXISTS scopes VARCHAR(200) NOT NULL DEFAULT 'sayvors:read'"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_tool_calls (
            id VARCHAR(36) PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            credential_kind VARCHAR(16) NOT NULL DEFAULT 'direct',
            credential_id VARCHAR(36),
            client_id VARCHAR(80),
            tool_name VARCHAR(80) NOT NULL,
            scope_used VARCHAR(40) NOT NULL,
            args JSONB NOT NULL DEFAULT '{}'::jsonb,
            status VARCHAR(12) NOT NULL DEFAULT 'ok',
            duration_ms INTEGER NOT NULL DEFAULT 0,
            result_chars INTEGER NOT NULL DEFAULT 0,
            error_code VARCHAR(64),
            approval_request_id VARCHAR(36),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_tool_calls_tenant_created "
        "ON mcp_tool_calls (tenant_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_tool_calls_tool_created "
        "ON mcp_tool_calls (tool_name, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_tool_calls_credential_created "
        "ON mcp_tool_calls (credential_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_tool_calls_created "
        "ON mcp_tool_calls (created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_tool_calls")
    op.execute("ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS scopes")
