"""Index MCP approval execution claims for stale-claim recovery.

Approved MCP actions now execute on the unified jobs worker; a crash after
claim leaves ``mcp_approval_requests.status='executing'``. The reaper sweeps
stale executing rows across tenants by status + execution_started_at, so add
a matching composite index. No columns change.

Revision ID: 20261231300000
Revises: 20261231295000
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231300000"
down_revision = "20261231295000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Postgres enforces the job_type enum; SQLite tests do not. Add the new
    # worker job type outside a transaction (same pattern as earlier job-type
    # migrations). Idempotent so re-running the migration is safe.
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE job_type ADD VALUE IF NOT EXISTS 'mcp.execute_action'"
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_mcp_approval_requests_status_started "
        "ON mcp_approval_requests (status, execution_started_at)"
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX IF EXISTS ix_mcp_approval_requests_status_started"
    )
    # PostgreSQL cannot remove an enum value while jobs may reference it; the
    # value is inert once the async execution code is gone.
