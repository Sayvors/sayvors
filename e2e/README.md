# Local E2E smoke tests (Playwright, Python)

These tests run **locally only** — they are intentionally not wired into
GitHub Actions or deploy workflows yet. They use the Python Playwright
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
4. Playwright Chromium installed in the repo venv:
   ```bash
   .venv\Scripts\python.exe -m playwright install chromium
   ```

## Run

From the repo root:

```bash
python e2e                 # every check
python e2e --mcp           # one area (see the suite table below)
python e2e --list          # print every check name
python e2e --only mcp-oauth-flow,reports-media
python e2e --skip inbox-ws-realtime
```

Debugging options:

```bash
python e2e --headed                  # watch the browser
python e2e --headed --slow-mo 300    # slow every action down
python e2e --trace                  # Playwright trace per context (playwright show-trace)
python e2e --video                  # browser video per context
python e2e -v                       # echo the step log to stdout
```

Environment overrides: `E2E_WEB_URL`, `E2E_API_URL`, `E2E_ADMIN_URL`,
`E2E_NO_START_ADMIN=1`, `E2E_ARTIFACTS_DIR`, `E2E_ADMIN_API_URL`,
`E2E_SLOW_MO_MS`.

## Suites (`--<area>`)

| Flag | Checks |
|---|---|
| `--surfaces` | api-readyz, web-feature-surfaces, dashboard-sweep |
| `--auth` | web-auth-flow, web-onboarding-flow, auth-lifecycle-flow, oauth-callbacks |
| `--admin` | admin-console-flow |
| `--mcp` | mcp-oauth-flow, mcp-pat-tokens, mcp-read-tools |
| `--inbox` | inbox-thread-actions, inbox-ws-realtime |
| `--reviews` | reviews-management, review-requests, review-backfill-policy |
| `--account` | account-export, account-settings |
| `--posts` | posts-drafts |
| `--rag` | databank-upload |
| `--settings` | settings-tabs, profile-settings |
| `--assistant` | ask-sayvors-chat |
| `--ai-visibility` | ai-visibility-prompts |
| `--workspace` | notifications-center, services-crud, tickets-queue, memory-queue, billing-profile |
| `--team` | team-role-crud, web-forms, team-members, team-invite-accept |
| `--tenant` | tenant-feature-mutations |
| `--isolation` | tenant-isolation |
| `--validation` | validation-contract |
| `--guard` | guard-changes, guard-brand-protection, guard-ui |
| `--reports` | reports-media |

The main fixture tenant is subscribed to the **Enterprise** plan so every
plan-gated surface (Guard, Brand Protection, Review requests, Leads, Voice,
Social inbox) is enabled for the checks. `new_user` and the signup flow stay on
`free-trial` on purpose.


## Package layout

```
e2e/
  __main__.py   # python e2e / python -m e2e
  cli.py        # flags, suite selection, orchestration
  core.py       # logging, artifacts, browser contexts, HTTP/MCP clients, fixtures
  e2e_<area>.py # feature checks (mcp, account, inbox, reviews, ...)
  local_e2e.py  # backwards-compatible shim
  artifacts/    # run logs, results JSON, traces, videos, screenshots (gitignored)
```

## Logs and artifacts

- Every run writes a timestamped step log to
  `e2e/artifacts/local-e2e-<UTC>.log` (fixture ids, each check start/end, each
  API/route step, cleanup status, and full tracebacks on failure).
- A machine-readable summary is written next to it:
  `e2e/artifacts/local-e2e-<UTC>.results.json`.
- `--trace` / `--video` add per-context artifacts under `e2e/artifacts/traces/`
  and `e2e/artifacts/videos/`.
- Failure screenshots are written to `e2e/artifacts/` (gitignored).
- The runner only controls the temporary admin dev server log
  (`e2e/artifacts/admin-dev.log`). Local API and web server logs stay in the
  terminals that started them.

## Safety

- Refuses to run unless `ENVIRONMENT` is `development`/`test` and the
  `DATABASE_URL` host is localhost/127.0.0.1.
- Creates temporary tenants, channels, reviews, posts, databanks and tokens in
  the local DB and deletes them in a `finally` block.

## Coverage highlights

- **API**: `/readyz` + dependencies, public MCP/OAuth discovery and docs.
- **Auth**: login/logout/reload, signup → OTP → onboarding, forgot/reset
  password, provider callback safety redirects.
- **MCP**: full OAuth 2.1 consent UI → PKCE → real tool calls → refresh/revoke;
  PAT lifecycle; every advertised read tool, resource and prompt answered over
  a token.
- **Product surfaces**: tenant route smoke, onboarding/intake/billing/MCP
  approvals/team invite/inbox mutations, review management + requests, account
  export/settings/deletion, posts drafts, databank upload/search, Guard changes
  and restore requests, Guard Brand Protection overview/keywords/alerts/report
  guide, AI Visibility prompt CRUD/archive/redirect, reports + media
  processing, team role CRUD, settings form persistence.
- **Security invariants**: cross-tenant isolation, invalid payloads rejected
  with 422, owner-only endpoints refused to members, no fabricated
  approval/publish states, one-time WebSocket tickets.

## Not covered yet

- Real provider OAuth consent/token exchange and live sends (need provider
  accounts/credentials; callbacks and refusal paths are tested instead).
- Real Resend email delivery (the runner suppresses OTP email and installs a
  known code in local Redis).
- Actual worker execution of MCP-approved jobs (queueing is verified; handlers
  are covered by backend tests).
- CI wiring (intentionally deferred).
