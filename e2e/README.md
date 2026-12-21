# Local E2E smoke tests (Playwright, Python)

These tests run **locally only** — they are intentionally not wired into
GitHub Actions or deploy workflows. They use the existing Python Playwright
dependency from `services/api/pyproject.toml` and a Chromium browser.

## Prerequisites

1. Local API running on `http://127.0.0.1:8000` with local Postgres + Redis
   (and Kafka for `/readyz`), using a development/test environment
   (`services/api/.env`).
2. Local web dev server running on `:3000` (`cd apps/web && npm run dev`).
   Because `services/api` defaults to `COOKIE_DOMAIN=.sayvors.com`, the runner
   defaults to `https://dev-web.sayvors.com` (the repo's tunnel to that local
   web server). If you clear `COOKIE_DOMAIN=` in `services/api/.env` and
   restart the API (host-only cookies), use
   `--web-url http://localhost:3000` or `E2E_WEB_URL=http://localhost:3000`.
3. Admin app: either already running on `http://localhost:3001`, or let the
   runner start it temporarily (`apps/admin`, stopped when the run finishes).
4. Playwright Chromium installed in the repo venv (already cached on this
   machine):
   ```bash
   .venv\Scripts\python.exe -m playwright install chromium
   ```

## Run

From the repo root:

```bash
.venv\Scripts\python.exe e2e\local_e2e.py
```

Optional overrides:

```powershell
$env:E2E_WEB_URL = "https://dev-web.sayvors.com"  # or http://localhost:3000 with COOKIE_DOMAIN cleared
$env:E2E_API_URL = "http://127.0.0.1:8000"
$env:E2E_ADMIN_URL = "http://localhost:3001"
$env:E2E_NO_START_ADMIN = "1"   # require admin already running
.venv\Scripts\python.exe e2e\local_e2e.py --headed
```

## Safety

- Refuses to run unless `ENVIRONMENT` is `development`/`test` and the
  `DATABASE_URL` host is localhost/127.0.0.1.
- Creates a temporary verified user and admin operator in the local DB and
  deletes them in a `finally` block.
- Failure screenshots are written to `e2e/artifacts/` (gitignored).

## Current coverage

| Check | Flow |
|---|---|
| `api-readyz` | `GET /readyz` is 200 and database/redis are `ok`; public OAuth/MCP discovery metadata + `/api/v1/mcp/docs` return 200; unauthenticated `/api/v1/mcp` returns 401 |
| `web-auth-flow` | unauthenticated `/dashboard` → `/login`; invalid login inline error; seeded user login → dashboard with sidebar and user name; reload keeps session; profile menu Sign out → `/login` |
| `web-feature-surfaces` | authenticated API contracts (`/auth/me`, `/channels`, `/billing/budget`, `/billing/entitlements`, `/team/context`, `/onboarding`, MCP pending count, unread count) and route smoke across `/dashboard` channels, reviews, locations, databank, approvals, billing, usage, settings, analytics, reports |
| `web-onboarding-flow` | newly verified non-onboarded user logs in → lands on `/onboarding` and renders “Welcome to Sayvors” |
| `admin-console-flow` | superadmin login → `/overview` loads without error state; route smoke across tenants (sees seeded tenant), revenue, plans-pricing, usage, jobs, logs, backups, meta-events, llms, voice, asr, embeddings, operators, audit-log; Sign out → `/login` |

App-level browser errors (uncaught `pageerror` / unexpected console errors) and
5xx API responses during route smoke fail the run. Artifacts are saved on
failure.

## Not covered yet

- Signup + email/OTP verification and password reset.
- Multi-step onboarding saves, channel connection callbacks, live inbox send,
  billing plan-request mutations, MCP approval/execute actions, tenant team
  invites/roles.
- Data-rich seeded review/databank/report flows.
- Live external providers (Google/Meta/X/Resend/LLM) — keep those mocked or
  deferred to staging smoke checks.
