"""Instagram Autopilot: per-channel comment automation settings + decisions

Adds ``instagram_automation_settings`` (enabled, auto-reply, auto-hide,
dry-run, confidence threshold, daily cap) and the decision/outcome columns on
``channel_comments`` that make acting on a comment idempotent.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261209120000
Revises: 20261209110000
Create Date: 2026-12-09
"""
from alembic import op

revision = "20261209120000"
down_revision = "20261209110000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS instagram_automation_settings (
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
            CONSTRAINT uq_instagram_automation_settings_channel UNIQUE (channel_id)
        )
        """
    )
    for column, ddl in (
        ("decision", "VARCHAR(16)"),
        ("decision_reason", "VARCHAR(500)"),
        ("decision_confidence", "DOUBLE PRECISION"),
        ("action_status", "VARCHAR(16)"),
        ("action_error", "VARCHAR(500)"),
    ):
        op.execute(
            f"ALTER TABLE channel_comments ADD COLUMN IF NOT EXISTS {column} {ddl}"
        )


def downgrade() -> None:
    for column in (
        "action_error", "action_status",
        "decision_confidence", "decision_reason", "decision",
    ):
        op.execute(f"ALTER TABLE channel_comments DROP COLUMN IF EXISTS {column}")
    op.execute("DROP TABLE IF EXISTS instagram_automation_settings")
