"""Hourly Autopilot action caps + atomic action timestamps.

Adds ``hourly_action_cap`` (default 5) to the Instagram, Facebook and X
automation settings tables, and ``action_started_at`` to channel_comments
and x_mentions so the daily/hourly caps count real automated actions (done or
in-flight) instead of unrelated row updates.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231220000
Revises: 20261231210000
Create Date: 2026-12-19
"""
from alembic import op

revision = "20261231220000"
down_revision = "20261231210000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE instagram_automation_settings ADD COLUMN IF NOT EXISTS "
        "hourly_action_cap INTEGER NOT NULL DEFAULT 5"
    )
    op.execute(
        "ALTER TABLE facebook_automation_settings ADD COLUMN IF NOT EXISTS "
        "hourly_action_cap INTEGER NOT NULL DEFAULT 5"
    )
    op.execute(
        "ALTER TABLE x_automation_settings ADD COLUMN IF NOT EXISTS "
        "hourly_action_cap INTEGER NOT NULL DEFAULT 5"
    )
    op.execute(
        "ALTER TABLE channel_comments ADD COLUMN IF NOT EXISTS "
        "action_started_at TIMESTAMP WITH TIME ZONE"
    )
    op.execute(
        "ALTER TABLE x_mentions ADD COLUMN IF NOT EXISTS "
        "action_started_at TIMESTAMP WITH TIME ZONE"
    )
    op.execute(
        "UPDATE channel_comments SET action_started_at = "
        "COALESCE(updated_at, created_at) "
        "WHERE action_status = 'done' AND action_started_at IS NULL"
    )
    op.execute(
        "UPDATE x_mentions SET action_started_at = "
        "COALESCE(liked_at, replied_at, received_at) "
        "WHERE action_status = 'done' AND action_started_at IS NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_channel_comments_action_cap "
        "ON channel_comments (channel_id, action_status, action_started_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_x_mentions_action_cap "
        "ON x_mentions (channel_id, action_status, action_started_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_x_mentions_action_cap")
    op.execute("DROP INDEX IF EXISTS ix_channel_comments_action_cap")
    op.execute("ALTER TABLE x_mentions DROP COLUMN IF EXISTS action_started_at")
    op.execute("ALTER TABLE channel_comments DROP COLUMN IF EXISTS action_started_at")
    op.execute("ALTER TABLE x_automation_settings DROP COLUMN IF EXISTS hourly_action_cap")
    op.execute("ALTER TABLE facebook_automation_settings DROP COLUMN IF EXISTS hourly_action_cap")
    op.execute("ALTER TABLE instagram_automation_settings DROP COLUMN IF EXISTS hourly_action_cap")
