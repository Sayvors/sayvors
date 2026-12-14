"""Foodics customer cache (Guest Graph)

``pos_customers`` is the returning customer's POS profile, keyed by
(connection, Foodics customer id) and matched to an inbound contact by
``phone_hash`` (the raw phone is never stored). Loyalty balance is only set
when Foodics actually sends it - never estimated.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261219100000
Revises: 20261218100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261219100000"
down_revision = "20261218100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pos_customers (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            connection_id VARCHAR(36) NOT NULL
                REFERENCES pos_connections(id) ON DELETE CASCADE,
            foodics_customer_id VARCHAR(64) NOT NULL,
            name VARCHAR(200),
            phone_hash VARCHAR(64),
            order_count INTEGER,
            last_order_at VARCHAR(32),
            loyalty_enabled BOOLEAN NOT NULL DEFAULT false,
            loyalty_points DOUBLE PRECISION,
            provider_updated_at VARCHAR(32),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_pos_customers_connection_customer
                UNIQUE (connection_id, foodics_customer_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_customers_connection_id "
        "ON pos_customers (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_customers_phone "
        "ON pos_customers (connection_id, phone_hash)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pos_customers")
