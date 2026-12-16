"""Comment-context switches for the Autopilot settings

Adds use_post_context / use_thread_context to the Instagram and Facebook
automation settings: whether a decision may read the post a comment sits on
and the parent comment it replies to.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261220100000
Revises: 20261219100000
Create Date: 2026-12-14
"""
from alembic import op

revision = "20261220100000"
down_revision = "20261219100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE instagram_automation_settings ADD COLUMN IF NOT EXISTS "
        "use_post_context BOOLEAN NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE instagram_automation_settings ADD COLUMN IF NOT EXISTS "
        "use_thread_context BOOLEAN NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE facebook_automation_settings ADD COLUMN IF NOT EXISTS "
        "use_post_context BOOLEAN NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE facebook_automation_settings ADD COLUMN IF NOT EXISTS "
        "use_thread_context BOOLEAN NOT NULL DEFAULT true"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE instagram_automation_settings DROP COLUMN IF EXISTS use_thread_context")
    op.execute("ALTER TABLE instagram_automation_settings DROP COLUMN IF EXISTS use_post_context")
    op.execute("ALTER TABLE facebook_automation_settings DROP COLUMN IF EXISTS use_thread_context")
    op.execute("ALTER TABLE facebook_automation_settings DROP COLUMN IF EXISTS use_post_context")
