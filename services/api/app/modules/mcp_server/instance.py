"""The shared MCPServer instance and its client-facing instructions.

Kept apart from ``server.py`` so tool modules can register against the same
instance without importing the ASGI app builder (which would be circular).
"""
from __future__ import annotations

from mcp.server import MCPServer

from .widgets import apps as mcp_apps

INSTRUCTIONS = (
    "Sayvors gives you access to one business's tenant-scoped customer data: "
    "locations, Google reviews, review growth, inbox/conversations, leads, "
    "social comments/mentions, performance and benchmark snapshots, "
    "AI-visibility research, monthly reports, local rank-grid runs, Guard "
    "profile-change history and Foodics/POS context. For 'how many reviews do "
    "I have' or general business health, call sayvors_business_overview first, "
    "then sayvors_business_facts and sayvors_list_locations for ids; use "
    "sayvors_today_brief for what needs attention. When asked for a review link "
    "to share with a customer or friend, return the public Sayvors-hosted link "
    "from sayvors_list_locations (or from a review-request draft), never a "
    "Google Maps URL. Anyone can open that link without signing in; it shows "
    "only the location's public details, sends 3-5 star visitors to Google "
    "reviews and collects 1-2 star private feedback in Sayvors. Use channel ids from "
    "sayvors_list_integrations for inbox, social and Foodics tools. Read "
    "sayvors://facts, sayvors://locations, sayvors://today-brief, "
    "sayvors://approvals, sayvors://rank-grid/latest, sayvors://guard/changes, "
    "sayvors://links and sayvors://skills for stable workspace context and "
    "operating playbooks; MCP prompts also start guided workflows. Include "
    "absolute dashboard links when pointing the user to Sayvors screens. Never "
    "claim you changed anything - reads never mutate; sayvors:draft tools "
    "prepare drafts/approval requests, sayvors:write tools make routine internal "
    "ticket changes, and sayvors:publish tools only create approval-gated "
    "requests. Executable requests wait for a human in Sayvors unless the "
    "workspace explicitly enabled Auto Pilot for that feature area. Sayvors "
    "Guard tools report Google Business Profile field changes and can request "
    "an approval-gated restore of previous values. Every call is tenant-scoped "
    "by the connection's credential and audit-logged; some tools read only "
    "stored snapshots or rollups and state that boundary in their output. "
    "VISUALIZATION: when an answer contains a time series, branch/category "
    "comparison, distribution, ranking or other analytics trend, call "
    "sayvors_create_chart automatically — even when the user did not ask for a "
    "chart or picture — and include the returned image in the reply. Use a "
    "curated dataset (google_performance, reviews_over_time, review_sentiment, "
    "tickets_by_status, location_comparison, local_rank_grid) when it fits, or "
    "pass exact values from prior tool results as data for ad-hoc charts. "
    "Never draw ASCII charts, never invent numbers, and do not chart a single "
    "value or a plain list. The chart renderer is server-side and spends no "
    "workspace AI credits; the connector uses its own model tokens."
)

mcp = MCPServer("sayvors_mcp", instructions=INSTRUCTIONS, extensions=[mcp_apps])
