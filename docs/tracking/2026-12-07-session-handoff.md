# Session handoff - 2026-12-07

Everything below is pushed to `origin/development` (head `6a3eacb8` at the
time of writing) unless said otherwise. Read this first, then pick an item
from "Open work".

## Where things stand

- Branch `development`, clean tree except `research-heatmap-react-leaflet-2026-12-03.md`
  (the user's untracked file - leave it alone).
- Local servers were stopped by the user; they run their own.
- Staging: `api.staging.sayvors.com`, host `13.53.107.118` (SSH key
  `~/Downloads/forsayvors.pem`, deploy via `docker compose -f docker-compose.prod.yml`).
- Admin console runs on `:3001` locally, web on `:3000`, API on `:8000`.

## Decisions made in this session

- Money has THREE different numbers, never merged: `payments_cents` (cash received,
  from purchased terms), `recognized_cents` (earned, term amount prorated by days),
  `collected_cents` (admin-confirmed after reconciliation).
- A received payment is only a SUGGESTION: the admin accepts it with one click
  ("Use received"); it never overwrites a manual reconciliation.
- AI-credit allowance is a hard monthly reset; leftover is archived, never carried.
  "Save allowance" can apply to the running month (wallet top-up + log row rewrite).
- One running term at a time: the admin payment form is locked while a term runs,
  with Cancel/Expire actions and an explicit "Extend it anyway" opt-out.
- Rates are per provider FAMILY (OpenRouter only in practice), shown in dollars;
  profit comes from `margin_bp`, not from inflating the "cost" rate.
  Per-model overrides are a possible phase 2 (`openrouter/<model>` keys).
- `GOOGLE_REVIEWS_MOCK` stays: production refuses to boot when it is true, and
  tests set it in `conftest.py`. The user agreed to leave it.
- Uploads no longer accept `.sql` (it was only ever parsed as text, never executed).
- No gradients, no glassmorphism anywhere (brand rules); mock data is replaced by
  real API data or an honest empty state, never invented rows.

## Completed and verified (all pushed)

- Review -> WhatsApp handoff: short public link `/r/<code>` (permanent
  `handoff_links` map, public resolver endpoint, Next route that only redirects to
  a validated wa.me URL), link isolated on its own line.
- Benchmark: adaptive topic-sentiment polling, per-place DB sessions, no-data
  sentinel, transaction released before slow work, ONNX inference off the loop;
  Arabic topic labels via cached LLM translation + hourly warmer.
- Admin Money consolidation: `Revenue` hub (Wallets / Monthly books / Requests /
  Alarms) and `Plans & pricing` hub (Catalog / Rates), old URLs still work.
- Financials: Received column, reconciliation badges, "Use received", Recognized
  revenue, per-tenant money drawer.
- Rates: dollars in the UI, audit entry on every change, official OpenRouter
  price panel (read-only), OpenRouter-only by default.
- Databank: ledger-style redesign, add-sources bar (files / website preview /
  pasted text) into the existing bank, "Add source" opens it, upload hardening
  (content sniffing, zip-bomb caps, 120s parse timeout, 422 not 500).
- Channel workspace: real inbox, real send, real mode toggle, real settings;
  mock chat removed. Logs/Profile/Ads/Calls tabs either real or honest empty.
- Spend-sync admin alert on the first failure of a streak.
- `docs/security/file-uploads-and-rag.md` (protections, gaps, plans),
  `docs/operations/subscriptions.md` (money model).

## Open work (in priority order)

1. **AI must see the hours the UI shows.** Location `hours` is `{}` for
   Al Malqa on staging while the Hours tab displays Google's cached live hours,
   so the assistant says "hours aren't set". Plan: in `facts_store`, when the
   saved profile hours are empty, read the `google_status` Redis snapshot
   (`snap["current"]`, key from `_cache_key(channel, listing_id)`); add a
   regression test (empty profile + cached Google hours -> facts contain them;
   no cache -> "hours not set" as today). Touches the reply path: test it.
2. **ONNX batching** for topic sentiment: 250 reviews x 10 topics = ~4.5 s per
   place. Batch inference, bounded concurrency, skip unchanged by hash.
3. **Media retention** (planned, not implemented): see
   `docs/security/file-uploads-and-rag.md`. Needs a window decision (90 days?)
   and confirmation that no legal-hold path is required.
4. **Meta E2E smoke**: no script yet and no `META_ACCESS_TOKEN` /
   test phone number in `services/api/.env` (the app id/secret/webhook token are
   set). Needs credentials, then `scripts/meta_smoke.py` + CI skip when absent.
5. **Per-model pricing / official as default** (phase C): cost from the official
   price, price = cost x margin; `openrouter/<model>` rate keys.
6. **Dependabot**: GitHub reports 14 vulnerabilities on the default branch
   (2 critical, 1 high) - needs a dependency pass.

## Verification commands

```powershell
# backend (scoped, as AGENTS.md requires)
cd services/api
python -m pytest tests/test_review_engine.py tests/test_credit_allowance.py -q
# full suite only for cross-cutting changes: python -m pytest -q  (last: 3435 passed, 5 skipped)

# admin / web
cd apps/admin  ; npx tsc --noEmit ; npx vitest run ; npm run build
cd apps/web    ; npx tsc --noEmit ; npx vitest run ; npm run build   # last: 89 files / 487 tests
```

## Local data notes

- Local Revenue bookkeeping was cleared at the user's request (terms,
  snapshots, finance rows, requests, wallets, `billing_events`). Backups:
  `C:\Users\it\AppData\Local\Temp\opencode\revenue_backup_*.json` and
  `wallet_backup_*.json`. Usage metering was kept.
- Local migrations are at head (`20261207160000`).
