"""MCP connector tokens

One row per connector token a tenant creates for ChatGPT/Claude/Gemini/Siri
(only the SHA-256 hash is stored). Revoked rows are kept for the audit trail.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261227100000
Revises: 20261226100000
Create Date: 2026-12-15
"""
from alembic import op

revision = "20261227100000"
down_revision = "20261226100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_tokens (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            name VARCHAR(80) NOT NULL,
            prefix VARCHAR(16) NOT NULL,
            token_hash VARCHAR(64) NOT NULL,
            created_by VARCHAR(36),
            last_used_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_tokens_hash ON mcp_tokens (token_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_tokens_tenant ON mcp_tokens (tenant_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_tokens_tenant_id ON mcp_tokens (tenant_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_tokens")
