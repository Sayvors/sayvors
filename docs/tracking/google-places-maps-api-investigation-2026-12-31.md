# Google Places / Maps API — full audit, cost & decision matrix

**Date:** 2026-12-31  (price can change - please check official pricing and docs before deciding)
**Scope:** Every current backend and frontend Google Places / Maps call site in Sayvors, exact field masks and SKUs, what the two newly created keys unlock, every high-value capability we are **not** using yet (including Google's official Maps MCP agent tools), cost per 1,000 calls, speed/latency, feature benefit, and a **Yes / No** decision column for team investigation.

> **Pricing basis:** Google Maps Platform global list prices, read Dec 2026. Free caps are **per SKU, per month, per billing project** and reset on the 1st (Pacific). Since March 2025 there is **no shared $200 credit**. A request is billed at the **highest SKU of any field in its `X-Goog-FieldMask`** — one Enterprise field turns a whole Pro call into Enterprise. Latency figures are typical observed ranges, not Google SLAs.

---

## 0. Key setup (already created in Google Cloud)

| Key name | Env var | Enabled APIs | Application restriction | Status |
|---|---|---|---|---|
| `Sayvors-GOOGLE-PLACE-API-Backend` | `GOOGLE_PLACES_API_KEY` (API + workers only, **never** `NEXT_PUBLIC_*`) | `Places API (New)` only | IP addresses: `176.225.17.100/32` (dev machine), `13.53.107.118/32` (staging `api.staging.sayvors.com`), add prod IP later | ✅ created; activate on staging/local env |
| `Sayvors-GOOGLE-PLACE-API-Frontend` | `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` (web) | `Maps JavaScript API`, `Geocoding API` | Websites (HTTP referrers): `https://dev-web.sayvors.com/*`, `https://sayvors.com/*`, `https://*.sayvors.com/*`, `http://localhost:3000/*` | ✅ created; activate on web env |

**Do not put `Places API (New)` on the frontend key. Do not put `Maps JavaScript API` on the backend key.**

---

## 1. SKU price & speed reference (global list, Dec 2026)

| API / SKU | Free calls / month | Price / 1,000 after free | Typical speed | What triggers it |
|---|---:|---:|---|---|
| Places: Text Search Essentials (IDs Only) | Unlimited | **$0.00** | 150–350 ms | `places.id` only |
| Places: Place Details Essentials (IDs Only) | Unlimited | **$0.00** | 120–300 ms | `id, name, photos, consumerAlert, movedPlace, movedPlaceId, attributions` |
| Places: Place Details Essentials | 10,000 | **$5.00** | 120–300 ms | `formattedAddress, location, types, addressComponents, addressDescriptor, plusCode, viewport` |
| Places: Place Details Pro | 5,000 | **$17.00** | 150–350 ms | `displayName, businessStatus, pureServiceAreaBusiness, timeZone, utcOffsetMinutes, openingDate, containingPlaces` |
| Places: Text Search Pro | 5,000 | **$32.00** | 200–500 ms | `places.displayName`, `places.formattedAddress`, `places.rating`, `places.types`, `places.location` in search |
| Places: Nearby Search Pro | 5,000 | **$32.00** | 200–500 ms | Nearby Search + any Pro field |
| Places: Place Details Enterprise | 1,000 | **$20.00** | 150–350 ms | `rating`, `userRatingCount`, `regularOpeningHours`, `nationalPhoneNumber`, `websiteUri`, `googleMapsUri`, `priceLevel` |
| Places: Text Search Enterprise | 1,000 | **$35.00** | 200–500 ms | Search + `places.rating`, `places.regularOpeningHours`, `places.websiteUri`, etc. |
| Places: Nearby Search Enterprise | 1,000 | **$35.00** | 200–500 ms | Nearby + Enterprise field |
| Places: Place Details Enterprise + Atmosphere | 1,000 | **$25.00** | 250–600 ms | `reviews` (max 5), `editorialSummary`, `reviewSummary`, `takeout`, `delivery`, atmosphere attributes |
| Places: Text/Nearby Search Enterprise + Atmosphere | 1,000 | **$40.00** | 300–700 ms | Search + `reviews` / atmosphere |
| Places: Autocomplete Requests | 10,000 | **$2.83** | 80–200 ms | Per keystroke request **without** a session token |
| Places: Place Autocomplete (session, ≤12 requests + Essentials Place Details) | 10,000 Essentials | **$2.83**/req + **$5.00**/details | 80–200 ms + 120 ms | Correct session-token flow for address forms |
| Places: Place Photos (New) | 1,000 | **$7.00** | 150–400 ms | Fetch photo by `photos.name` resource |
| Geocoding API (forward/reverse, v4) | 10,000 | **$5.00** | 100–250 ms | Address ↔ lat/lng + place ID |
| Address Validation API (Pro standalone) | 5,000 | **$17.00** | 200–500 ms | `validateAddress` (verdict, standardized postal address) |
| Address Validation Enterprise (session-terminating) | 1,000 | **$25.00** | 200–500 ms | Autocomplete session ends in `validateAddress` |
| Maps JavaScript API — Dynamic Maps | 10,000 loads | **$7.00** | 100–300 ms map tiles | Browser map load |
| Places Library, Maps JS (New) — Autocomplete Session Usage | 10,000 | **$0.00** within session | 80–200 ms | Browser autocomplete widget with session token |
| Routes API — Compute Routes Essentials | 10,000 | **$5.00** | 150–400 ms | Point-to-point distance, duration, ETA (basic) |
| Routes API — Compute Route Matrix Essentials | 10,000 elements | **$5.00** / element | 200–600 ms | N × M distance/duration matrix |
| Routes API — Compute Routes Pro / Matrix Pro | 5,000 | **$10.00** | 200–600 ms | Traffic-aware ETA, intermediate waypoints, route modifiers |
| **Maps Experience agent tools (MCP) — Essentials** *(Maps Grounding Essentials)* | 10,000 | **$7.00** | 0.8–3 s (includes LLM) | `search_places` ≤5 results, `compute_routes`, `lookup_weather`, `search_along_route` |
| **Maps Experience agent tools (MCP) — Pro** *(Maps Grounding Pro)* | 5,000 | **$14.00** | 1–4 s (includes LLM) | 6–10 results, extended review-derived details/insights in summaries |
| **Maps Experience agent tools — Resolution API** (`resolve_names`, `resolve_maps_urls`) | **Unlimited / free** | **$0.00** (IDs Only SKU) | 150–400 ms | Batch up to 20 names or Maps URLs → place IDs |

Volume discounts apply above 100k / 500k / 1M / 5M monthly events per SKU. Fixed subscriptions also exist (Starter $100/50k, Essentials $275/100k, Pro $1,200/250k combined calls; **Enterprise SKUs excluded**).

---

## 2. What Sayvors uses TODAY (complete backend + frontend inventory)

All 7 backend call sites go to `https://places.googleapis.com/v1/...` with `X-Goog-Api-Key`. **Today they are dormant whenever `GOOGLE_PLACES_API_KEY` is empty** — your backend key activates all of them on deploy.

| ID | Call site | Method & endpoint | Field mask / request | SKU (highest) | Free / month | $/1k | Typical speed | Benefit | Active now? | Keep / Investigate? |
|---|---|---|---|---|---:|---:|---|---|---|---|
| **B1** | `services/api/app/modules/locations/places.py:23,97` (`resolve_service_area`, `resolve_location_coordinates`) | `POST /v1/places:searchText`, `GET /v1/places/{id}` | `places.id,places.displayName,places.formattedAddress,places.types` | Text Search **Pro** | 5,000 | $32 | 200–500 ms | Resolves free-text service areas ("Al Malqa, Riyadh") to GBP `serviceArea.places.placeInfos` IDs; backfills missing branch lat/lng for maps (`locations/service.py:228`). Without key: save stays local, section skipped. | ❌ dormant until key set | **Yes** — core GBP write path |
| **B2** | `services/api/app/modules/benchmark/places.py:52-59` (`benchmark/provider.py` prefers Places over BOQ) | `searchText` + `places/{id}` | Search: `id,displayName,formattedAddress,rating,userRatingCount,types,location`. Details: `…,reviews,photos,types,location` | Search **Enterprise** ($35); Details **Enterprise + Atmosphere** ($25) | 1,000 each | $35 / $25 | 250–600 ms | Authoritative competitor facts + ≤10 reviews + ≤30 photos; Redis cache 10 min search / 30 min details. Replaces fragile BOQ scraping when key present. | ❌ dormant | **Yes — but split `reviews` out** of routine detail refresh (5× cost reduction, §D2) |
| **B3** | `services/api/app/modules/analytics/competitors.py:34-38` | `POST /v1/places:searchText` | `id,displayName,formattedAddress,rating,userRatingCount,primaryTypeDisplayName,regularOpeningHours,photos` | Text Search **Enterprise** | 1,000 | $35 | 200–500 ms | Pro external peer set; monthly `competitor_snapshots`, `competitor_changes` diffing (name, category, address, rating, review count, hours, photo count) + ≤20 notifications per refresh; MCP `sayvors_competitor_report`. | ❌ dormant | **Yes** — add `businessStatus,movedPlaceId` (IDs-Only = **free**) for competitor-closed alerts |
| **B4** | `services/api/app/modules/guard/brand_protection.py:62-76` | `searchText` + `places/{id}` | `businessStatus,consumerAlert,movedPlaceId,pureServiceAreaBusiness`, phone, website, rating, location | Text Search **Enterprise** | 1,000 | $35 | 200–500 ms | Fake / tampered / duplicate listing detection; `consumerAlert` (Google's suspicious-review/policy alert) raises severity to high (`docs/security/guard.md:223`); whitelist validation uses cheap `id,displayName,formattedAddress,location,movedPlaceId`. | ❌ dormant (free Maps fallback) | **Yes — but 2-stage scan** (§D13) |
| **B5** | `services/api/app/modules/local_rank/providers.py:18-20` | `POST /v1/places:searchText` with `locationBias.circle` | `places.id,places.displayName,places.location`, `maxResultCount=20` | Text Search **Pro** | 5,000 | $32 | 200–500 ms | One call per geo-grid point; rank = index of own `place_id`. Capped at `LOCAL_RANK_MONTHLY_REQUESTS=500` ≈ **$16/mo** after free cap. | ❌ dormant (free `mapsearch` fallback) | **Yes** — official stable path |
| **B6** | `services/api/app/modules/audit/collect.py:81-91` | `GET /v1/places/{id}` | 17 fields incl. `editorialSummary,regularOpeningHours,photos` + `reviews` | Place Details **Enterprise + Atmosphere** | 1,000 | $25 | 250–600 ms | Primary source for the free audit PDF (name, category, address, phone, website, rating, hours, summary, sample reviews); falls back to free Maps when key absent. | ❌ dormant | **Yes** — low volume (per lead) |
| **B7** | `services/api/app/modules/mcp_server/tools/competitors.py`, `executor.py:1974` | Same as B3 | Same as B3 | Text Search **Enterprise** | 1,000 | $35 | 200–500 ms | Approval-gated `sayvors_request_competitor_refresh`; hangs off `benchmark_external` entitlement + `GOOGLE_PLACES_API_KEY`. | ❌ dormant | **Yes** — keep human approval |
| **F1** | `apps/web/lib/google-maps.ts:37` + `components/locations/LocationPinMap.tsx:90,122` | Maps JS API (`libraries=marker,geometry,visualization`) + `new google.maps.Geocoder()` | Browser key `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` | Dynamic Maps **$7/1k** + Geocoding **$5/1k** | 10,000 each | $7 / $5 | 100–300 ms | Draggable map pin + address→coordinates during location creation; removes "Map not connected" fallback. | ❌ dormant until web key set | **Yes** — trim unused `visualization` library (§F1 note) |

> **Note on frontend maps:** `components/benchmark/BenchmarkMap.tsx`, `components/locations/HQNetworkMap.tsx` and the `leaflet.heat` density heatmap are **Leaflet / OSM**, not Google Maps. So `visualization` (HeatmapLayer) in `google-maps.ts` is currently unused; only `marker` + `geometry` / `Geocoder` are needed today. CSP already allows `maps.googleapis.com` and `maps.gstatic.com` (`apps/web/middleware.ts:117`).

**What setting the two keys activates immediately (zero new code):**
- Service-area Place ID push + coordinate backfill (B1)
- Authoritative benchmark place facts + bounded reviews (B2)
- Pro external competitor peer set + change notifications (B3)
- Guard official listing scans instead of free Maps estimate (B4)
- Official local rank grid (B5)
- Official audit PDF data (B6)
- Approval-gated MCP competitor refresh (B7)
- Draggable location pin + browser geocoding (F1)

---

## 3. Direct answers to the team's "why" questions

### Q1 — Why do we need location pinning for location creation? (Maps JS + Geocoding)

| | Detail |
|---|---|
| **What we do today** | `docs/security/google-location-creation.md:97-120`: when the Maps key is absent, the address step offers pasting a Google Maps link (`POST /api/v1/locations/map-pin` resolves short links with SSRF guard) or typing `lat,lng`. Google geocodes the structured address server-side when no `latlng` is sent. |
| **What if we ask Google** | `LocationPinMap` loads Maps JS (`marker,geometry`) and uses `google.maps.Geocoder` to turn the typed address into exact `lat/lng`, displayed as a draggable pin; the user verifies the exact entrance before `accounts.locations.create(validateOnly=true)`. |
| **Why it matters** | 1) Wrong coordinates on a GBP create cause verification failure or a listing at the wrong pin. 2) Multi-branch HQ network map, service-area radius and review-request "nearest branch" all depend on exact coordinates. 3) Visual confirmation catches ambiguous addresses (towers, malls, Arabic transliteration) before spending a GBP create (rate-limited to 5/tenant/hour). 4) `coordinates_checked` backfill via Places (B1) handles already-connected branches. |
| **Cost** | Dynamic Maps **$7/1k loads**, Geocoding **$5/1k** — **first 10,000 free each**. At 100 new branches/month → **$0/mo**. |
| **Speed** | 100–300 ms map load + 100–250 ms geocode. |
| **Approve? (Yes/No)** | **Yes** — key already created; strictly additive, existing fallbacks stay. |

