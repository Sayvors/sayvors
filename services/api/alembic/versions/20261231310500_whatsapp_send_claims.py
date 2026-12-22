"""Add durable WhatsApp send claims (DUR-4).

The Meta Cloud API has no idempotency key. The consumer previously called the
provider and only then committed the inbox row, leaving a crash window where a
retried event sent the same message twice. Each logical send now commits a
claim row before the provider call; success stores the provider message id,
and a crashed ``sending`` claim fails closed instead of re-sending.

Idempotent: CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS.

Revision ID: 20261231310500
Revises: 20261231310400
Create Date: 2026-12-22
"""
from alembic import op

revision = "20261231310500"
down_revision = "20261231310400"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS whatsapp_send_claims (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            channel_id VARCHAR(36) NOT NULL
                REFERENCES channels(id) ON DELETE CASCADE,
            part_key VARCHAR(220) NOT NULL,
            content_type VARCHAR(32) NOT NULL DEFAULT 'text',
            status VARCHAR(16) NOT NULL DEFAULT 'sending',
            provider_message_id VARCHAR(200),
            channel_message_id VARCHAR(36),
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_whatsapp_send_claims_channel_part
                UNIQUE (channel_id, part_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_whatsapp_send_claims_tenant_created "
        "ON whatsapp_send_claims (tenant_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_whatsapp_send_claims_created "
        "ON whatsapp_send_claims (created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS whatsapp_send_claims")
