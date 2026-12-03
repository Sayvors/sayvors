"""Tenant-owned focused keyword radar over Google review topics.

Revision ID: 20261203120000
Revises: 20261202120000

The table stores only the tenant's topic selection. Counts are derived from
the per-location ``benchmark_places.review_topics`` the scraper already fills,
so a sync can never leave a stale rollup behind. ``keyword_key`` is the folded
form (case + Arabic variants) used for dedupe and matching.
"""
from alembic import op

revision = "20261203120000"
down_revision = "20261202120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS focused_keywords (
            id VARCHAR(36) PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            keyword VARCHAR(120) NOT NULL,
            keyword_key VARCHAR(120) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_focused_keywords_tenant_id "
        "ON focused_keywords (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_focused_keywords_tenant_created "
        "ON focused_keywords (tenant_id, created_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_focused_keyword_tenant_key "
        "ON focused_keywords (tenant_id, keyword_key)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_focused_keyword_tenant_key")
    op.execute("DROP INDEX IF EXISTS ix_focused_keywords_tenant_created")
    op.execute("DROP INDEX IF EXISTS ix_focused_keywords_tenant_id")
    op.execute("DROP TABLE IF EXISTS focused_keywords")
