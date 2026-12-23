"""Sayvors Guard website brand protection fields.

Adds approved partner domains and website-scan toggle to ``guard_brands`` and
website scan metrics/errors to ``guard_brand_scans``. Idempotent.

Revision ID: 20261231320400
Revises: 20261231320300
Create Date: 2026-12-23
"""
from alembic import op

revision = "20261231320400"
down_revision = "20261231320300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_brands ADD COLUMN IF NOT EXISTS "
        "approved_domains JSON NOT NULL DEFAULT '[]'"
    )
    op.execute(
        "ALTER TABLE guard_brands ADD COLUMN IF NOT EXISTS "
        "website_scan_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "website_queries INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "website_candidates INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "website_error TEXT"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE guard_brand_scans DROP COLUMN IF EXISTS website_error")
    op.execute("ALTER TABLE guard_brand_scans DROP COLUMN IF EXISTS website_candidates")
    op.execute("ALTER TABLE guard_brand_scans DROP COLUMN IF EXISTS website_queries")
    op.execute("ALTER TABLE guard_brands DROP COLUMN IF EXISTS website_scan_enabled")
    op.execute("ALTER TABLE guard_brands DROP COLUMN IF EXISTS approved_domains")
