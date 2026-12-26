"""Canonical feature catalog for plan entitlements.

A single source of truth for the set of feature keys an admin can toggle
per plan. The admin UI renders one checkbox per entry here.

The catalog is a vocabulary, not an enforcement list. A key only has an effect
when a request path calls ``Entitlements.has_feature`` or
``check_feature(tenant_id, key)``. Today that is true for a small subset; the
full enforced-vs-catalog table lives in
``docs/security/plans-and-credits.md``. Adding a feature: add an entry below
and enforce it at the relevant write path. Removing one: delete the entry; old
plans simply keep a stale true that no code reads (harmless).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    label: str
    description: str
    # Whether the feature is on by default for a brand-new plan.
    default: bool = False


FEATURE_CATALOG: list[FeatureSpec] = [
    FeatureSpec("channels", "Channels", "Connect messaging channels (WhatsApp, Instagram, Facebook, Google).", True),
    FeatureSpec("messaging", "Messaging", "Send outbound messages in the inbox.", True),
    FeatureSpec("ai_replies", "AI replies", "AI-generated review replies and agent completions.", True),
    FeatureSpec("reviews", "Reviews", "Review management and auto-reply.", True),
    FeatureSpec("posts", "Posts", "Social media post publishing.", True),
    FeatureSpec("media", "Media", "Media library and uploads.", True),
    FeatureSpec("analytics", "Analytics", "Analytics dashboards and reports.", False),
    FeatureSpec("automation", "Automation", "Automation rules and triggers.", False),
    FeatureSpec("databank", "Knowledge base", "Databank / RAG knowledge base.", False),
    # Website crawling embeds every discovered page. It is deliberately
    # enterprise-only: manual business intake and file uploads cover the
    # free-trial and lower tiers at zero embedding cost.
    FeatureSpec("crawler", "Website crawler", "Automatically discover and embed pages from a website (Enterprise).", False),
    FeatureSpec("leads", "Leads", "Lead management and pipeline.", False),
    FeatureSpec("voice", "Voice", "Voice messages and TTS.", False),
    FeatureSpec("scheduling", "Scheduling", "Post scheduling.", False),
    FeatureSpec("assistant", "Assistant", "AI assistant chat.", False),
    FeatureSpec("social_response_style", "Social response style", "Customise AI tone/style for social replies.", True),
    FeatureSpec("bulk_edit_csv", "Bulk edit CSV", "Bulk-edit locations/posts via CSV upload.", False),
    FeatureSpec("benchmarking", "Benchmarking", "Competitor benchmarking dashboards.", False),
    FeatureSpec("benchmark_external", "External benchmark peers", "Nearby competitor data from Google Places / licensed crawlers (Pro).", False),
    FeatureSpec("verifications", "Verifications", "Verification workflows.", True),
    FeatureSpec("growth", "Growth insights", "Growth & conversion insights.", False),
    FeatureSpec("ticket_assignment", "Ticket assignment", "Assign tickets to team members.", False),
    FeatureSpec("voice_replies", "Voice replies (beta)", "Voice reply generation (beta).", False),
    # 2026-12 plan alignment (Core / Growth / Enterprise).
    FeatureSpec("reports", "Reports", "Monthly per-location reports, archives and email delivery.", False),
    FeatureSpec("employee_mentions", "Employee mentions", "Link customer review mentions to team members and track recognition.", False),
    FeatureSpec("social_inbox", "WhatsApp & social inbox", "WhatsApp, Instagram, Facebook and X inbox, leads and human handoff.", False),
    FeatureSpec("review_requests", "Review requests", "Send and track review requests via WhatsApp and email.", False),
    FeatureSpec("guard", "Guard alerts", "Guard profile monitoring, pending-edit detection, restore and photo alerts.", False),
    FeatureSpec("brand_protection", "Brand Protection", "Fake branch, lookalike domain and impersonation scans, report guides and evidence packets.", False),
    FeatureSpec("integrations_api", "Advanced integrations & API", "POS integrations such as Foodics and advanced integration actions.", False),
]

FEATURE_KEYS: set[str] = {f.key for f in FEATURE_CATALOG}


def feature_catalog_as_dicts() -> list[dict]:
    return [
        {"key": f.key, "label": f.label, "description": f.description, "default": f.default}
        for f in FEATURE_CATALOG
    ]


def default_features() -> dict[str, bool]:
    return {f.key: f.default for f in FEATURE_CATALOG}


def sanitize_features(raw: dict | None) -> dict[str, bool]:
    """Keep only known keys; coerce values to bool. Unknown keys dropped."""
    if not raw:
        return {}
    out: dict[str, bool] = {}
    for k, v in raw.items():
        if k in FEATURE_KEYS:
            out[k] = bool(v)
    return out
