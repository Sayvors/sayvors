"""The shared MCPServer instance and its client-facing instructions.

Kept apart from ``server.py`` so tool modules can register against the same
instance without importing the ASGI app builder (which would be circular).
"""
from __future__ import annotations

from mcp.server import MCPServer

INSTRUCTIONS = (
    "Sayvors gives you read-only access to one business's customer data: "
    "locations, Google reviews, review growth, inbox/conversations, leads, "
    "social comments/mentions, performance and benchmark snapshots, "
    "AI-visibility research, monthly reports and Foodics/POS context. For "
    "'how many reviews do I have' or general business health, call "
    "sayvors_business_overview first, then sayvors_business_facts and "
    "sayvors_list_locations for ids; use sayvors_today_brief for what needs "
    "attention. Use channel ids from sayvors_list_integrations for inbox, "
    "social and Foodics tools. Never claim you changed anything - this "
    "server cannot send, publish or spend. If the connection has the "
    "sayvors:draft scope, sayvors_draft_* tools can prepare drafts and "
    "approval requests inside Sayvors; nothing is sent or published, and a "
    "human must approve in the web app. Sayvors Guard tools report Google "
    "Business Profile field changes and can request an approval-gated "
    "restore of previous values. Every call is tenant-scoped by the "
    "connection's credential and audit-logged; some tools read only stored "
    "snapshots or rollups and state that boundary in their output."
)

mcp = MCPServer("sayvors_mcp", instructions=INSTRUCTIONS)
