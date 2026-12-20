"""Sayvors Guard tables: GBP state snapshots + field-level change history.

Adds:
  * guard_states  - one current snapshot/schedule row per Google channel.
  * guard_changes - append-only field differences with old/new values so a
                    human can review and restore through the approval queue.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261231230000
Revises: 20261231220000
Create Date: 2026-12-19
"""
from alembic import op

revision = "20261231230000"
down_revision = "20261231220000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_states ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "channel_id VARCHAR(36) NOT NULL REFERENCES channels(id) ON DELETE CASCADE, "
        "location_id VARCHAR(128) NOT NULL, "
        "monitor_enabled BOOLEAN NOT NULL DEFAULT true, "
        "fields JSON NOT NULL DEFAULT '{}', "
        "performance JSON, "
        "last_checked_at TIMESTAMPTZ, "
        "next_check_at TIMESTAMPTZ, "
        "last_changed_at TIMESTAMPTZ, "
        "last_error TEXT, "
        "consecutive_failures INTEGER NOT NULL DEFAULT 0, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guard_states_channel UNIQUE (channel_id)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_states_tenant_updated "
        "ON guard_states (tenant_id, updated_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_states_due "
        "ON guard_states (monitor_enabled, next_check_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_states_tenant_location "
        "ON guard_states (tenant_id, location_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_changes ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "channel_id VARCHAR(36) NOT NULL REFERENCES channels(id) ON DELETE CASCADE, "
        "location_id VARCHAR(128) NOT NULL, "
        "field VARCHAR(64) NOT NULL, "
        "label VARCHAR(120) NOT NULL, "
        "old_value JSON, "
        "new_value JSON, "
        "source VARCHAR(16) NOT NULL DEFAULT 'scheduled', "
        "detected_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "acknowledged_at TIMESTAMPTZ, "
        "acknowledged_by VARCHAR(36), "
        "restored_at TIMESTAMPTZ, "
        "restored_by VARCHAR(36), "
        "restore_request_id VARCHAR(36), "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_changes_tenant_detected "
        "ON guard_changes (tenant_id, detected_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_changes_channel_detected "
        "ON guard_changes (channel_id, detected_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_changes_channel_field "
        "ON guard_changes (channel_id, field, detected_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_guard_changes_channel_field")
    op.execute("DROP INDEX IF EXISTS ix_guard_changes_channel_detected")
    op.execute("DROP INDEX IF EXISTS ix_guard_changes_tenant_detected")
    op.execute("DROP TABLE IF EXISTS guard_changes")
    op.execute("DROP INDEX IF EXISTS ix_guard_states_tenant_location")
    op.execute("DROP INDEX IF EXISTS ix_guard_states_due")
    op.execute("DROP INDEX IF EXISTS ix_guard_states_tenant_updated")
    op.execute("DROP TABLE IF EXISTS guard_states")
