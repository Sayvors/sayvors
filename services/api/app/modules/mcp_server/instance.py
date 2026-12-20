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
    "sayvors_today_brief for what needs attention. Use channel ids from "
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
    "stored snapshots or rollups and state that boundary in their output."
)

mcp = MCPServer("sayvors_mcp", instructions=INSTRUCTIONS, extensions=[mcp_apps])
