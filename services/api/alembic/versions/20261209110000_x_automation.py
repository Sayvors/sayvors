"""X Autopilot: per-channel automation settings + mention decision columns

Adds ``x_automation_settings`` (Autopilot switches per X channel: enabled,
auto-like, auto-reply, dry-run, confidence threshold, daily action cap) and
the decision/outcome columns on ``x_mentions`` that make acting on a mention
idempotent (``action_status`` is claimed atomically before any X call).

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261209110000
Revises: 20261209100000
Create Date: 2026-12-09
"""
from alembic import op

revision = "20261209110000"
down_revision = "20261209100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS x_automation_settings (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            channel_id VARCHAR(36) NOT NULL
                REFERENCES channels(id) ON DELETE CASCADE,
            enabled BOOLEAN NOT NULL DEFAULT false,
            auto_like BOOLEAN NOT NULL DEFAULT true,
            auto_reply BOOLEAN NOT NULL DEFAULT true,
            dry_run BOOLEAN NOT NULL DEFAULT false,
            min_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.75,
            daily_action_cap INTEGER NOT NULL DEFAULT 20,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_x_automation_settings_channel UNIQUE (channel_id)
        )
        """
    )
    for column, ddl in (
        ("decision", "VARCHAR(16)"),
        ("decision_reason", "VARCHAR(500)"),
        ("decision_confidence", "DOUBLE PRECISION"),
        ("action_status", "VARCHAR(16)"),
        ("liked_at", "TIMESTAMPTZ"),
        ("action_error", "VARCHAR(500)"),
    ):
        op.execute(
            f"ALTER TABLE x_mentions ADD COLUMN IF NOT EXISTS {column} {ddl}"
        )


def downgrade() -> None:
    for column in (
        "action_error", "liked_at", "action_status",
        "decision_confidence", "decision_reason", "decision",
    ):
        op.execute(f"ALTER TABLE x_mentions DROP COLUMN IF EXISTS {column}")
    op.execute("DROP TABLE IF EXISTS x_automation_settings")
