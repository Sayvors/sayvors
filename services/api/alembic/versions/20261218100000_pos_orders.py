"""Foodics order cache (Order Lens)

``pos_orders`` is a bounded local copy of a merchant's orders, keyed by
(connection, Foodics order id) so a webhook and a backfill never twin a row.
It is matched to an inbound contact by ``customer_phone_hash`` - the raw
phone is never stored - and feeds the ORDER block of the DM reply context.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261218100000
Revises: 20261217100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261218100000"
down_revision = "20261217100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pos_orders (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            connection_id VARCHAR(36) NOT NULL
                REFERENCES pos_connections(id) ON DELETE CASCADE,
            foodics_order_id VARCHAR(64) NOT NULL,
            reference VARCHAR(32),
            number VARCHAR(16),
            branch_id VARCHAR(64),
            branch_name VARCHAR(200),
            status VARCHAR(24),
            delivery_status VARCHAR(24),
            total_price DOUBLE PRECISION,
            business_date VARCHAR(10),
            customer_id VARCHAR(64),
            customer_phone_hash VARCHAR(64),
            items JSON NOT NULL DEFAULT '[]',
            opened_at VARCHAR(32),
            closed_at VARCHAR(32),
            provider_updated_at VARCHAR(32),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_pos_orders_connection_order
                UNIQUE (connection_id, foodics_order_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_orders_connection_id "
        "ON pos_orders (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_orders_customer "
        "ON pos_orders (connection_id, customer_phone_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_orders_business_date "
        "ON pos_orders (connection_id, business_date)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pos_orders")
