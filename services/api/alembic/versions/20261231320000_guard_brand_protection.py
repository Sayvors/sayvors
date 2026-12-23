"""Sayvors Guard brand protection: brand, keywords, whitelist, threat alerts.

Adds:
  * guard_brands             - one brand identity per workspace.
  * guard_brand_keywords     - Arabic/English aliases searched via Places.
  * guard_whitelist_locations- official branch place ids + canonical values.
  * guard_alerts             - suspected fake listings and unauthorized edits.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231320000
Revises: 20261231310700
Create Date: 2026-12-23
"""
from alembic import op

revision = "20261231320000"
down_revision = "20261231310700"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_brands ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "name VARCHAR(160) NOT NULL, "
        "normalized_name VARCHAR(160) NOT NULL, "
        "region_code VARCHAR(8) NOT NULL DEFAULT 'SA', "
        "center_lat DOUBLE PRECISION, "
        "center_lng DOUBLE PRECISION, "
        "radius_meters INTEGER NOT NULL DEFAULT 15000, "
        "official_domains JSON NOT NULL DEFAULT '[]', "
        "alert_email VARCHAR(254), "
        "scan_enabled BOOLEAN NOT NULL DEFAULT true, "
        "scan_interval_hours INTEGER NOT NULL DEFAULT 12, "
        "last_scan_at TIMESTAMPTZ, "
        "next_scan_at TIMESTAMPTZ, "
        "last_scan_error TEXT, "
        "consecutive_failures INTEGER NOT NULL DEFAULT 0, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guard_brands_tenant UNIQUE (tenant_id)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_brands_tenant_id "
        "ON guard_brands (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_brands_scan_due "
        "ON guard_brands (scan_enabled, next_scan_at)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_brand_keywords ("
        "id VARCHAR(36) PRIMARY KEY, "
        "brand_id VARCHAR(36) NOT NULL REFERENCES guard_brands(id) ON DELETE CASCADE, "
        "keyword VARCHAR(160) NOT NULL, "
        "normalized_keyword VARCHAR(160) NOT NULL, "
        "language VARCHAR(8), "
        "enabled BOOLEAN NOT NULL DEFAULT true, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guard_brand_keywords_term UNIQUE (brand_id, normalized_keyword)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_brand_keywords_brand "
        "ON guard_brand_keywords (brand_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_whitelist_locations ("
        "id VARCHAR(36) PRIMARY KEY, "
        "brand_id VARCHAR(36) NOT NULL REFERENCES guard_brands(id) ON DELETE CASCADE, "
        "channel_id VARCHAR(36), "
        "place_id VARCHAR(255) NOT NULL, "
        "official_name VARCHAR(255), "
        "official_phone VARCHAR(40), "
        "official_website VARCHAR(500), "
        "address TEXT, "
        "lat DOUBLE PRECISION, "
        "lng DOUBLE PRECISION, "
        "source VARCHAR(16) NOT NULL DEFAULT 'google_channel', "
        "is_active BOOLEAN NOT NULL DEFAULT true, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guard_whitelist_brand_place UNIQUE (brand_id, place_id)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_whitelist_brand_active "
        "ON guard_whitelist_locations (brand_id, is_active)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_whitelist_channel "
        "ON guard_whitelist_locations (channel_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_alerts ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "brand_id VARCHAR(36) NOT NULL REFERENCES guard_brands(id) ON DELETE CASCADE, "
        "alert_type VARCHAR(24) NOT NULL, "
        "status VARCHAR(16) NOT NULL DEFAULT 'OPEN', "
        "place_id VARCHAR(255) NOT NULL, "
        "channel_id VARCHAR(36), "
        "guard_change_id VARCHAR(36), "
        "listing_name VARCHAR(255), "
        "address TEXT, "
        "google_maps_uri VARCHAR(1000), "
        "detected_value JSON NOT NULL DEFAULT '{}', "
        "expected_value JSON NOT NULL DEFAULT '{}', "
        "severity VARCHAR(16) NOT NULL DEFAULT 'high', "
        "confidence DOUBLE PRECISION, "
        "source VARCHAR(16) NOT NULL DEFAULT 'scheduled', "
        "source_keyword VARCHAR(160), "
        "first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "alerted_at TIMESTAMPTZ, "
        "reported_at TIMESTAMPTZ, "
        "resolved_at TIMESTAMPTZ, "
        "resolved_by VARCHAR(36), "
        "notes TEXT, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_alerts_tenant_id "
        "ON guard_alerts (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_alerts_tenant_status "
        "ON guard_alerts (tenant_id, status, first_seen_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_alerts_brand_place_type "
        "ON guard_alerts (brand_id, place_id, alert_type)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_alerts_channel "
        "ON guard_alerts (channel_id)"
    )
    # One active alert per brand/place/type; a resolved or ignored listing can
    # re-alert if it reappears later.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_guard_alerts_active "
        "ON guard_alerts (brand_id, place_id, alert_type) "
        "WHERE status IN ('OPEN', 'REPORTED')"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_guard_alerts_active")
    op.execute("DROP INDEX IF EXISTS ix_guard_alerts_channel")
    op.execute("DROP INDEX IF EXISTS ix_guard_alerts_brand_place_type")
    op.execute("DROP INDEX IF EXISTS ix_guard_alerts_tenant_status")
    op.execute("DROP INDEX IF EXISTS ix_guard_alerts_tenant_id")
    op.execute("DROP TABLE IF EXISTS guard_alerts")
    op.execute("DROP INDEX IF EXISTS ix_guard_whitelist_channel")
    op.execute("DROP INDEX IF EXISTS ix_guard_whitelist_brand_active")
    op.execute("DROP TABLE IF EXISTS guard_whitelist_locations")
    op.execute("DROP INDEX IF EXISTS ix_guard_brand_keywords_brand")
    op.execute("DROP TABLE IF EXISTS guard_brand_keywords")
    op.execute("DROP INDEX IF EXISTS ix_guard_brands_scan_due")
    op.execute("DROP INDEX IF EXISTS ix_guard_brands_tenant_id")
    op.execute("DROP TABLE IF EXISTS guard_brands")
