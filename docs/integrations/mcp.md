# MCP Connector (AI connections)

How Sayvors exposes a business's data to MCP clients (ChatGPT connectors,
Claude, Gemini, Siri shortcuts, anything speaking the Model Context Protocol):
what authenticates it, what it can do, and what it deliberately cannot.

Implementation: `app/modules/mcp_server/`.

## Endpoint

- `POST /api/v1/mcp` - Streamable HTTP transport (stateless, JSON responses),
  served by the MCP Python SDK (`MCPServer`) mounted into the FastAPI app.
- Mounted ASGI app: FastAPI does not run a mounted app's lifespan, so the
  API's own lifespan enters the MCP session manager
  (`session_lifespan()` in `server.py`).

## Authentication and tenancy

- Per-tenant **personal access tokens**, created in Settings -> Connections
  (`/api/v1/mcp/tokens`): one per connector, named by the tenant.
- The raw token is shown **once**; only its SHA-256 hash and a short prefix
  are stored (`mcp_tokens`). Revoking sets `revoked_at` and takes effect on
  the next request. `last_used_at` is updated at most every 5 minutes.
- `McpAuthMiddleware` fronts the MCP app: `Authorization: Bearer svm_...`
  resolves the tenant and puts it in a context variable. Tools read the
  tenant ONLY from that context - never from a tool argument - so one
  tenant's client can never address another tenant's data.
- A missing, unknown or revoked token is a 401 with `WWW-Authenticate`;
  an auth-store failure is also a 401, never a 500.

## What it can do (read-only by design)

There is **no write tool**, so a connected assistant can analyse a business
but cannot change it:

| Tool | Returns |
|---|---|
| `sayvors_business_facts` | profile, hours, contact, services, locations (or one topic) |
| `sayvors_list_locations` | Google locations with the channel and location ids |
| `sayvors_list_reviews` | recent reviews (location, rating ceiling, limit) |
| `sayvors_reviews_summary` | volume, average rating, reply rate, sentiment, top topics |
| `sayvors_list_tickets` | tickets by status with their SLA state |
| `sayvors_list_reports` | the archived monthly reports and versions |

Tools return compact markdown. Every call opens its own short DB session.

## Connecting a client

1. Settings -> Connections -> name it ("ChatGPT") -> Create.
2. Copy the token and the MCP server URL (`<PUBLIC_API_URL>/api/v1/mcp`).
3. In the client, add a remote MCP server with that URL and the token as the
   bearer credential.

## Tests

`tests/test_mcp_server.py`: the bearer gate (401 without/with a revoked
token), the read-only catalog (no write tool may ever exist, every tool has a
description), tenant scoping of a tool, refusal without a tenant context, and
the token API (value shown once, prefix listed, revoke recorded).
