# Dashboard IA — Phase 0 inventory & mapping

Date: 2026-12-29  
Status: Phase 0 draft for review — **no UI, route, API, permission, or data changes yet**  
Baseline commit for rollback: `f6a1544d` (local `development`; nothing pushed)  
Target spec: Final Information Architecture — six primary sections + Settings.

> Phase 0 is a documentation-only inventory. If we restore, delete this file (or reset to `f6a1544d`). No app behavior was changed.

## 1. Invariants

- **UI / IA relocation only.** Do not delete features, APIs, permissions, data, or change approval rules.
- Publishing, sending, profile restore, branch edits, and any approval-gated action keep the existing server-side permission and approval gates unchanged.
- Simplified navigation must never bypass any gate; hiding a nav item is presentation only, and the API remains the enforcement point.
- Old deep links keep working via redirects to the new section, tab, and filter (preserve query params where possible).
- One feature = one home page. Contextual links (e.g. from Today to a filtered Inbox or a branch profile) are allowed; duplicate primary destinations are not.
- Arabic RTL and English LTR parity is required for every new shell/tab/filter, including numbers, branch names, and mixed-direction text.

## 2. Target navigation (six sections + Settings)

| Section | Default route | Tabs (max 3 for primary sections) | Target role visibility |
|---|---|---|---|
| **1. Today** | `/dashboard` | `Needs decision` (default), `Branch pulse` | Staff, Manager, Owner/Admin |
| **2. Customers** | `/dashboard/customers` | `Inbox` (default), `Review requests`, `Customers & leads` | Staff, Manager, Owner/Admin |
| **3. Branches** | `/dashboard/branches` | `All branches` (default), `Needs attention`; branch **Profile** editor is a branch detail view, not a third top tab | Manager, Owner/Admin |
| **4. Protection** | `/dashboard/protection` | `Alerts & cases` (default), `Branch changes`, `Scanning & monitoring` | Manager, Owner/Admin |
| **5. Growth** | `/dashboard/growth` | `Performance` (default), `Visibility`, `Content` | Manager, Owner/Admin |
| **6. Reports** | `/dashboard/reports` | `Monthly report` (default), `Custom reports & export`, `History & scheduling` | **Open — see §8 (proposed Manager+)** |
| **Settings** | `/dashboard/settings` | `Account & team`, `Connections`, `AI & automations`, `Plan & billing` | Owner/Admin only (existing owner/admin checks kept) |

Primary navigation replaces the current 23 sidebar destinations. Channel sub-items (`Channels` + Inbox + WhatsApp/Instagram/Facebook/etc.) leave the sidebar; global search becomes the cross-section finder.

## 3. Current inventory summary

### 3.1 Sidebar destinations today (23 + Help/usage card)

- Top-level: Dashboard, Analytics, Benchmark, Locations, Reviews, Customer feedback
- Channels group: Channels overview/inbox + dynamic connected channel rows (WhatsApp, Instagram, Facebook, X, Foodics, Connect more)
- Monitoring: Guard, Local rank, Verification
- Content: Posts & media, Outbox
- Customer care: Customers, Tickets
- Insights: Reports, Databank, Memory
- Workspace: Approvals, Usage, Billing, Plans
- Bottom: Help & guides; Usage card → usage/billing; collapse control

### 3.2 Routes found in `apps/web/app/dashboard`

Pages: `dashboard`, `analytics` (+ `staff/[id]`), `approvals`, `automations` (redirect), `benchmark` (+ `[id]`, `compare`), `billing` (+ `credit`, `topup`), `business-intake`, `catalog` (redirect), `channels` (+ `[slug]`, `[slug]/settings`, `facebook{/connect}`, `foodics`, `inbox`, `instagram{/connect}`, `whatsapp{/connect,/templates,/catalog}`, `x{/connect}`, `publish` redirect), `customer-feedback`, `customers`, `databank` (+ `new`), `growth` (redirect), `guard` (+ `alerts/[alertId]/report-guide`, `locations/[locationId]`, `scans/[scanId]`), `help`, `inbox` (redirect), `issues` (legacy hidden), `leads`, `local-rank`, `locations` (+ `new`, `new/customize`), `media` (redirect), `memory`, `notifications`, `outbox`, `plans`, `posts` (redirect), `posts-media`, `profile`, `reports`, `reviews` (+ `issues`, `playground`), `services`, `settings`, `team`, `templates` (redirect), `tickets`, `usage`, `verification`, `ai-visibility` (redirect to `/dashboard`).

### 3.3 Existing tabs / subviews observed