### Q2 — Why do we need benchmarking summaries / reviews? (Place Details `reviews`, `editorialSummary`, `reviewSummary`, Maps MCP `search_places`)

| | Detail |
|---|---|
| **What we do today** | `benchmark/provider.py` + `benchmark/scraper.py`: Places (New) authoritative when key set, else **BOQ** (undocumented public Maps RPCs, proxy pool optional) for deep recent reviews; `benchmark_places` stores names/addresses/ratings/review counts; `benchmark/compare.py` + LLM summarize. `docs/security/benchmark-provider-strategy.md` notes BOQ carries ToS and reliability risk. |
| **What if we ask Google** | Option A — **Place Details (New)** with `reviews` (max 5, relevance-sorted) + `editorialSummary` + `reviewSummary` (AI-generated by Google from millions of reviews): Enterprise + Atmosphere **$25/1k**, 1,000 free/mo. Option B — **Maps Experience agent tools MCP `search_places`** (Pro): returns an AI-generated place summary **with** place IDs, lat/lng, Google Maps links and `googleMapsLinks` sources: **$14/1k**, 5,000 free/mo (Essentials **$7/1k**, 10,000 free/mo, ≤5 places, no extended insights). |
| **Why it matters** | Grounded "what customers say about this competitor" instead of LLM-invented prose; one verifiable source link; no undocumented scraping for the summary; `research-muse-gaps-sayvors-2026-12-17.md` flags AI Answer Accuracy as a top gap. |
| **Cost at 5 compared peers × 5 branches × 4 refreshes/mo = 100 calls/mo** | Place Details E+A: **$0** (within 1,000 free). MCP Pro: **$0** (within 5,000 free). At 10,000 calls/mo: Place Details E+A **$225/mo**, MCP Pro **$70/mo**. |
| **Speed** | Place Details 250–600 ms; MCP 1–4 s (includes LLM). Use MCP for agent/assistant answers, Place Details for deterministic dashboard cards. |
| **Compliance** | Google ToS forbids storing review text or summaries long-term — display transiently with attribution; model must not cache/train on Maps content (`Maps Experience agent tools` policy). |
| **Approve? (Yes/No)** | **Yes** for Place Details on-demand summary; **Yes (internal backend only)** for MCP `search_places`; **No** to storing Google review text in `benchmark_places`. |

