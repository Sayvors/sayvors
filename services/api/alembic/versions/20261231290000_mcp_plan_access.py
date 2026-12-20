"""Give legacy free-trial subscriptions an explicit 14-day term.

New signups now write period_start/period_end in the same transaction as the
trial grant. This backfill makes existing free-trial rows expire as well, while
paid subscriptions and legacy paid rows without a term stay untouched. It is
idempotent because it only updates rows whose period_end is still NULL.

Revision ID: 20261231290000
Revises: 20261231280000
Create Date: 2026-12-20
"""
from alembic import op

revision = "20261231290000"
down_revision = "20261231280000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE tenant_subscriptions AS s
        SET period_start = COALESCE(s.period_start, u.created_at),
            period_end = u.created_at + INTERVAL '14 days'
        FROM users AS u, plans AS p
        WHERE s.tenant_id = u.id
          AND s.plan_id = p.id
          AND p.slug = 'free-trial'
          AND s.period_end IS NULL
          AND u.created_at IS NOT NULL
        """
    )


def downgrade() -> None:
    """Data-only backfill is intentionally one-way.

    Clearing period_end would silently re-enable already-expired trials and
    erase a legitimate trial end written at signup.
    """
