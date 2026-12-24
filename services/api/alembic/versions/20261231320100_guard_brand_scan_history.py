"""Sayvors Guard brand protection: scan history and results.

Adds ``guard_brand_scans`` so every manual or scheduled brand scan records its
outcome (queries, candidates, new alerts, error). Bounded summary rows only.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231320100
Revises: 20261231320000
Create Date: 2026-12-23
"""
from alembic import op

revision = "20261231320100"
down_revision = "20261231320000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_brand_scans ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "brand_id VARCHAR(36) NOT NULL REFERENCES guard_brands(id) ON DELETE CASCADE, "
        "source VARCHAR(16) NOT NULL DEFAULT 'scheduled', "
        "status VARCHAR(16) NOT NULL DEFAULT 'ok', "
        "queries INTEGER NOT NULL DEFAULT 0, "
        "candidates INTEGER NOT NULL DEFAULT 0, "
        "alerts_created INTEGER NOT NULL DEFAULT 0, "
        "alerts JSON NOT NULL DEFAULT '[]', "
        "error TEXT, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_brand_scans_tenant_id "
        "ON guard_brand_scans (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_brand_scans_brand_created "
        "ON guard_brand_scans (brand_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_brand_scans_tenant_created "
        "ON guard_brand_scans (tenant_id, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_guard_brand_scans_tenant_created")
    op.execute("DROP INDEX IF EXISTS ix_guard_brand_scans_brand_created")
    op.execute("DROP INDEX IF EXISTS ix_guard_brand_scans_tenant_id")
    op.execute("DROP TABLE IF EXISTS guard_brand_scans")