### Q3 — Why ask Place API for direct ratings & review counts? (current vs what-if)

| | Detail |
|---|---|
| **What we do today** | `benchmark_places.rating`, `review_count` and `competitor_snapshots.rating`, `review_count` are persisted and updated by the 5-minute `benchmark-scraper` worker from **BOQ** (or Places when key is set). Ratings are also available via owned GBP Performance API for our own locations (`location_daily_metrics`). |
| **What if we ask Google directly** | Request `rating` + `userRatingCount` in Place Details (Enterprise **$20/1k**, 1,000 free/mo) on a bounded monthly cadence (e.g. daily/weekly per saved peer + own branches), and store **monthly snapshot deltas** (rating velocity, review-count velocity). Or include them in Text Search Enterprise (**$35/1k**) when refreshing the peer set. |
| **Why it matters** | 1) Authoritative, defensible number with a Maps source link — not a scraped estimate. 2) Review-count delta is the cleanest proxy for competitor review velocity **without storing any review text** (ToS-safe). 3) Catches rating drops / sudden review floods early. 4) Removes dependence on BOQ for core benchmark numbers. |
| **Cost** | 50 saved peers × 30 daily refreshes = 1,500 Place Details Enterprise calls/mo → **$10/mo** (1,000 free + 500 × $0.020). Weekly cadence = ~215 calls/mo → **$0**. |
| **Speed** | 150–350 ms per call; batch with bounded concurrency (existing scraper does ≤10 due places / 5-min tick). |
| **Approve? (Yes/No)** | **Yes** — weekly/monthly Place Details Enterprise snapshots; **No** to per-minute polling of every peer. |

