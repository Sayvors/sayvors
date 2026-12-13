"""Foodics menu mirror into the catalog

``pos_product_links`` keys a Foodics product to one catalog item (the catalog
has no external-id column), stores the payload hash for cheap no-op syncs and
is SET NULL when the item is deleted by hand.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261217100000
Revises: 20261216100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261217100000"
down_revision = "20261216100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pos_product_links (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            connection_id VARCHAR(36) NOT NULL
                REFERENCES pos_connections(id) ON DELETE CASCADE,
            foodics_product_id VARCHAR(64) NOT NULL,
            catalog_item_id VARCHAR(36)
                REFERENCES catalog_items(id) ON DELETE SET NULL,
            payload_hash VARCHAR(64),
            foodics_updated_at VARCHAR(64),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_pos_product_links_connection_product
                UNIQUE (connection_id, foodics_product_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_product_links_connection_id "
        "ON pos_product_links (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_product_links_catalog_item_id "
        "ON pos_product_links (catalog_item_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pos_product_links")
