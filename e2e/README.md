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
.venv\Scripts\python.exe e2e\local_e2e.py --verbose  # echo step log to stdout too
```

## Logs and artifacts

- Every run writes a timestamped step log to
  `e2e/artifacts/local-e2e-<UTC>.log` (fixture ids, each check start/end, each
  API/route/invite/OAuth step, cleanup status, and full tracebacks on failure).
  The path is printed as `Run log:` at the start and `Log:` at the end.
- Pass `--verbose` (`-v`) to also print those step lines to stdout.
- The runner only controls the temporary admin dev server log
  (`e2e/artifacts/admin-dev.log`). Local API and web server logs stay in the
  terminals that started them.
- Failure screenshots are written to `e2e/artifacts/` (gitignored).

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
| `web-feature-surfaces` | authenticated API contracts (`/auth/me`, `/channels`, `/billing/budget`, `/billing/entitlements`, `/team/context`, `/onboarding`, MCP pending count, unread count) and route smoke across channels, inbox, reviews, locations, databank, approvals, billing, plans, team, business-intake, usage, settings, analytics, reports |
| `web-onboarding-flow` | newly verified non-onboarded user logs in → `/onboarding`; clicks “Let’s go” then “Skip for now” → `/dashboard`; verifies `/auth/me.onboarded == true` |
| `auth-lifecycle-flow` | multi-step signup UI → verify-otp UI (known local Redis OTP, real email suppressed) → onboarding; forgot-password UI endpoint; seeded reset token → reset-password UI → login in a fresh context with the new password |
| `tenant-feature-mutations` | onboarding checklist PUT/GET merge; profile/intake PUT + GET persistence; billing request create/dedupe/list; MCP draft approval + executable approval queuing a durable `mcp.execute_action` job; team roles/invite create → invite preview UI → accept/create-account UI → active member check; inbox `/send` failure-row path + thread history |
| `oauth-callbacks` | Google/X/Meta callback endpoints reject missing/invalid/denied state with safe allowlisted redirect errors (missing-code, invalid-state, access-denied, unknown-provider) |
| `admin-console-flow` | superadmin login → `/overview` loads without error state; route smoke across tenants (sees seeded tenant), revenue, plans-pricing, usage, jobs, logs, backups, meta-events, llms, voice, asr, embeddings, operators, audit-log; Sign out → `/login` |

App-level browser errors (uncaught `pageerror` / unexpected console errors) and
5xx API responses during route smoke fail the run. Failure screenshots are
saved as artifacts; the step log is saved on every run.

## Not covered yet

- Real provider OAuth consent/token exchange (callbacks are tested for safe
  rejection; successful Google/Meta/X linking needs provider accounts/creds).
- Real Resend email delivery (local runner suppresses OTP email and installs a
  known code in local Redis; forgot-password still calls the real endpoint).
- Successful outbound provider send in the inbox (local runner tests the
  persisted failed-send path with no connected WhatsApp account; success needs
  a provider adapter mock/live account).
- Actual background worker execution of the MCP-approved job (approval is
  verified to queue the durable job; worker handlers are covered by backend
  tests).
- Data-rich seeded review/databank/report dashboards and multi-language UI.