### Q4 — Why place autocomplete + address validation for creation?

| | Detail |
|---|---|
| **What we do today** | Free-text address + Maps JS `Geocoder` pin; server-side GBP `validateOnly=true` catches some errors; no postal-level validation; `POST /api/v1/locations/map-pin` fallback. |
| **What if we ask Google** | Backend proxy `/api/v1/locations/place-autocomplete` → `POST /v1/places:autocomplete` with a fresh UUID `sessionToken`, terminate with `GET /v1/places/{id}?sessionToken=…` requesting `formattedAddress,addressComponents,location,plusCode` (Essentials). Optionally `Address Validation API` for `verdict.inputGranularity=PREMISE` + standardized `postalAddress`. |
| **Why it matters** | Eliminates typos/ambiguous addresses before a GBP create; fills structured address + exact pin automatically; reduces verification failures and duplicate listings. Session pricing means ≤12 keystrokes + Essentials details is cheap. |
| **Cost** | Autocomplete Requests **$2.83/1k** (10k free) + Place Details Essentials **$5/1k** (10k free). At 100 creates/mo × 8 keystrokes → **$0/mo**. Optional Address Validation Pro **$17/1k** (5k free) → also **$0/mo** at that volume. |
| **Speed** | 80–200 ms autocomplete + 120 ms details; 200–500 ms validation. |
| **Approve? (Yes/No)** | **Yes** to Autocomplete (New) + session details. **Investigate / Conditional** on Address Validation API (requires enabling a 3rd API on backend key; strongest for US/40 countries, weaker Arabic address coverage — verify against Saudi addresses first). |

