"""received payments on the monthly finance row

Adds the auto-computed cash received in a month (from purchased subscription
terms) next to the admin's confirmed `collected_cents`. The admin UI offers it
as a one-click suggestion, so this column never overwrites a reconciliation.

Revision ID: 20261207120000
Revises: 20261206150000
Create Date: 2026-12-07 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261207120000"
down_revision: Union[str, None] = "20261206150000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tenant_finance_month ADD COLUMN IF NOT EXISTS "
        "payments_cents INTEGER NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE tenant_finance_month DROP COLUMN IF EXISTS payments_cents"
    )
