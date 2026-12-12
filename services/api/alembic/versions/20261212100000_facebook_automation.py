"""Facebook comment Autopilot settings

Adds ``facebook_automation_settings`` - the same switches as Instagram's
Autopilot (enabled, auto-reply, auto-hide, dry-run, confidence, daily cap)
for Facebook Pages. The decision columns already exist on the shared
``channel_comments`` table.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261212100000
Revises: 20261210100000
Create Date: 2026-12-12
"""
from alembic import op

revision = "20261212100000"
down_revision = "20261210100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS facebook_automation_settings (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            channel_id VARCHAR(36) NOT NULL
                REFERENCES channels(id) ON DELETE CASCADE,
            enabled BOOLEAN NOT NULL DEFAULT false,
            auto_reply BOOLEAN NOT NULL DEFAULT true,
            auto_hide BOOLEAN NOT NULL DEFAULT true,
            dry_run BOOLEAN NOT NULL DEFAULT false,
            min_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.75,
            daily_action_cap INTEGER NOT NULL DEFAULT 20,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_facebook_automation_settings_channel UNIQUE (channel_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS facebook_automation_settings")