### Q5 — Distances / travel times between locations (Google MCP `compute_routes`, Routes API)

| | Detail |
|---|---|
| **What we do today** | No distance/duration feature. `HQNetworkMap` is a Leaflet polyline between HQ and branches, straight-line only; no ETA or drive distance. |
| **What if we ask Google** | **Routes API** `computeRoutes` (point-to-point ETA/distance, traffic-aware Pro) or `computeRouteMatrix` (N×M branch↔branch / branch↔competitor distances). Google's **Maps Experience agent tools MCP `compute_routes`** gives the same to an LLM with Google Maps links and sources. |
| **Why it matters** | Multi-location operators: "which branch is nearest to this customer?", field-visit / verification routing, service-area overlap vs competitors, delivery/rider ETA, "drive time to your nearest competitor" in Benchmark Compare. |
| **Cost** | Routes Essentials **$5/1k** (10k free); Pro (traffic) **$10/1k** (5k free); Matrix billed **per element** (origin × destination), so cap N×M (e.g. 5×5 = 25 elements). MCP `compute_routes` shares the same Routes/Maps Grounding billing ($7/1k Essentials, $14/1k Pro). |
| **Speed** | Routes API 150–600 ms; MCP 1–4 s with LLM. |
| **Approve? (Yes/No)** | **Yes (P2)** — high perceived value for multi-branch, low cost inside free caps. Requires enabling `Routes API` on the backend key (and `Maps Experience agent tools` only if using MCP). |

---

## 4. Google Maps Experience agent tools (official MCP) — deep dive

Google's official hosted MCP server is **`https://mapstools.googleapis.com/mcp`** (formerly *Maps Grounding Lite*, GA Dec 2026), authenticated with `X-Goog-Api-Key` or OAuth, REST equivalent also available. It is already listed in your Cloud Console as **"Maps Experience agent tools"**. Sayvors' own research doc `research-brand-protection-competitive-ecosystem-2026-12-24.md:255,266` recommends **internal backend/ops use only** — never give tenants or customer-facing agents direct access to third-party MCP with tenant data; keep Sayvors' own approval-gated MCP in front.

| MCP tool | What it returns | SKU | Free / mo | $/1k | Speed | Sayvors use case | Approve? (Yes/No) |
|---|---|---|---:|---:|---|---|---|
| `search_places` | AI-generated place **summary** + place IDs, lat/lng, Google Maps links, `contentToken`; Essentials ≤5 places, Pro 6–10 with extended review-derived details | Maps Grounding Essentials / Pro | 10,000 / 5,000 | $7 / $14 | 0.8–3 s | Benchmark summary, competitor discovery, "what customers say", AI-visibility answers | **Yes — internal backend only** |
| `search_along_route` | Places along a route + summaries | Pro only | 5,000 | $14 | 1–4 s | "Coffee shops between my branches" — low priority for SMB | **No (later)** |
| `compute_routes` | Routes, ETAs, distances with traffic & Google Maps links | Essentials / Pro | 10,000 / 5,000 | $7 / $14 | 1–4 s | Multi-branch distance/ETA answers for Muse/assistant (see Q5) | **Yes (P2)** |
| `lookup_weather` | Weather, air quality, pollen for a location | Essentials | 10,000 | $7 | 0.5–2 s | Demand/footfall context for posts & review timing (e.g. rain → dine-in) | **Investigate (P3)** |
| `resolve_names` | Batch (≤20) free-form names/addresses → canonical place IDs + `saveToMapsUrl` | **Free** (Places Text Search Essentials IDs Only) | Unlimited | **$0** | 150–400 ms | **Paste-a-Maps-link / brand-name → place ID** for whitelist & location creation (`research-brand-protection...:679`) | **Yes — free** |
| `resolve_maps_urls` | Batch (≤20) Google Maps URLs (`maps.app.goo.gl`, `/maps/place/...`) → canonical place IDs | **Free** (IDs Only) | Unlimited | **$0** | 150–400 ms | Replaces custom short-link SSRF resolver in `map-pin`; whitelist import from a Maps link | **Yes — free** |