| Surface | Current tabs / subviews |
|---|---|
| Locations (`/dashboard/locations`) | `details`, `categories`, `hours`, `special-hours`, `more-hours`, `service-area`, `attributes`, `description`, `services` (9 tabs) |
| Analytics (`/dashboard/analytics`) | `overview`, `insights`, `growth`, `staff`; detail `staff/[id]` |
| Guard (`/dashboard/guard`) | `monitoring`, `brand` (`?tab=brand`) + location detail + scan detail + report guide |
| Reviews (`/dashboard/reviews`) | filters: `need_approval`, `unanswered`, `positive`, `negative`, `flagged`, `edited`, `need_human`, `removed`, `abusive`, `replied`, `all` |
| Outbox (`/dashboard/outbox`) | `pending`, `posted`, `failed`, `flagged` |
| Settings (`/dashboard/settings`) | `account`, `google`, `social`, `leads`, `connections` |
| Posts & media (`/dashboard/posts-media`) | `posts`, `google`, `recommend` |
| Memory (`/dashboard/memory`) | status tabs (`all` + memory statuses) |
| Approvals (`/dashboard/approvals`) | `pending`, `approved`, `rejected`, `all` |
| Tickets (`/dashboard/tickets`) | statuses `open`, `all`, `resolved`, `dismissed`, `overdue`; severity/branch filters |
| Benchmark | own locations, saved businesses, compare, heatmap, focused keywords, themes |
| Reports | monthly generate/preview/download/delete/history; generate all locations; portfolio PDF |
| Channels hubs | WhatsApp: `profile`, `numbers`, `settings`, `catalog`, `templates`; Instagram: `profile`, `audience`, `leads`, `posts`, `comments`, `settings`; Facebook: `profile`, `messages`, `posts`, `comments`, `settings`; X: `Overview`, `Mentions`, `Settings`; Foodics: `overview`, `branches`, `products`, `menu`, `settings` |

## 4. Master route mapping table

Legend: **Role** = target UI visibility per spec (`S` Staff, `M` Manager, `O` Owner/Admin); existing server permissions still apply. **Package** = existing route-level gate from `lib/plan-gating.ts` (`—` = no route-level gate today; verify catalog/API gates before hiding). `↪` = redirect.

### 4.1 Today

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard` | Greeting, Brand Protection news banner, Needs attention (drafted replies, scheduled posts, rating dipped), Today at a glance, reviews chart + location share, Quick access, Latest reviews, Start-here onboarding | **Today → Needs decision** (default): unanswered reviews, replies awaiting approval, overdue tickets, Google profile changes, protection alerts. **Today → Branch pulse**: rating, new reviews, reply rate, branches needing attention. Charts/location share move to **Growth → Performance**; latest reviews link to Customers/Inbox; remove product announcements, duplicate Quick access, empty charts, onboarding after setup is complete. | S/M/O | — | Keep `/dashboard` as the Today home. Remove announcement/Quick access/empty chart blocks only when identical info exists in the new section. |
| `/dashboard/reviews` | Reviews inbox and replies (filters above) | **Customers → Inbox → filter `channel=google_reviews`**; map old `tab` values to filter keys: `need_approval`→`approval=needs-approval`, `unanswered`→`status=unanswered`, `positive`/`negative`→`sentiment`, `flagged`/`need_human`/`editable`→`status/flag`, `edited`, `all`; preserve review detail drawer and approval actions unchanged. | S/M/O (write actions keep permission/approval rules) | `reviews` / `ai_replies` API gates; no route gate | ↪ `/dashboard/customers?tab=inbox&channel=google_reviews&…` |
| `/dashboard/customer-feedback` | ReviewFeedbackPanel (customer feedback log) | **Customers → Inbox → filter `channel=customer_feedback` / `source=feedback`** (customer voices in one list); keep `ReviewFeedbackPanel` component behavior. | S/M/O | reviews API gates; no route gate | ↪ `/dashboard/customers?tab=inbox&view=customer-feedback` |
| `/dashboard/approvals` | Unified approvals (pending/approved/rejected/all; draft + executable actions) | **Customers → Inbox → filter `approval=needs-approval`** (spec: “Needs approval” filter); all/approved/rejected remain filter values. Keep approval decisions, execute/recheck-permission behavior exactly as-is. | S/M/O; `can_decide` server rules unchanged | — | ↪ `/dashboard/customers?tab=inbox&approval=needs-approval` |
| `/dashboard/tickets` | Unified ticket queue, SLA, acknowledge/resolve/dismiss | **Customers → Inbox → ticket status/escalation/assignee/due-date attributes inside a conversation**; no separate section. Old route redirects to filtered list: `has_ticket=open` / `ticket_status=open|all|resolved|dismissed|overdue`, preserve severity/branch filters. | S/M/O; ticket assignment still requires `ticket_assignment` permission | `ticket_assignment` API gate; no route gate | ↪ `/dashboard/customers?tab=inbox&has_ticket=open` |
| `/dashboard/outbox` | Sending history (pending/posted/failed/flagged) | **Customers → Inbox → view `outbox` / sending history** (or Review requests sent history; pick one home during Phase 2 — see open items); map tabs to `outbox_status`. | S/M/O | — | ↪ `/dashboard/customers?tab=inbox&view=outbox&outbox_status=…` |
| `/dashboard/channels/inbox`, `/dashboard/inbox` | Unified inbox | **Customers → Inbox** (all channels: Google reviews, WhatsApp, social comments, mentions, feedback; channel/branch/status/priority/assignee filters). | S/M/O | `social_inbox` route gate | `/dashboard/inbox` currently redirects; point both to `/dashboard/customers?tab=inbox`. |
| `/dashboard/issues` (hidden legacy), `/dashboard/reviews/issues` | Review issues / topic problems | **Reports → Monthly report → section `review-topics`** (spec: review topics are report sections) or Growth/Performance interpretation panel for live view; keep route redirect and data. | Reports role (see §8) | `reports` / `reviews` API gates | ↪ `/dashboard/reports?tab=monthly&section=review-topics` (proposed; confirm if live issues stay in Growth). |
| `/dashboard/reviews/playground` | AI reply playground/test | **Settings → AI & automations → subview `playground`** (AI reply style/testing); preserve all behavior. | O (if owner/admin setting) or M? preserve existing route access if any | `reviews`/`ai_replies` | ↪ `/dashboard/settings?tab=ai-automations&view=playground` |

### 4.2 Customers

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard/customers` | All contacts table + profile side panel | **Customers → Customers & leads → view `contacts`** (customer records); preserve side panel. | S/M/O | — | ↪ `/dashboard/customers?tab=customers-leads&view=contacts` (new section URL noted as collision — final URL naming decision in Phase 1; see §8). |
| `/dashboard/leads` | Lead pipeline board (WhatsApp/IG/Messenger) | **Customers → Customers & leads → view `pipeline`**; follow-up/escalation settings remain Settings → AI & automations. | S/M/O (leads actions keep existing permissions) | `leads` route gate | ↪ `/dashboard/customers?tab=customers-leads&view=pipeline` |
| `/dashboard/channels/inbox` etc. | see above | **Customers → Inbox** | S/M/O | `social_inbox` | Existing deep links preserved with channel/filter mapping. |
| Review requests (currently in Reviews/Campaigns + `CampaignsSection`, plus ReviewRequestLog/AskForReview/BulkReviewRequests/QR components) | Sending/follow-up/funnel | **Customers → Review requests** tab: sending, follow-up, sent → clicked → reviewed funnel; reuse existing review-request components/endpoints. | S/M/O | `review_requests` feature catalog; verify API/UI gate | Old links/bookmarks in Reviews map to `?tab=review-requests`. |
| Outbox | Sending history | Inbox view `outbox` or Review requests sent-history (choose one in Phase 2; recommended: **Inbox → view `outbox`** so all sending channels stay together). | S/M/O | — | Preserve pending/posted/failed/flagged filters. |

