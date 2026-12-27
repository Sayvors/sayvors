"""Align the public plan catalog with Core / Growth / Enterprise.

Revision ID: 20261231390000
Revises: 20261231380000
Create Date: 2026-12-26

- Adds ``plans.is_public`` so legacy rows stay active for existing
  subscribers without leaking into the tenant/marketing catalog.
- Creates the Core plan (3 branches), reshapes Growth (5 branches) and
  Enterprise (unlimited, 20-branch sales floor), and gives each tier its
  full feature-flag map (including the new reports, employee mentions,
  social inbox, review requests, Guard, Brand Protection and integrations
  keys).
- Keeps ``free-trial`` active for signup/trial fallback, aligned to Core
  features and hidden from the public catalog.
- Keeps Starter/Pro active and hidden for existing subscribers; if any
  tenant was subscribed to the old Growth row, a hidden ``growth-legacy``
  copy is created and those subscriptions are moved to it so nothing is
  silently downgraded.
"""
from __future__ import annotations

import json
from typing import Sequence, Union

from alembic import op

revision: str = "20261231390000"
down_revision: Union[str, None] = "20261231380000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CORE = {
    "channels": True,
    "messaging": False,
    "ai_replies": True,
    "reviews": True,
    "posts": True,
    "media": True,
    "analytics": True,
    "automation": True,
    "databank": True,
    "crawler": False,
    "leads": False,
    "voice": False,
    "scheduling": True,
    "assistant": True,
    "social_response_style": True,
    "bulk_edit_csv": True,
    "benchmarking": True,
    "benchmark_external": True,
    "verifications": True,
    "growth": True,
    "ticket_assignment": True,
    "voice_replies": False,
    "reports": True,
    "employee_mentions": True,
    "social_inbox": False,
    "review_requests": False,
    "guard": False,
    "brand_protection": False,
    "integrations_api": False,
}

_GROWTH = {
    **_CORE,
    "messaging": True,
    "leads": True,
    "voice": True,
    "voice_replies": True,
    "social_inbox": True,
    "review_requests": True,
    "guard": True,
}

_ENTERPRISE = {key: True for key in _CORE}


