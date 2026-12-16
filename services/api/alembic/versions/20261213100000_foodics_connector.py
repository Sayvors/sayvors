"""Foodics POS connector: per-tenant connections + OAuth state

Creates ``pos_connections`` (one authorized POS connection per tenant and
provider, encrypted access token, lifecycle status) and
``foodics_oauth_transactions`` (hashed, tenant-bound, browser-bound,
single-use OAuth state).

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261213100000
Revises: 20261212100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261213100000"
down_revision = "20261212100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS foodics_oauth_transactions (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            state_hash VARCHAR(64) NOT NULL,
            browser_hash VARCHAR(64),
            status VARCHAR(16) NOT NULL DEFAULT 'pending',
            expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_foodics_oauth_transactions_state_hash "
        "ON foodics_oauth_transactions (state_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_foodics_oauth_transactions_tenant_id "
        "ON foodics_oauth_transactions (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_foodics_oauth_transactions_status "
        "ON foodics_oauth_transactions (status)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pos_connections (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            provider VARCHAR(20) NOT NULL DEFAULT 'foodics',
            business_id VARCHAR(64),
            business_name VARCHAR(200),
            access_token TEXT NOT NULL,
            scopes JSON NOT NULL DEFAULT '[]',
            status VARCHAR(16) NOT NULL DEFAULT 'active',
            connected_by VARCHAR(36),
            last_sync_at TIMESTAMPTZ,
            last_error VARCHAR(500),
            metadata_json JSON NOT NULL DEFAULT '{}',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_pos_connections_tenant_provider UNIQUE (tenant_id, provider)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_connections_tenant_id ON pos_connections (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_connections_tenant_status "
        "ON pos_connections (tenant_id, status)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pos_connections")
    op.execute("DROP TABLE IF EXISTS foodics_oauth_transactions")
