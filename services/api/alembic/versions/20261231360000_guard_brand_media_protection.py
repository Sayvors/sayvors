"""Sayvors Guard brand protection: gallery + review media protection.

Adds:
  * guard_media_items   - one tracking row per Google gallery/review media
                          item with baseline/pending/clean/suspicious state,
                          content SHA-256, bounded verdict JSON, storage key
                          and alert link.
  * guard_brand_scans media counters: media_checked, media_baselined,
                          media_flagged, media_error.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231360000
Revises: 20261231350000
Create Date: 2026-12-24
"""
from alembic import op

revision = "20261231360000"
down_revision = "20261231350000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_media_items ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "brand_id VARCHAR(36) NOT NULL REFERENCES guard_brands(id) ON DELETE CASCADE, "
        "channel_id VARCHAR(36), "
        "place_id VARCHAR(255) NOT NULL, "
        "location_id VARCHAR(200), "
        "source VARCHAR(16) NOT NULL DEFAULT 'gallery', "
        "google_name VARCHAR(512) NOT NULL, "
        "parent_review_id VARCHAR(512), "
        "media_kind VARCHAR(16) NOT NULL DEFAULT 'image', "
        "content_sha256 VARCHAR(64), "
        "status VARCHAR(16) NOT NULL DEFAULT 'pending', "
        "verdict JSON NOT NULL DEFAULT '{}', "
        "storage_key VARCHAR(512), "
        "alert_id VARCHAR(36), "
        "attempts INTEGER NOT NULL DEFAULT 0, "
        "first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "checked_at TIMESTAMPTZ, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guard_media_item_key UNIQUE (brand_id, channel_id, source, google_name)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_media_items_tenant_id "
        "ON guard_media_items (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_media_brand_status "
        "ON guard_media_items (brand_id, status)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_media_brand_sha "
        "ON guard_media_items (brand_id, content_sha256)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_media_tenant_seen "
        "ON guard_media_items (tenant_id, first_seen_at)"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "media_checked INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "media_baselined INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS "
        "media_flagged INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE guard_brand_scans ADD COLUMN IF NOT EXISTS media_error TEXT"
    )


def downgrade() -> None:
    for column in ("media_checked", "media_baselined", "media_flagged", "media_error"):
        op.execute(f"ALTER TABLE guard_brand_scans DROP COLUMN IF EXISTS {column}")
    op.execute("DROP TABLE IF EXISTS guard_media_items")
