"""Foodics branch -> Sayvors location mapping

``pos_branch_links`` keeps one row per Foodics branch with the Sayvors
channel it feeds. channel_id is SET NULL on channel deletion, so a removed
location just becomes unmapped again.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261216100000
Revises: 20261215100000
Create Date: 2026-12-13
"""
from alembic import op

revision = "20261216100000"
down_revision = "20261215100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pos_branch_links (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            connection_id VARCHAR(36) NOT NULL
                REFERENCES pos_connections(id) ON DELETE CASCADE,
            foodics_branch_id VARCHAR(64) NOT NULL,
            foodics_branch_name VARCHAR(200),
            channel_id VARCHAR(36)
                REFERENCES channels(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_pos_branch_links_connection_branch
                UNIQUE (connection_id, foodics_branch_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_branch_links_connection_id "
        "ON pos_branch_links (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pos_branch_links_channel_id "
        "ON pos_branch_links (channel_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS pos_branch_links")
