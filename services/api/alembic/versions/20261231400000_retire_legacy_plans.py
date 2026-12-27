"""Retire legacy plans; keep only Free Trial, Core, Growth and Enterprise.

Revision ID: 20261231400000
Revises: 20261231390000
Create Date: 2026-12-27

The public catalog is Free Trial (hidden signup fallback), Core, Growth and
Enterprise. Older ``starter`` / ``pro`` subscribers move to Core and any
``growth-legacy`` subscribers move to Growth before the old plan rows are
deleted, so no tenant is left pointing at a removed plan.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20261231400000"
down_revision: Union[str, None] = "20261231390000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Move existing subscriptions first: tenant_subscriptions.plan_id is a
    # foreign key with ON DELETE RESTRICT, and legacy customers must keep
    # working access after the retired rows disappear.
    op.execute(
        """
        UPDATE tenant_subscriptions ts
        SET plan_id = replacement.id,
            updated_at = now()
        FROM plans legacy
        JOIN plans replacement ON replacement.slug = CASE
            WHEN legacy.slug = 'growth-legacy' THEN 'growth'
            WHEN legacy.slug = 'free' THEN 'free-trial'
            ELSE 'core'
        END
        WHERE ts.plan_id = legacy.id
          AND legacy.slug NOT IN ('free-trial', 'core', 'growth', 'enterprise')
        """
    )
    op.execute(
        """
        UPDATE users
        SET plan = CASE plan
            WHEN 'growth-legacy' THEN 'growth'
            WHEN 'free' THEN 'free-trial'
            ELSE 'core'
        END
        WHERE plan IS NOT NULL
          AND plan NOT IN ('free-trial', 'core', 'growth', 'enterprise')
          AND EXISTS (SELECT 1 FROM plans legacy WHERE legacy.slug = users.plan)
        """
    )
    # Keep historical term snapshots (plan_slug / plan_name) intact, but
    # repoint plan_id to the replacement row so nothing references deleted ids.
    op.execute(
        """
        UPDATE tenant_subscription_terms t
        SET plan_id = replacement.id
        FROM plans legacy
        JOIN plans replacement ON replacement.slug = CASE
            WHEN legacy.slug = 'growth-legacy' THEN 'growth'
            WHEN legacy.slug = 'free' THEN 'free-trial'
            ELSE 'core'
        END
        WHERE t.plan_id = legacy.id
          AND legacy.slug NOT IN ('free-trial', 'core', 'growth', 'enterprise')
        """
    )
    # Pending upgrade requests for a retired slug must target a live plan.
    op.execute(
        """
        UPDATE billing_requests
        SET plan_slug = CASE
            WHEN plan_slug = 'growth-legacy' THEN 'growth'
            WHEN plan_slug = 'free' THEN 'free-trial'
            ELSE 'core'
        END
        WHERE status = 'pending'
          AND plan_slug IS NOT NULL
          AND plan_slug NOT IN ('free-trial', 'core', 'growth', 'enterprise')
        """
    )
    # The four remaining rows stay active; free-trial remains hidden from the
    # public endpoint because is_public=false.
    op.execute(
        "UPDATE plans SET is_active = TRUE, updated_at = now() "
        "WHERE slug IN ('free-trial', 'core', 'growth', 'enterprise')"
    )
    op.execute(
        "DELETE FROM plans "
        "WHERE slug NOT IN ('free-trial', 'core', 'growth', 'enterprise')"
    )


def downgrade() -> None:
    """Irreversible cleanup.

    Deleted legacy plans and tenant/plan mappings cannot be reconstructed
    safely; restore from a backup if a rollback is ever required.
    """
    raise RuntimeError(
        "Retiring legacy plans is irreversible; restore from a backup to roll back."
    )