### 4.3 Branches

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard/locations` | Branch list + 9 tabs (details, categories, hours, special-hours, more-hours, service-area, attributes, description, services), bulk edit CSV,groups, map/globe, verification status, AI settings | **Branches → All branches** (default) + **branch Profile editor**. Map old tabs into profile sections: `details`→Profile·Details; `categories`→Profile·Categories; `description`→Profile·Description; `services`→Profile·Services; `attributes`→Profile·Attributes; `hours`→Profile·Hours; `special-hours`→Profile·Hours·Special hours; `more-hours`→Profile·Hours·More hours; `service-area`→Profile·Service area. Add Profile sections for photos, posts, questions, action links, temporary closure. Bulk edit/CSV and groups remain on All branches; map query params (`tab`, branch selection) to profile section anchors. | M/O; existing `locations.view` permission | `locations` API gate; `bulk_edit_csv` for CSV | ↔ `/dashboard/branches` and `/dashboard/branches/[branchId]/profile?section=…` (old query params preserved via redirect mapping). |
| `/dashboard/locations/new`, `/new/customize` | Create location flow | **Branches → All branches → Create location** (keep flow pages/routes under `/dashboard/branches/new`; preserve verification handoff). | M/O | — | Keep deep links via redirects `/dashboard/locations/new…` → `/dashboard/branches/new…`. |
| `/dashboard/services` | Standalone services management (bulk/embedded) | **Branches → branch Profile editor → Services** (embedded mode already exists); bulk/all-branch service management accessible from Branches if needed; do not duplicate as top-level nav. | M/O | — | ↪ `/dashboard/branches?view=services` (or keep embedded service component). |
| Duplicates (if present inside locations/guard components) | duplicate branch/listings handling | **Protection → Scanning & monitoring** (spec: move Duplicates to Protection). | M/O | `guard`/`brand_protection` as applicable | Confirm current component/data; do not drop. |
| Google profiles / connection setup (currently `/dashboard/channels`, channel cards) | Connect/disconnect Google, Google profile status | **Settings → Connections → Google**; verification status/actions appear in Branches Profile and Protection/alert only when action is required. | O (Settings); Managers can still view branch/verification state from Branches | — | ↪ `/dashboard/settings?tab=connections&channel=google` |
| `/dashboard/verification` | Verification requests/PIN/status/history | **Settings → Connections → Verification** (or alert-only link to it when action required); preserve old route redirect. | O for Settings; contextual alert for M | `verifications` route gate | ↪ `/dashboard/settings?tab=connections&view=verification` |

### 4.4 Protection

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard/guard` | Guard monitoring + Brand protection tabs (`monitoring`, `brand`) | **Protection → Alerts & cases** (default) + **Branch changes** (before/after, acknowledgement, approval-gated restore) + **Scanning & monitoring** (fake listings, brand names/keywords, whitelist, evidence packets, complaint guides). Merge Guard + Brand Protection into one section; preserve tabs/actions/approval gates. | M/O; existing `locations.view` for guard | `guard` route gate; Brand tab/actions require `brand_protection` | ↪ `/dashboard/protection`; `?tab=brand`→`?tab=monitoring&view=brand`; monitoring→`?tab=monitoring`/changes mapping. |
| `/dashboard/guard/locations/[locationId]` | Guard location change detail (before/after, acknowledge) | **Protection → Branch changes → branch detail** (`?branch=[id]`); keep restore approval gate. | M/O | `guard` | ↪ `/dashboard/protection?tab=changes&branch=[id]` |
| `/dashboard/guard/alerts/[alertId]/report-guide` | Alert report guide | **Protection → Alerts & cases → alert detail/report guide** (`?alert=[id]&view=report-guide`). | M/O | `guard`/`brand_protection` | ↪ same section/tab with alert id. |
| `/dashboard/guard/scans/[scanId]` | Brand scan evidence packet/detail | **Protection → Scanning & monitoring → scan detail** (`?scan=[id]`). | M/O | `brand_protection` | ↪ same section/tab with scan id. |
| `/dashboard/guard` brand surfaces | Brand names/keywords, whitelist, scans, alerts, evidence packets, complaint guides | **Protection → Scanning & monitoring** (brand config/whitelist/scans/evidence/complaint guides) and **Alerts & cases** (active alerts/cases); preserve same API calls. | M/O | `brand_protection` | Keep PlanRequiredCard/upgrade behavior inside section only. |
| Verification (see Branches) | verification | Settings → Connections or alert-only | O / contextual M | `verifications` | — |

