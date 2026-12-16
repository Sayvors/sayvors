# MCP Connector (AI connections)

How Sayvors exposes a business's data to MCP clients (Meta Muse, ChatGPT,
Claude, Gemini, Alexa+, shortcuts, anything speaking the Model Context
Protocol): what authenticates it, what it can do, and what it deliberately
cannot.

Implementation: `app/modules/mcp_server/` (`server.py`, `auth.py`,
`oauth.py`, `tokens_router.py`, `models.py`).

## Endpoint

- `POST /api/v1/mcp` - Streamable HTTP transport (stateless, JSON responses),
  served by the MCP Python SDK (`MCPServer`) mounted into the FastAPI app.
- `/api/v1/mcp` and `/api/v1/mcp/` are treated identically by
  `McpPathAliasMiddleware` so a POST never hits a 307 redirect that could drop
  method, body or Authorization.
- Public documentation page: `GET /api/v1/mcp/docs` (the URL submitted to
  connector directories).
- Mounted ASGI app: FastAPI does not run a mounted app's lifespan, so the API's
  own lifespan enters the MCP session manager (`session_lifespan()`).

## Authentication

### OAuth 2.1 account linking (recommended; Meta Muse / directory clients)

Discovery (public):

- `GET /.well-known/oauth-protected-resource` and
  `GET /.well-known/oauth-protected-resource/api/v1/mcp` -> `{resource,
  authorization_servers, bearer_methods_supported, scopes_supported,
  resource_documentation}`.
- `GET /.well-known/oauth-authorization-server` -> issuer + endpoints,
  `code_challenge_methods_supported: ["S256"]`, auth methods `none`,
  `client_secret_basic`, `client_secret_post`.
- Every 401 from the MCP app sends
  `WWW-Authenticate: Bearer realm="sayvors-mcp", resource_metadata="<base>/.well-known/oauth-protected-resource/api/v1/mcp"`.

Flow (`/api/v1/mcp/oauth/*`):

1. `POST /oauth/register` - Dynamic Client Registration (RFC 7591). Accepts
   exact redirect URIs: HTTPS, or HTTP on localhost/127.0.0.1/[::1] for native
   clients; no fragments/credentials; max 10. Public clients (`none`) use PKCE
   only; confidential clients receive `client_secret` once (hash stored).
2. `GET /oauth/authorize` - validates client, exact redirect URI, PKCE S256 and
   the single scope `sayvors:read`; redirects the browser to the Sayvors web
   consent page at `<FRONTEND_URL>/mcp/authorize`. Invalid client/redirect is a
   direct 400; later errors redirect back to the registered URI with `error`
   and `iss`.
3. Consent page (`apps/web/app/mcp/authorize`) - requires a logged-in Sayvors
   user with `settings.edit`; shows the client name and the read-only data
   list. `GET /oauth/authorize/info` returns the validated consent details;
   `POST /oauth/authorize/decision` records allow/deny (cookie + CSRF). Allow
   creates a 5-minute single-use code bound to `client_id`, exact
   `redirect_uri`, PKCE challenge, tenant/user and resource; redirect carries
   `code`, `state`, `iss`.
4. `POST /oauth/token` (CSRF-exempt; client auth + PKCE) - exchanges a code for
   an opaque `svo_at_...` access token (1 hour) and rotating `svo_rt_...`
   refresh token (30 days). Refresh rotates the hash; old refresh tokens fail.
   Responses are `Cache-Control: no-store`.
5. `POST /oauth/revoke` - RFC 7009 (always 200); client must authenticate.
6. Browser management (cookie + CSRF): `GET /oauth/connections` lists active
   OAuth grants; `DELETE /oauth/connections/{id}` revokes the connection and
   its access tokens immediately. Shown in Settings -> Connections.

Only `sayvors:read` is supported; no write scope exists. Every access code and
token is stored as a SHA-256 hash, never plaintext. Migration
`20261229120000_mcp_oauth.py`.

### Personal access tokens (custom connectors / CLI / Siri shortcuts)

- Per-tenant tokens created in Settings -> Connections
  (`/api/v1/mcp/tokens`): one per connector, named by the tenant.