**MCP compliance rules (must enforce):**
- Only use with an LLM compliant with Google Maps Platform ToS — **no caching, storing, or training on Maps content**.
- Every tool response includes `googleMapsLinks` sources; they must be rendered immediately after the grounded answer.
- `contentToken` from `search_places` / `search_along_route` waives **Places UI Kit** charges for 10 minutes when passed to the UI component under the same Cloud project.
- Quotas: 300 QPM for search/weather/routes, 600 QPM for resolution.
- To adopt: enable **"Maps Experience agent tools"** on the Cloud project **and on the backend key** (or a dedicated 3rd internal key), then call `https://mapstools.googleapis.com/mcp` from Sayvors' backend.

---

## 5. Opportunity matrix — Yes / No for team investigation

`Already?` = wired in code today (still needs key/env). `Approve?` = team decision column.

| # | Area | Capability | API / SKU | Free/mo | $/1k | Speed | Feature benefit | Already? | Approve? | Investigation question / why |
|---|---|---|---|---:|---:|---|---|---|---|---|
| D1 | Location creation | Maps JS draggable pin + Geocoder | Dynamic Maps + Geocoding | 10k + 10k | $7 + $5 | 100–300 ms | Exact coordinates before GBP create; fixes ambiguous Arabic addresses | ✅ F1 | **Yes** | Already built; just set web key |
| D2 | Benchmarking | Split `reviews` out of routine `benchmark/places.py` details mask | Place Details Enterprise + Atmosphere → Enterprise | 1k + 1k | $25 → $20 | 250 ms | 5× cheaper detail refreshes; fetch reviews only when compare view opens | ✅ B2 (unsplit) | **Yes** | Engineering: split facts call vs on-demand reviews call |
| D3 | Benchmarking | Add `businessStatus,movedPlaceId` to `competitors.py` | Place Details/Text Search IDs Only | Unlimited | **$0** | 0 ms extra | "Competitor closed / relocated" alert; free fields | ❌ | **Yes** | Zero-cost, high-signal |
| D4 | Benchmarking | Monthly `rating` + `userRatingCount` snapshots (velocity) | Place Details Enterprise | 1,000 | $20 | 150–350 ms | Authoritative rating/review-count velocity without storing review text (ToS-safe) | ⚠️ partial | **Yes** | Weekly/daily bounded cadence? |
| D5 | Benchmarking | Nearby Search (New) for radius-based peer set | Nearby Search Enterprise | 1,000 | $35 | 200–500 ms | Clean reproducible local competitors, no invented text query | ❌ (uses searchText) | **Yes** | Compare recall vs current `competitors.py` query |
| D6 | Benchmarking | `editorialSummary` / `reviewSummary` grounded competitor one-liner | Place Details E+A or MCP Pro | 1k / 5k | $25 / $14 | 250 ms / 1–4 s | Real Google-grounded summary + source link instead of invented prose | ⚠️ audit only | **Yes** | Display transiently with attribution |
| D7 | Benchmarking | Place Photos (New) for competitor/branch covers | Place Photos | 1,000 | $7 | 150–400 ms | Real cover photos instead of initials; attribution required | ⚠️ count only | **Investigate** | ToS review before rendering on Leaflet map |
| D8 | Benchmarking | `addressDescriptor`, `containingPlaces`, `plusCode`, `timeZone` | Place Details Essentials / Pro | 10k / 5k | $5 / $17 | 150–350 ms | Trade-area context ("inside Al Malqa Mall") + authoritative timezone | ❌ | **Yes** | `addressDescriptor` is cheap Essentials |
| D9 | Location creation | Place Autocomplete (New) + session-token Place Details | Autocomplete $2.83 + Details Essentials $5 | 10k + 10k | $2.83 + $5 | 80–200 ms | Structured address + exact pin; fewer failed GBP creates | ❌ | **Yes** | Backend proxy endpoint, no browser key exposure |
| D10 | Location creation | Address Validation API (`validateAddress`, `inputGranularity=PREMISE`) | Address Validation Pro | 5,000 | $17 | 200–500 ms | Strongest invalid-address guard before GBP create | ❌ | **Investigate** | Needs 3rd API enabled; test Saudi/Arabic coverage |
| D11 | Location creation / Guard | `resolve_names` / `resolve_maps_urls` (MCP Resolution API) | IDs Only — **free** | Unlimited | **$0** | 150–400 ms | Paste Maps link → canonical place ID for whitelist & creation | ❌ (custom resolver) | **Yes** | Free; can simplify `map-pin` |
| D12 | Verification | `businessStatus`, `openingDate` (FUTURE_OPENING), `consumerAlert`, `pureServiceAreaBusiness` on Verification page | Place Details Pro / IDs Only | 5k / Unlimited | $17 / $0 | 150–350 ms | "Claim existing listing, don't create duplicate"; "opens on date → postpone verification" | ❌ | **Yes** | Places informs, cannot start GBP verification (OAuth only) |
| D13 | Guard / Brand | Two-stage scan (IDs-Only/Pro first, Enterprise only for shortlist) | Text Search Pro + Details Enterprise | 5k + 1k | $32 + $20 | 200–500 ms | Cuts Enterprise spend on every candidate while keeping `consumerAlert` | ❌ (one Enterprise mask) | **Yes** | Engineering + tests |
| D14 | Guard / Brand | Nightly whitelist drift sweep (`businessStatus,movedPlaceId,consumerAlert`) | Place Details Pro / IDs Only | 5k / Unlimited | $17 / $0 | 150–350 ms | Alert when **our own** official listing moves/closes/gets flagged | ❌ (on-demand only) | **Yes** | Bounded by whitelist size |
| D15 | Audit | Add `googleMapsUri`, `businessStatus`, `consumerAlert` to audit verdict | Already in B6 mask (add 1 field) | 1k | $25 | 0 ms extra | Flag closed/flagged businesses before onboarding | ⚠️ partial | **Yes** | Cheap |
| D16 | Multi-branch | Routes API `computeRoutes` / `computeRouteMatrix` (distances & ETAs) | Routes Essentials / Pro | 10k / 5k | $5 / $10 | 150–600 ms | Nearest branch, field-visit routing, service-area overlap, competitor drive time | ❌ | **Yes (P2)** | Needs `Routes API` enabled on backend key |
| D17 | AI / MCP | Maps Experience MCP `search_places` (Essentials/Pro summaries) | Maps Grounding Essentials / Pro | 10k / 5k | $7 / $14 | 1–4 s | Grounded AI answers with place IDs + Maps source links for Sayvors assistant/MCP | ❌ | **Yes — internal only** | Requires ToS-compliant LLM, attribution, no caching/training |
| D18 | AI / MCP | Maps Experience MCP `compute_routes` | Maps Grounding Essentials / Pro | 10k / 5k | $7 / $14 | 1–4 s | Agent can answer "how far is branch X from competitor Y?" | ❌ | **Yes (P2)** | Depends on D16 decision |
| D19 | AI / MCP | Maps Experience MCP `lookup_weather` | Maps Grounding Essentials | 10,000 | $7 | 0.5–2 s | Weather-aware post timing / demand context | ❌ | **No (P3)** | Nice-to-have, not core |
| D20 | Frontend | Trim unused `visualization` library from `google-maps.ts` | — | — | — | — | Smaller Maps JS bundle; `visualization` unused since maps moved to Leaflet | ❌ | **Yes** | 1-line cleanup |
| D21 | Frontend | Advanced Markers (`marker` library already loaded) + Geometry circle | Maps JS (included in Dynamic Maps) | 10k loads | $7 | 100–300 ms | Service-area circle preview during location creation; custom branch health pins | ❌ | **Investigate** | Only if we add Google Maps to more screens |
| D22 | Compliance | Audit long-term storage of Places `name/address/rating/review_count` | — | — | — | — | Maps ToS: place ID forever, lat/lng 30 days, no other long-term caching | ⚠️ persists | **Yes — P0 legal** | See §6; must resolve before scaling |

