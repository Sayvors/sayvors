"""Cross-tenant benchmark place cache.

Revision ID: 20261204120000
Revises: 20261203120000

One provider payload per public Google place variant, shared by every tenant
that saved it. Tenant rows stay the read model and are refreshed by fan-out, so
the table is safe to add without touching existing data. The backfill script
(``scripts/backfill_benchmark_place_cache.py``) can warm it from existing rows;
an empty table simply means the first sync fetches.

Admin controls added beside the cache:
- ``shared_place_cache_enabled`` — kill switch back to per-tenant fetches.
- ``manual_refresh_guard_seconds`` — how recently a manual Sync may reuse a
  fetch instead of paying for a duplicate provider call.
"""
from alembic import op

revision = "20261204120000"
down_revision = "20261203120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS benchmark_place_cache (
            id VARCHAR(36) PRIMARY KEY,
            place_id VARCHAR(255) NOT NULL,
            source VARCHAR(20) NOT NULL DEFAULT 'google_places',
            window_days INTEGER NOT NULL DEFAULT 90,
            language VARCHAR(8) NOT NULL DEFAULT 'en',
            payload JSON,
            payload_hash CHAR(64),
            fetched_at TIMESTAMPTZ,
            last_attempt_at TIMESTAMPTZ,
            last_error VARCHAR(300),
            fetch_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_benchmark_place_cache_place_id "
        "ON benchmark_place_cache (place_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_benchmark_place_cache_fetched "
        "ON benchmark_place_cache (fetched_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_bench_place_cache_variant "
        "ON benchmark_place_cache (place_id, source, window_days, language)"
    )
    op.execute(
        "ALTER TABLE benchmark_config ADD COLUMN IF NOT EXISTS "
        "shared_place_cache_enabled BOOLEAN NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE benchmark_config ADD COLUMN IF NOT EXISTS "
        "manual_refresh_guard_seconds INTEGER NOT NULL DEFAULT 90"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE benchmark_config DROP COLUMN IF EXISTS manual_refresh_guard_seconds"
    )
    op.execute(
        "ALTER TABLE benchmark_config DROP COLUMN IF EXISTS shared_place_cache_enabled"
    )
    op.execute("DROP INDEX IF EXISTS uq_bench_place_cache_variant")
    op.execute("DROP INDEX IF EXISTS ix_benchmark_place_cache_fetched")
    op.execute("DROP INDEX IF EXISTS ix_benchmark_place_cache_place_id")
    op.execute("DROP TABLE IF EXISTS benchmark_place_cache")