### 4.5 Growth

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard/analytics` | Analytics shell tabs `overview`, `insights`, `growth`, `staff` | **Growth → Performance**: `overview`→Performance overview; `insights` + AI summary merged into one interpretation panel inside Performance; `growth`→Performance conversion/growth section; `staff`→**Reports → Monthly report → employee mentions** (per spec; `analytics/staff/[id]` becomes employee detail under Reports or contextual drill-down; see §8). | M/O | `analytics` feature API gate; `growth` route gate for GrowthPanel | ↪ `/dashboard/growth?tab=performance&view=overview|insights|growth`; staff→`/dashboard/reports?tab=monthly&section=employee-mentions`. |
| `/dashboard/analytics/staff/[id]` | Employee profile (reviews attributed, mentions analysis) | **Reports → Monthly report → Employee mentions → employee detail** (or retained contextual drawer) | M/O | analytics API | ↪ `/dashboard/reports?tab=monthly&section=employee-mentions&staff=[id]` (proposed; confirm). |
| `/dashboard/benchmark` | Benchmark home (saved businesses, own locations, heatmap, focused keywords, themes, AI summary) | **Growth → Visibility** (`?tab=visibility`): local rank, AI-answer visibility, competitors, benchmarking. Reuse Benchmark components inside Visibility; remove separate top-level destination. | M/O; existing `benchmark.view` permission | `benchmarking` route gate; external peers `benchmark_external` | ↪ `/dashboard/growth?tab=visibility&view=benchmark` |
| `/dashboard/benchmark/compare` | Compare report/evidence/period table | **Growth → Visibility → Compare** (`?tab=visibility&view=compare`); preserve subjects query params. | M/O | `benchmarking` (+ `benchmark_external` for peers) | ↪ `/dashboard/growth?tab=visibility&view=compare&…` |
| `/dashboard/benchmark/[id]` | Legacy detail redirect to compare | **Growth → Visibility → Compare** with `main=saved:[id]` (keep redirect chain). | M/O | `benchmarking` | ↪ `/dashboard/growth?tab=visibility&view=compare&main=saved:[id]` |
| `/dashboard/local-rank` | Rank grid / history / competitor overlay | **Growth → Visibility → Rank grid** (`?tab=visibility&view=rank-grid`); reuse component and pay-per-search limits. | M/O | no existing route gate (verify `benchmarking`/`analytics` API) | ↪ `/dashboard/growth?tab=visibility&view=rank-grid` |
| `/dashboard/ai-visibility` | **Currently hidden redirect to `/dashboard`** (no live page) | Proposed **Growth → Visibility → AI-answer visibility** (`?tab=visibility&view=ai-visibility`) if feature exists; otherwise keep route redirect and list as retired/hidden. | M/O | — | Decision needed: surface vs keep hidden; do not silently drop. |
| `/dashboard/posts-media` | Posts & Media tabs `posts`, `google` (Live on Google), `recommend` (Recommended); compose, published posts, Google library, recommendations | **Growth → Content** (`?tab=content`): tabs/views `posts`, `google`, `recommend`; add campaigns/content calendar mapping from existing components (CampaignsSection currently on Reviews; see §8). | M/O | `posts` / `media` / `scheduling` feature catalog; no route gate | ↪ `/dashboard/growth?tab=content&view=posts|google|recommend` |
| `/dashboard/posts`, `/dashboard/media`, `/dashboard/channels/publish` | Legacy redirects to `/dashboard/posts-media` | **Growth → Content** | M/O | — | Redirect chain → `/dashboard/growth?tab=content&view=posts` |
| `/dashboard/growth` | Currently redirects to `/dashboard/analytics?tab=growth` | Repurpose as the **Growth section** route (`/dashboard/growth?tab=performance` default). | M/O | `growth` route gate (existing surface path stays matched) | New section landing; old redirect semantics updated. |
| `/dashboard/channels/foodics` | Foodics hub tabs: overview (analytics), branches mapping, products, menu, settings | **Settings → Connections → Foodics** for connection/settings; **Growth → Performance / Content** for analytics/menu/products (decision needed; see §8); preserve all tabs/components without deleting data. | O for Settings; M for Growth views | `integrations_api` route gate | ↪ via per-tab mapping to `/dashboard/settings?tab=connections&channel=foodics` or Growth views; confirm target for products/menu. |

### 4.6 Reports

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard/reports` | Monthly location reports: generate, preview, download, delete; generate all; portfolio PDF; archive/history list; preview dialog | **Reports → Monthly report** (default) and **Reports → History & scheduling** (existing archive list/sent status; scheduling UI new—see §8). Keep preview/download/delete/generate endpoints unchanged. | **Open — proposed M/O** (was package-gated reports) | `reports` route gate | Keep `/dashboard/reports` as Reports home; optional `?tab=monthly|history`. |
| Report sections: review topics, employee mentions, branch performance, protection outcomes, review-request impact | Existing across Analytics (`InsightsPanel`, `StaffPanel`, topics), customer feedback, protection/guard data, review requests/campaigns | **Reports → Monthly report** sections (reuse existing report PDF sections + analytics components as report sections); remove separate nav pages (e.g. `/reviews/issues`, analytics staff/mentions). | M/O | `reports` (+ feature-specific data access) | Map old routes to `?tab=monthly&section=…`; no new backend features, only composition. |
| Custom reports & export / export | Not a current standalone page; current reports page supports PDF/HTML download per generated report and portfolio PDF | **Reports → Custom reports & export** — new tab composed over existing report generation/export endpoints; if no custom builder exists, list as missing feature (not invented). | M/O | `reports` | Decide scope before Phase 2; existing download/portfolio behavior must remain. |