---

## 6. Cost scenarios (illustrative monthly, after free caps)

Assumptions: 1 Place Details Enterprise call per saved peer per week (4.3/mo), 1 Text Search Enterprise peer-set refresh per month, 100 new-branch address autocompletes, 100 map loads/geocodes, 500 local-rank grid points, 100 benchmark detail refreshes (facts only after D2 split).

| Profile | Calls / month | Places spend | Maps JS + Geocoding | Routes (if D16) | MCP (if D17, internal) | Est. total / month |
|---|---:|---:|---:|---:|---:|---:|
| **1 branch, 5 peers** | ~25 Places + 10 Maps | **$0** | **$0** | **$0** | **$0** | **$0** |
| **5 branches, 10 peers** | ~70 Places + 50 Maps + 100 grid | **$0** (grid 100 × $0.032 = $3.20 after 5k Pro cap? 100 < 5,000 → **$0**) | **$0** | **$0** | **$0** | **$0** |
| **50 branches, 50 peers** | ~300 Places Enterprise + 500 grid + 200 Details E+A | Enterprise 300 − 1,000 free = **$0**; grid 500 − 5,000 free = **$0**; E+A **$0** | **$0** (200 < 10k) | **$0** | **$0** | **$0** |
| **500 branches, 200 peers** | ~1,200 Places Enterprise + 2,000 grid + 1,200 E+A + 2,000 Maps | Enterprise (1,200−1,000)×$0.035 ≈ **$7** + grid (2,000−5,000→$0) + E+A (1,200−1,000)×$0.025 = **$5** | (2,000−10,000→$0) | **$0** | **$0** | **~$12** |
| **Heavy: 5,000 grid pts + 10k Details Enterprise** | 5k grid + 10k Enterprise | grid (5,000−5,000→$0) + Enterprise (10,000−1,000)×$0.020 = **$180** | — | 10k × $0.005 = **$50** | 10k × $0.007 = **$70** | **~$300** |

