"""AI post recommendations

One row per generated idea, deduped per tenant by a hash of its title, with
the signals it was grounded in stored alongside it.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261224100000
Revises: 20261223100000
Create Date: 2026-12-14
"""
from alembic import op

revision = "20261224100000"
down_revision = "20261223100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS post_recommendations (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            dedupe_key VARCHAR(64) NOT NULL,
            title VARCHAR(200) NOT NULL,
            description TEXT NOT NULL,
            hashtags JSON NOT NULL DEFAULT '[]',
            keywords JSON NOT NULL DEFAULT '[]',
            rationale VARCHAR(600),
            best_time VARCHAR(60),
            score DOUBLE PRECISION NOT NULL DEFAULT 0,
            signals JSON NOT NULL DEFAULT '{}',
            status VARCHAR(12) NOT NULL DEFAULT 'new',
            published_at TIMESTAMPTZ,
            dismissed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_post_recommendations_dedupe UNIQUE (tenant_id, dedupe_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_recommendations_tenant_id "
        "ON post_recommendations (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_recommendations_tenant_status "
        "ON post_recommendations (tenant_id, status, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS post_recommendations")
