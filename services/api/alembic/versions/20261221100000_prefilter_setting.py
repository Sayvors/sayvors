"""The deterministic comment pre-filter switch

Adds use_prefilter to the Instagram and Facebook automation settings: the
free stage that settles emoji-only comments, the account's own comments and
bare thank-yous without calling the reply model.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261221100000
Revises: 20261220100000
Create Date: 2026-12-14
"""
from alembic import op

revision = "20261221100000"
down_revision = "20261220100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE instagram_automation_settings ADD COLUMN IF NOT EXISTS "
        "use_prefilter BOOLEAN NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE facebook_automation_settings ADD COLUMN IF NOT EXISTS "
        "use_prefilter BOOLEAN NOT NULL DEFAULT true"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE instagram_automation_settings DROP COLUMN IF EXISTS use_prefilter")
    op.execute("ALTER TABLE facebook_automation_settings DROP COLUMN IF EXISTS use_prefilter")