### 4.7 Settings

| Old route | Current surface | New section / tab / filter | Role | Package | Redirect / notes |
|---|---|---|---|---|---|
| `/dashboard/settings` | Existing tabs `account`, `google`, `social`, `leads`, `connections`; sections: account/profile/country/context/language/tone/marketing/edited/handoff/danger/privacy; Google bulk connect; social Meta/X; lead settings; MCP connections | **Settings → Account & team** (`account` + profile/team members/role presets); **Connections** (`google`, `social`, `connections` MCP, Foodics/payment/POS sources, API/MCP); **AI & automations** (reply style/tone, brand knowledge, templates, approval rules, lead automation from `leads`); **Plan & billing** (plan, usage, invoices, AI credit). | O (owner/admin); members/team permissions keep `team.view` behavior | — | Keep `/dashboard/settings`; map old `?tab=account|google|social|leads|connections` to new tab + anchor. |
| `/dashboard/profile` | Profile details | **Settings → Account & team → Profile** | O; own-profile edits? keep existing permission behavior | — | ↪ `/dashboard/settings?tab=account-team&view=profile` |
| `/dashboard/team` | Team members/roles/permissions | **Settings → Account & team → Members & roles** (plain-language presets + advanced permissions); preserve `team.view` permission and owner-only rules. | O/Admin; existing team permissions | — | ↪ `/dashboard/settings?tab=account-team&view=members` |
| `/dashboard/automations` | Redirect to `/dashboard/channels` | **Settings → AI & automations** (`?tab=ai-automations`); preserve redirect/replace with section tab. | O | — | ↪ `/dashboard/settings?tab=ai-automations` |
| `/dashboard/memory` | Memory (statuses, pending etc.) | **Settings → AI & automations → Brand knowledge** (internal feature name memory; remove user-facing “Memory” label); preserve tabs/filters as subviews. | O | — (verify feature key) | ↪ `/dashboard/settings?tab=ai-automations&view=memory` |
| `/dashboard/databank`, `/dashboard/databank/new` | Databank knowledge base (files/website/text ingest, sources, documents) | **Settings → AI & automations → Brand knowledge / Knowledge base** (remove user-facing “Databank” label); preserve ingest, edit, regenerate, delete. | O | `databank` route gate (+ `crawler` for website crawl) | ↪ `/dashboard/settings?tab=ai-automations&view=databank` |
| `/dashboard/business-intake` | Business intake view (`focus`/`q` params; brand knowledge onboarding) | **Settings → AI & automations → Business intake / Brand knowledge** (preserve query focus; contextual link from onboarding can still open it). | O | — | ↪ `/dashboard/settings?tab=ai-automations&view=business-intake` |
| `/dashboard/templates` | Redirect to WhatsApp templates | **Settings → AI & automations → Reply/message templates** or **Settings → Connections → WhatsApp templates** (pick one; see §8); keep old redirect chain. | O | — | Old route currently `/dashboard/channels/whatsapp?tab=templates`; confirm final target. |
| `/dashboard/catalog` | Redirect to WhatsApp catalog | **Settings → Connections → WhatsApp → Catalog** (or Growth > Content if product catalog is treated as content; decision needed). | O | `social_inbox` / `integrations_api` as API enforces | Current redirect to `/dashboard/channels/whatsapp?tab=catalog`; keep behavior until decision. |
| `/dashboard/channels/[slug]/settings` | Channel-specific settings (auto-reply/AI/automation/token settings) | Split: **Settings → Connections** for connection/config; **Settings → AI & automations** for reply style/approval/automation per channel; **Customers → Inbox** for channel inbox view. | O for settings; existing channel permissions | channel/feature gates | Need per-field split table in Phase 2; do not lose any toggle. |
| `/dashboard/channels` | Connections hub: Google section, messaging channels, Foodics, Meta/X connect/disconnect | **Settings → Connections** (Google, WhatsApp, Instagram, Facebook, X, Foodics, payment/POS, API/MCP). | O (or existing connect permission behavior) | `social_inbox` for social channels, `integrations_api` for Foodics; route itself currently ungated? verify | ↪ `/dashboard/settings?tab=connections` |
| `/dashboard/channels/whatsapp` | Tabs `profile`, `numbers`, `settings`, `catalog`, `templates` | **Settings → Connections → WhatsApp** for profile/numbers/settings/connect; **Settings → AI & automations** for message reply AI/automation if present; templates/catalog mapping as above (see §8). | O | `social_inbox` | Old paths `/templates`→`?tab=templates`, `/catalog`→`?tab=catalog` preserved via redirects. |
| `/dashboard/channels/instagram` | Tabs `profile`, `audience`, `leads`, `posts`, `comments`, `settings` | Profile/settings→**Connections → Instagram**; audience→**Growth → Performance / Visibility?** (decision); leads→**Customers → Customers & leads**; posts→**Growth → Content**; comments→**Customers → Inbox → channel=instagram**. | O for conn; M for growth views; S/M/O inbox | `social_inbox` | Component-level split; preserve tabs/behaviors. |
| `/dashboard/channels/facebook` | Tabs `profile`, `messages`, `posts`, `comments`, `settings` | Profile/settings→**Connections → Facebook**; messages→**Customers → Inbox → channel=facebook**; posts→**Growth → Content**; comments→**Customers → Inbox**. | O conn; S/M/O inbox; M content | `social_inbox` | Component-level split. |
| `/dashboard/channels/x` | Tabs `Overview`, `Mentions`, `Settings`; posts metrics etc. | Overview→**Growth → Performance/Content?** (decision); Mentions→**Customers → Inbox → channel=x&view=mentions**; Settings→**Connections → X**. | O conn; S/M/O mentions; M growth | `social_inbox` | Component-level split; preserve X analytics/DM queues. |
| `/dashboard/usage` | Usage/budget page | **Settings → Plan & billing → Usage** | O | — | ↪ `/dashboard/settings?tab=plan-billing&view=usage` |
| `/dashboard/billing` | Billing overview/invoices/payment | **Settings → Plan & billing** (default) | O | — | ↪ `/dashboard/settings?tab=plan-billing` |
| `/dashboard/billing/credit` | AI credit balance/top-up history | **Settings → Plan & billing → AI credit** | O | — | ↪ `/dashboard/settings?tab=plan-billing&view=credit` |
| `/dashboard/billing/topup` | Credit top-up | **Settings → Plan & billing → Top-up** | O | — | ↪ `/dashboard/settings?tab=plan-billing&view=topup` |
| `/dashboard/plans` | Plans/upgrade catalog (Free Trial/Core/Growth/Enterprise) | **Settings → Plan & billing → Plan** | O | — | ↪ `/dashboard/settings?tab=plan-billing&view=plans` |

