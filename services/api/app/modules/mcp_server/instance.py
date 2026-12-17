"""The shared MCPServer instance and its client-facing instructions.

Kept apart from ``server.py`` so tool modules can register against the same
instance without importing the ASGI app builder (which would be circular).
"""
from __future__ import annotations

from mcp.server import MCPServer

INSTRUCTIONS = (
    "Sayvors gives you read-only access to one business's customer data: "
    "locations, Google reviews, review summaries, support tickets and monthly "
    "reports. For 'how many reviews do I have' or general business health, "
    "call sayvors_business_overview first (all-time totals plus the recent "
    "window). Use sayvors_business_facts for what the business is, then "
    "sayvors_list_locations for their ids. Never claim you changed anything "
    "- this server cannot write. Every call is tenant-scoped by the "
    "connection's credential and audit-logged."
)

mcp = MCPServer("sayvors_mcp", instructions=INSTRUCTIONS)