def _lit(mapping: dict[str, bool]) -> str:
    return "'" + json.dumps(mapping, sort_keys=True) + "'::jsonb"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE plans ADD COLUMN IF NOT EXISTS is_public "
        "BOOLEAN NOT NULL DEFAULT TRUE"
    )

    # Preserve the old Growth entitlements for any tenant already subscribed
    # to it before reshaping the Growth row for the new catalog.
    op.execute(
        """
        INSERT INTO plans (
            id, slug, name, description, price_cents, included_credit_cents,
            max_channels, max_messages_per_month, max_locations,
            max_team_members, max_regenerations_day, max_campaigns_per_month,
            max_campaign_days, max_quick_research_month, max_deep_research_month,
            x_limits, features, is_active, is_public, sort_order,
            created_at, updated_at
        )
        SELECT
            gen_random_uuid()::text, 'growth-legacy', 'Growth (legacy)',
            description, price_cents, included_credit_cents, max_channels,
            max_messages_per_month, max_locations, max_team_members,
            max_regenerations_day, max_campaigns_per_month, max_campaign_days,
            max_quick_research_month, max_deep_research_month, x_limits,
            features, is_active, FALSE, 99, now(), now()
        FROM plans
        WHERE slug = 'growth'
          AND EXISTS (
              SELECT 1
              FROM tenant_subscriptions ts
              WHERE ts.plan_id = plans.id
          )
        ON CONFLICT (slug) DO NOTHING
        """
    )
    op.execute(
        """
        UPDATE tenant_subscriptions ts
        SET plan_id = legacy.id
        FROM plans old, plans legacy
        WHERE ts.plan_id = old.id
          AND old.slug = 'growth'
          AND legacy.slug = 'growth-legacy'
        """
    )
    op.execute(
        """
        UPDATE users u
        SET plan = 'growth-legacy'
        WHERE u.plan = 'growth'
          AND EXISTS (
              SELECT 1
              FROM tenant_subscriptions ts
              JOIN plans p ON p.id = ts.plan_id
              WHERE ts.tenant_id = u.id AND p.slug = 'growth-legacy'
          )
        """
    )

    core_json = _lit(_CORE)
    growth_json = _lit(_GROWTH)
    enterprise_json = _lit(_ENTERPRISE)

    # Core: copy numeric limits from Pro, change locations to 3 and set the
    # Core feature map. Idempotent on slug conflict.
    op.execute(
        f"""
        INSERT INTO plans (
            id, slug, name, description, price_cents, included_credit_cents,
            max_channels, max_messages_per_month, max_locations,
            max_team_members, max_regenerations_day, max_campaigns_per_month,
            max_campaign_days, max_quick_research_month, max_deep_research_month,
            x_limits, features, is_active, is_public, sort_order,
            created_at, updated_at
        )
        SELECT
            gen_random_uuid()::text, 'core', 'Core',
            'Control every branch - from 3 branches.', 10000, 10000,
            5, 25000, 3, 10, 100, p.max_campaigns_per_month,
            p.max_campaign_days, p.max_quick_research_month,
            p.max_deep_research_month, p.x_limits, {core_json},
            TRUE, TRUE, 1, now(), now()
        FROM plans p
        WHERE p.slug = 'pro'
        ON CONFLICT (slug) DO NOTHING
        """
    )

    op.execute(
        f"""
        UPDATE plans
        SET name = 'Growth',
            description = 'Run every channel, every day - from 5 branches.',
            max_locations = 5,
            features = {growth_json},
            is_active = TRUE,
            is_public = TRUE,
            sort_order = 2,
            updated_at = now()
        WHERE slug = 'growth'
        """
    )
    op.execute(
        f"""
        UPDATE plans
        SET name = 'Enterprise',
            description = 'Protect the whole brand - from 20 branches.',
            max_locations = NULL,
            features = {enterprise_json},
            is_active = TRUE,
            is_public = TRUE,
            sort_order = 3,
            updated_at = now()
        WHERE slug = 'enterprise'
        """
    )
    op.execute(
        f"""
        UPDATE plans
        SET description = 'Early-access tier: Core features for a limited time.',
            features = {core_json},
            is_active = TRUE,
            is_public = FALSE,
            sort_order = 0,
            updated_at = now()
        WHERE slug = 'free-trial'
        """
    )

    # Legacy active plans stay functional for existing subscribers but are
    # hidden from the catalog. Preserve the previously-ungated reports and
    # employee-mentions surfaces on Starter/Pro.
    op.execute(
        """
        UPDATE plans
        SET is_public = FALSE,
            features = COALESCE(features, '{}'::jsonb)
                || CASE WHEN COALESCE(features, '{}'::jsonb) ? 'reports'
                        THEN '{}'::jsonb ELSE '{"reports": true}'::jsonb END
                || CASE WHEN COALESCE(features, '{}'::jsonb) ? 'employee_mentions'
                        THEN '{}'::jsonb ELSE '{"employee_mentions": true}'::jsonb END,
            updated_at = now()
        WHERE slug IN ('starter', 'pro')
        """
    )
    op.execute(
        "UPDATE plans SET is_public = FALSE, updated_at = now() "
        "WHERE slug NOT IN ('core', 'growth', 'enterprise')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM plans WHERE slug = 'core'")
    op.execute(
        "UPDATE tenant_subscriptions ts SET plan_id = old.id "
        "FROM plans old, plans legacy "
        "WHERE ts.plan_id = legacy.id AND legacy.slug = 'growth-legacy' "
        "AND old.slug = 'growth'"
    )
    op.execute("DELETE FROM plans WHERE slug = 'growth-legacy'")
    op.execute("ALTER TABLE plans DROP COLUMN IF EXISTS is_public")
