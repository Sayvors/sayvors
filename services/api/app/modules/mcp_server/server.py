"""Sayvors MCP server: the tenant's business data and approval-gated actions.

One server for every MCP client (ChatGPT connectors, Claude, Gemini, Siri
shortcuts, anything speaking MCP). The tenant comes from the bearer token
resolved by McpAuthMiddleware - never from a tool argument. Tools are scoped:
read tools analyse a business; draft/write tools make internal changes; and
request-only publish tools never act directly - external actions go through
the human approval queue and executor. See ``tooling.py`` for the scope
wrapper and ``docs/integrations/mcp.md`` for the catalog.

Tools live in ``mcp_server/tools/`` and register through ``tooling.py``,
which enforces scopes, per-credential rate limits, output bounds and the
``mcp_tool_calls`` audit row. This module is the composition root: the
instance, the ASGI app and its lifespan. Tool functions are re-exported here
for existing callers/tests.
"""
from __future__ import annotations

from .instance import INSTRUCTIONS, mcp
from . import prompts as _prompts  # noqa: F401 - importing registers prompts
from . import resources as _resources  # noqa: F401 - importing registers resources
from . import tools as _tools  # noqa: F401 - importing registers the tools
from .tools.overview import (
    sayvors_business_facts,
    sayvors_business_overview,
    sayvors_list_locations,
    sayvors_list_reports,
    sayvors_list_reviews,
    sayvors_list_tickets,
    sayvors_reviews_summary,
)

__all__ = [
    "INSTRUCTIONS",
    "mcp",
    "McpPathAliasMiddleware",
    "build_app",
    "session_lifespan",
    "sayvors_business_facts",
    "sayvors_business_overview",
    "sayvors_list_locations",
    "sayvors_list_reports",
    "sayvors_list_reviews",
    "sayvors_list_tickets",
    "sayvors_reviews_summary",
]


class McpPathAliasMiddleware:
    """Serve ``/api/v1/mcp`` exactly like ``/api/v1/mcp/`` without a 307.

    MCP clients POST JSON-RPC to the configured server URL; a redirect can
    drop the method, body or Authorization header. Rewriting the exact path
    before routing keeps both forms working.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("path") == "/api/v1/mcp":
            scope = dict(scope)
            scope["path"] = "/api/v1/mcp/"
        await self.app(scope, receive, send)


def build_app():
    """The ASGI app to mount: Streamable HTTP, stateless, behind our auth."""
    from .auth import McpAuthMiddleware
    from mcp.server.transport_security import TransportSecuritySettings

    inner = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        # The public host is the API's own domain; DNS-rebinding protection is
        # for localhost-style servers, and our auth gate is the real control.
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
    )
    return McpAuthMiddleware(inner)


def session_lifespan():
    """The MCP session manager's lifespan context.

    FastAPI does not run the lifespan of a mounted ASGI app, so the API's own
    lifespan enters this one around its yield.
    """
    return mcp.session_manager.run()
