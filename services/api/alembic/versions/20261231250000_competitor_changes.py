"""Guard competitor change monitoring: audit table for tracked competitor changes.

Adds ``competitor_changes`` written when an approved competitor refresh sees
a rating/review-count/name/category/address change on a tracked peer.

Revision ID: 20261231250000
Revises: 20261231240000
Create Date: 2026-12-20
"""
from alembic import op

revision = "20261231250000"
down_revision = "20261231240000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS competitor_changes ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "place_id VARCHAR(255) NOT NULL, "
        "competitor_name VARCHAR(255) NOT NULL, "
        "field VARCHAR(64) NOT NULL, "
        "label VARCHAR(120) NOT NULL, "
        "old_value JSON, "
        "new_value JSON, "
        "source VARCHAR(20) NOT NULL DEFAULT 'google_places', "
        "detected_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_competitor_changes_tenant_detected "
        "ON competitor_changes (tenant_id, detected_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_competitor_changes_tenant_place_detected "
        "ON competitor_changes (tenant_id, place_id, detected_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_competitor_changes_tenant_id "
        "ON competitor_changes (tenant_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS competitor_changes")