**Key takeaway:** at Sayvors' SMB/multi-location scale, the free caps cover almost everything. The first real bills come from **Enterprise Text Search at scale** (`LOCAL_RANK_MONTHLY_REQUESTS=500` is already capped ≈ $16/mo) and **uncapped `reviews` field masks**. Set **daily quota caps + billing alerts** in Google Cloud before any autonomous agent/MCP usage.

---

## 7. Compliance & cost guardrails (non-negotiable)

1. **Field-mask billing:** never use `*` in production. Every request must use the narrowest mask; adding `rating`, `websiteUri`, `regularOpeningHours`, or `reviews` jumps SKU tiers and shrinks the free cap from 5,000/10,000 to **1,000/month**.
2. **Google Maps Platform ToS caching rule** (`research-brand-protection-competitive-ecosystem-2026-12-24.md:272`, S30/S31/S32):
   - `place_id`: **unlimited** storage.
   - `latitude/longitude`: **30 consecutive calendar days**.
   - All other Google Maps Content (name, address, phone, website, rating, reviews, summaries): **no long-term caching except as expressly permitted** — re-fetch at display time or purge at 30 days.
   - Today `benchmark_places` and `competitor_snapshots` persist names/addresses/ratings/review counts indefinitely → **P0 legal review** before scaling.
3. **Attribution required** on displayed Places/MCP data; show `googleMapsLinks` immediately after grounded MCP answers.
4. **MCP LLM policy:** only Maps-ToS-compliant models; no caching, storing or training on Maps content; restrict MCP tool list in the client; keep MCP calls behind Sayvors' backend (never expose Google's MCP key to tenants).
5. **Do not render Google Places content on a non-Google map** without legal review (current Leaflet benchmark map is a grey area).
6. **Quotas & budgets:** set per-API daily caps and Cloud Billing alerts; note billing data can lag 24–48 h, so daily quota is the hard stop.
7. **GBP OAuth is separate:** reviews, replies, verification, posts, media, location creation use `business.manage` OAuth (`docs/api/configuration.md:118`), not these keys. `My Business Q&A API` was retired 2025-11-03.

---

## 8. Sources

**Official Google docs**
- Places API (New) overview / Place Details / Text Search / Autocomplete / session pricing / data fields & SKUs: `developers.google.com/maps/documentation/places/web-service/...`
- Places SKU details & global price list: `developers.google.com/maps/billing-and-pricing/sku-details/places`, `.../pricing`
- Geocoding, Address Validation, Routes API usage & billing: `developers.google.com/maps/documentation/{geocoding,addressvalidation,routes}/...`
- Maps Experience agent tools (MCP) overview, quick reference, MCP reference, Resolution API: `developers.google.com/maps/ai/maps-experience-agent-tools/...`; endpoint `https://mapstools.googleapis.com/mcp`
- Maps JavaScript API usage & billing: `developers.google.com/maps/documentation/javascript/usage-and-billing`

**Sayvors repo**
- `docs/api/configuration.md`, `docs/security/benchmark-provider-strategy.md`, `docs/security/guard.md`, `docs/security/audit-webhook.md`, `docs/security/google-location-creation.md`, `docs/security/google-business-live.md`, `docs/integrations/mcp.md`
- `research-brand-protection-competitive-ecosystem-2026-12-24.md` (S27–S36, S49, S60, item 13)
- `research-muse-gaps-sayvors-2026-12-17.md` (AI Answer Accuracy / AEO)
- `readiness-report.html` (V-2 service-area push, V-3 locations map, benchmark provider strategy)
- Call sites listed in §2.