- Raw `svm_...` value shown once; only SHA-256 hash + prefix stored. Revoking
  takes effect on the next request. Max 20 active tokens per tenant.
- `Authorization: Bearer svm_...` works with every MCP client that lets you
  set a bearer/API-key header.
- Tenant scope: `McpAuthMiddleware` resolves PAT or OAuth access token to
  `tenant_id` + scopes and puts them in context vars; tools read the tenant
  ONLY from that context, never from a tool argument. A missing/unknown/
  revoked token or auth-store failure is a 401, never a 500.
- The MCP endpoint and OAuth machine endpoints (`register`, `token`, `revoke`)
  are CSRF-exempt because they authenticate by Bearer/code/client secret, not
  cookies. `/api/v1/mcp/tokens`, `/oauth/connections` and `/oauth/authorize/decision`
  remain cookie APIs with CSRF protection.

## What it can do (read-only by design)

There is **no write tool**, so a connected assistant can analyse a business
but cannot change it:

| Tool | Returns |
|---|---|
| `sayvors_business_overview` | all-time and recent review counts, average rating, reply rate, locations, open/overdue tickets, per-location review table |
| `sayvors_business_facts` | profile, hours, contact, services, locations, team/owner (or one topic) |
| `sayvors_list_locations` | connected Google locations with channel and location ids |
| `sayvors_list_reviews` | recent Google reviews (location, rating ceiling, limit) |
| `sayvors_reviews_summary` | volume, average rating, reply rate, sentiment, top topics for a window |
| `sayvors_list_tickets` | tickets by status with severity and SLA state |
| `sayvors_list_reports` | archived monthly reports and versions |

Tools return compact markdown, open their own short DB session, and bound
arguments (row limits 1-100, date windows 1-365 days, per-location table 25
rows).

## Connecting a client

### Meta Muse (Custom Connector)

1. Settings -> Connections -> AI connections (MCP): create a connection named
   `Meta Muse`; copy the `svm_...` token and the MCP URL. The creation panel
   includes a **Copy Muse prompt** button for this exact setup.
2. Send the copied prompt to Muse. It gives Muse the endpoint URL
   (`<PUBLIC_API_URL>/api/v1/mcp`), the token and Bearer authentication; Muse
   creates the custom connector and asks for the token in its secure prompt.
3. If the client supports OAuth discovery, it follows the OAuth flow instead:
   discovery -> dynamic registration -> Sayvors sign-in + consent -> token.
4. Test with "Ask Sayvors how many reviews I got this month."
5. Directory listing: submit through `platform.muse.ai` using the production
   endpoint, public docs URL (`<PUBLIC_API_URL>/api/v1/mcp/docs`), privacy/
   terms URLs, icon, test workspace and credentials. See
   `docs/operations/muse-connector.md`.

### Generic MCP client (ChatGPT, Claude, Gemini, Alexa+, others)

1. Create a connection/token or use OAuth discovery if the client supports it.
2. Add remote MCP server URL `<PUBLIC_API_URL>/api/v1/mcp` with bearer auth.
3. Public HTTPS is required; Meta/OpenAI clouds cannot reach localhost.

## Tests

- `tests/test_mcp_server.py`: bearer gate, 401 metadata challenge, CSRF
  exemption for `/api/v1/mcp` with token API still protected, read-only
  catalog (including overview; no write-looking tool names), all seven tools
  called against seeded tables (caught the `render_topic` import regression),
  tenant scoping, refusal without tenant context, token API.
- `tests/test_mcp_oauth.py`: discovery metadata + docs page, 401 metadata,
  DCR validation/public/confidential, authorize validation + consent redirect
  + error redirects, full PKCE flow (wrong verifier does not consume code,
  single-use code, middleware context), refresh rotation + reuse rejection,
  connections list + disconnect revoke, deny redirect, revoke endpoint,
  confidential client auth.
- Frontend: consent page `apps/web/app/mcp/authorize/page.tsx` +
  `components/integrations/McpAuthorize.tsx`; connection management in
  `McpConnections.tsx`.