### 4.8 Cross-cutting / shared surfaces

| Surface / route | Current behavior | New behavior |
|---|---|---|
| Help & guides `/dashboard/help` | Sidebar Help entry + page contains quick actions, full tour, guide links, Ask prompt | Keep **one Help entry** (`/dashboard/help`); remove per-page competing Page guide strip, Tour auto/offer + Full guide duplication, and header/duplicate Help prompts; keep **one Ask Sayvors entry** (header). Help content updated to new section deep links. |
| Ask Sayvors | Header control + chat store; appears in multiple places | Keep one global header Ask Sayvors entry; ensure no duplicate page-level entry competes. |
| Page guide (`PageGuide.tsx`, `lib/page-guides.ts`) | Per-page collapsible guide strip | Remove competing strip from every page; move useful copy into Help or contextual first-use hints (no duplicate destination). |
| Tour (`TourProvider`, `Welcome to Sayvors`) | First-run welcome tour + page tours | Keep one Help entry; remove automatic competing tour offer; do not run onboarding after setup complete. |
| Notifications `/dashboard/notifications` | Header bell deep-link page, not sidebar | Keep header bell + page reachable; no primary nav item. |
| Global search | Exists in header (`Search… ⌘K`) | Extend to sections, tabs, branches, customers, tickets, features, settings; results route to new section/tab/filter. |
| Breadcrumbs | Existing `Breadcrumbs` component | Show `Section › Tab › Detail`; update labels to new IA. |
| Legacy links found in code/tests | `/dashboard/leadership`, `/dashboard/benchmarking`, `/dashboard/connect`, `/dashboard/leads-archive` appear as string references but have no page route found | Confirm whether real links or test fixtures; add redirects only if real; do not drop silently (see §8). |
| Onboarding / Start here | On Home, includes product intro; hidden after setup? | Show only pre-setup; after setup complete remove from Today. |
| Plan upgrade entry points | Crowns in sidebar + inline PlanGate/PlanRequiredCard/pricing pages | Hide features outside package from navigation; keep **one contextual upgrade card inside the relevant section**; preserve existing PlanGate checks and API entitlement enforcement. |

