"""Persist rendered MCP chart artifact metadata.

The table is additive and idempotent: CREATE TABLE IF NOT EXISTS plus
IF NOT EXISTS indexes. The image bytes live in the private docs storage;
rows expire after MCP_CHART_ARTIFACT_TTL_DAYS and are removed by retention.
"""
from alembic import op

revision = "20261231295000"
down_revision = "20261231290000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_chart_artifacts (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            chart_type VARCHAR(24) NOT NULL,
            title VARCHAR(160) NOT NULL DEFAULT '',
            mime_type VARCHAR(32) NOT NULL DEFAULT 'image/png',
            storage_bucket VARCHAR(120) NOT NULL,
            storage_filename VARCHAR(80) NOT NULL,
            byte_size INTEGER NOT NULL DEFAULT 0,
            width INTEGER NOT NULL DEFAULT 1200,
            height INTEGER NOT NULL DEFAULT 750,
            spec_hash VARCHAR(64),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_chart_artifacts_tenant_created "
        "ON mcp_chart_artifacts (tenant_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_chart_artifacts_expires "
        "ON mcp_chart_artifacts (expires_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_chart_artifacts")
