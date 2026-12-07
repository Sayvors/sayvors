"""recognized (earned) revenue on the monthly finance row

Adds the accrual view of a prepaid term next to the cash received: the term
amount spread over its days and prorated to the month.

Revision ID: 20261207160000
Revises: 20261207120000
Create Date: 2026-12-07 16:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261207160000"
down_revision: Union[str, None] = "20261207120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tenant_finance_month ADD COLUMN IF NOT EXISTS "
        "recognized_cents INTEGER NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE tenant_finance_month DROP COLUMN IF EXISTS recognized_cents"
    )