## 5. Channel hub subview mapping (no feature dropped)

| Hub / tab | Old route | Proposed target |
|---|---|---|
| WhatsApp profile/numbers/settings | `/dashboard/channels/whatsapp?tab=…` | Settings → Connections → WhatsApp |
| WhatsApp templates | `/dashboard/channels/whatsapp?tab=templates` | Settings → AI & automations (templates) **or** Connections → WhatsApp (decide; see §8) |
| WhatsApp catalog | `/dashboard/channels/whatsapp?tab=catalog` | Settings → Connections → WhatsApp → Catalog (or Growth → Content; decide) |
| WhatsApp connect | `/dashboard/channels/whatsapp/connect` | Settings → Connections → WhatsApp connect flow |
| Instagram profile/settings | `/dashboard/channels/instagram` | Settings → Connections → Instagram |
| Instagram audience | `/dashboard/channels/instagram` | Growth → Performance/Visibility audience view (decide) |
| Instagram leads | `/dashboard/channels/instagram` | Customers → Customers & leads → pipeline (filter channel=instagram) |
| Instagram posts | `/dashboard/channels/instagram` | Growth → Content (or Customers → Inbox? existing hub shows IG posts) — confirm subview behavior |
| Instagram comments | `/dashboard/channels/instagram` | Customers → Inbox → channel=instagram&view=comments |
| Facebook profile/settings | `/dashboard/channels/facebook` | Settings → Connections → Facebook |
| Facebook messages | `/dashboard/channels/facebook` | Customers → Inbox → channel=facebook |
| Facebook posts | `/dashboard/channels/facebook` | Growth → Content |
| Facebook comments | `/dashboard/channels/facebook` | Customers → Inbox → channel=facebook&view=comments |
| X Overview | `/dashboard/channels/x` | Growth → Performance (X analytics) |
| X Mentions | `/dashboard/channels/x` | Customers → Inbox → channel=x&view=mentions (and/or Today Needs decision) |
| X Settings | `/dashboard/channels/x` | Settings → Connections → X |
| Foodics overview | `/dashboard/channels/foodics` | Growth → Performance (POS items/metrics) — decide |
| Foodics branches | `/dashboard/channels/foodics` | Branches → All branches mapping — decide |
| Foodics products/menu | `/dashboard/channels/foodics` | Growth → Content or Branches profile — decide |
| Foodics settings | `/dashboard/channels/foodics` | Settings → Connections → Foodics |

## 6. Role visibility matrix

### 6.1 Target UI visibility (per spec)

| Section | Staff | Manager | Owner/Admin |
|---|---|---|---|
| Today | ✓ | ✓ | ✓ |
| Customers | ✓ | ✓ | ✓ |
| Branches | — | ✓ | ✓ |
| Protection | — | ✓ | ✓ |
| Growth | — | ✓ | ✓ |
| Reports | ? (decide) | ? (decide) | ✓ (proposed) |
| Settings | — | — | ✓ |
| Help / Ask Sayvors / Notifications | ✓ | ✓ | ✓ |

Existing server permissions stay in force: `reviews.view` / `customer_feedback` (`reviews.view` in `PATH_PERMISSIONS`), `locations.view` (locations + guard), `analytics.view`, `benchmark.view`, `team.view`; owners always pass. New role presets should be presentation/role-template mapping only; do not replace server `require_perm` checks.

### 6.2 Existing route-level permission map (`PATH_PERMISSIONS`)

- `/dashboard/benchmark` → `benchmark.view`
- `/dashboard/analytics` → `analytics.view`
- `/dashboard/locations` → `locations.view`
- `/dashboard/guard` → `locations.view`
- `/dashboard/reviews` → `reviews.view`
- `/dashboard/customer-feedback` → `reviews.view`
- `/dashboard/team` → `team.view`

New section routes must carry equivalent permissions for each tab/action, and old route redirects must not bypass them.

## 7. Package / entitlement mapping

