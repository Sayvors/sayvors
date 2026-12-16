"""MCP OAuth 2.1 authorization server tables.

Adds dynamically registered clients, single-use authorization codes, rotating
refresh-token connections, and opaque access tokens for the MCP connector's
account-linking flow. Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261229120000
Revises: 20261228100000
Create Date: 2026-12-16
"""
from alembic import op

revision = "20261229120000"
down_revision = "20261228100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_oauth_clients (
            client_id VARCHAR(80) PRIMARY KEY,
            client_name VARCHAR(120) NOT NULL,
            redirect_uris JSONB NOT NULL DEFAULT '[]'::jsonb,
            token_endpoint_auth_method VARCHAR(32) NOT NULL DEFAULT 'none',
            client_secret_hash VARCHAR(64),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_clients_created "
        "ON mcp_oauth_clients (created_at)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_oauth_codes (
            id VARCHAR(36) PRIMARY KEY,
            code_hash VARCHAR(64) NOT NULL,
            client_id VARCHAR(80) NOT NULL,
            tenant_id VARCHAR(36) NOT NULL,
            user_id VARCHAR(36) NOT NULL,
            redirect_uri TEXT NOT NULL,
            code_challenge VARCHAR(128) NOT NULL,
            scopes VARCHAR(200) NOT NULL DEFAULT 'sayvors:read',
            resource VARCHAR(500) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_oauth_codes_hash "
        "ON mcp_oauth_codes (code_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_codes_client_id "
        "ON mcp_oauth_codes (client_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_codes_tenant_id "
        "ON mcp_oauth_codes (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_codes_expires "
        "ON mcp_oauth_codes (expires_at)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_oauth_connections (
            id VARCHAR(36) PRIMARY KEY,
            client_id VARCHAR(80) NOT NULL,
            tenant_id VARCHAR(36) NOT NULL,
            user_id VARCHAR(36) NOT NULL,
            scopes VARCHAR(200) NOT NULL DEFAULT 'sayvors:read',
            resource VARCHAR(500) NOT NULL,
            refresh_token_hash VARCHAR(64) NOT NULL,
            refresh_expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_used_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_oauth_connections_refresh_hash "
        "ON mcp_oauth_connections (refresh_token_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_connections_client_id "
        "ON mcp_oauth_connections (client_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_connections_tenant_id "
        "ON mcp_oauth_connections (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_connections_tenant "
        "ON mcp_oauth_connections (tenant_id, created_at)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mcp_oauth_access_tokens (
            id VARCHAR(36) PRIMARY KEY,
            token_hash VARCHAR(64) NOT NULL,
            connection_id VARCHAR(36) NOT NULL REFERENCES mcp_oauth_connections(id) ON DELETE CASCADE,
            client_id VARCHAR(80) NOT NULL,
            tenant_id VARCHAR(36) NOT NULL,
            user_id VARCHAR(36) NOT NULL,
            scopes VARCHAR(200) NOT NULL DEFAULT 'sayvors:read',
            resource VARCHAR(500) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_used_at TIMESTAMPTZ
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_mcp_oauth_access_tokens_hash "
        "ON mcp_oauth_access_tokens (token_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_access_tokens_connection "
        "ON mcp_oauth_access_tokens (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_oauth_access_tokens_tenant "
        "ON mcp_oauth_access_tokens (tenant_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_oauth_access_tokens")
    op.execute("DROP TABLE IF EXISTS mcp_oauth_connections")
    op.execute("DROP TABLE IF EXISTS mcp_oauth_codes")
    op.execute("DROP TABLE IF EXISTS mcp_oauth_clients")