### 7.1 Existing route-level gates (`SURFACE_FEATURES`)

| Route | Feature key |
|---|---|
| `/dashboard/benchmark` | `benchmarking` |
| `/dashboard/databank` | `databank` |
| `/dashboard/verification` | `verifications` |
| `/dashboard/growth` | `growth` |
| `/dashboard/leads` | `leads` |
| `/dashboard/guard` | `guard` |
| `/dashboard/reports` | `reports` |
| `/dashboard/channels/inbox` | `social_inbox` |
| `/dashboard/channels/whatsapp` | `social_inbox` |
| `/dashboard/channels/instagram` | `social_inbox` |
| `/dashboard/channels/facebook` | `social_inbox` |
| `/dashboard/channels/x` | `social_inbox` |
| `/dashboard/channels/foodics` | `integrations_api` |

### 7.2 Catalog features that apply to new tabs/sections but currently have no route-level gate

Keep API enforcement unchanged; **confirm which of these should hide tabs vs show the contextual upgrade card** before Phase 2:
`brand_protection` (Protection brand tab/actions), `review_requests` (Customers → Review requests), `ticket_assignment` (Inbox ticket assignment), `analytics` (Growth performance), `posts`/`media`/`scheduling` (Growth content), `reviews`/`ai_replies` (Customers Inbox replies), `benchmark_external` (Visibility competitor peers), `crawler` (Brand knowledge website crawl), `databank`, `growth`, `leads`, `guard`, `reports`, `verifications`, `integrations_api`, `social_inbox`.

Policy proposed for Phase 2: if a whole tab is outside the package, do not show the tab in nav; if the section is mixed, show one contextual upgrade card inside the section (not a crown on every row). API `PlanGate`/`PlanRequiredCard` checks stay.

## 8. Open items / cannot-map-yet (must resolve before/while building; do not silently drop)

1. **Reports role visibility** — spec does not state whether Staff/Manager see Reports. Proposed: Manager + Owner/Admin, package `reports`. Confirm.
2. **New Reports tabs** — `Custom reports & export` and `History & scheduling` have no standalone current pages. Existing capabilities: monthly generate/preview/download/delete, generate all, portfolio PDF, archive/history list, `sent_at`/emailed status. Decide whether new tabs are compositions of those or future features (do not invent behavior).
3. **Review topics / Review issues placement** — `/reviews/issues`, `/issues` (hidden legacy) could be Reports section (`review-topics`) or Growth Performance live interpretation panel. Spec says report sections; choose and redirect both.
4. **Employee mentions / Staff analytics** — `/dashboard/analytics?tab=staff` and `/analytics/staff/[id]` move to Reports section or stay Growth Performance drill-down? Spec lists employee mentions under report sections; confirm.
5. **Campaigns & content calendar** — `CampaignsSection` currently renders inside Reviews page (review-request campaigns); Growth → Content includes campaigns/media/calendar. Decide whether review-request campaigns stay Customers → Review requests and what becomes Growth → Content campaigns/calendar (no new feature).
6. **Channel hub subviews lacking direct IA homes** — WhatsApp catalog/templates, Instagram audience/posts/comments, Facebook posts/comments, X overview analytics, Foodics overview/branches/products/menu. Proposed targets in §5; all need product confirmation so no existing feature disappears.
7. **Duplicates** — spec says move Duplicates to Protection; no standalone `/dashboard/duplicates` route found in current route scan. Verify where duplicate branches logic lives (Locations/Guard components) and map it.
8. **Branch profile sections** — photos, posts, questions, action links, temporary closure exist across Locations/Google media/posts; confirm exact source components before composing the single Profile editor.
9. **`ai-visibility`** — currently a redirect to `/dashboard` with no live page/feature. Confirm keep hidden/redirected or surface under Growth → Visibility; list explicitly either way.
10. **Legacy string links with no route** — `/dashboard/leadership`, `/dashboard/benchmarking`, `/dashboard/connect`, `/dashboard/leads-archive` appear in code/tests but no page route exists. Determine whether they are real links, tests/fixtures, or legacy names; redirect only real links.
11. **Verification home** — spec allows Settings or action-only alert; proposed Settings → Connections with old route redirect, plus contextual alert. Confirm.
12. **Global search scope** — must index every section, tab, branch, customer, ticket, feature, setting. Need data-source inventory for tabs/settings/features before Phase 1 shell work.
13. **Package visibility policy** — spec says features outside package do not appear in navigation + one contextual upgrade card; confirm behavior for deep links to hidden tabs (redirect to section with upgrade card vs 404/upgrade page) while keeping API enforcement.

## 9. Phase 0 exit checklist

- [x] Inventory all dashboard page routes, redirects, dynamic routes.
- [x] Inventory current sidebar entries, hub tabs, key filters/query params.
- [x] Map every route to target section/tab/filter with role/package notes.
- [x] List open decisions/unmapped items without dropping features.
- [ ] Product decisions on §8 items (needed before Phase 1/2 routes are finalized).
- [x] Baseline commit recorded: `f6a1544d`.
- [x] No code/UI/API/DB changes made; nothing pushed.
