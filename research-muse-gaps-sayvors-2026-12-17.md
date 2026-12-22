# Muse gaps & Sayvors opportunities — research synthesis (2026-12-17)

12 parallel research agents covered Meta Muse limitations, SMB reputation pain,
social media/agency pain, AI skills, competitor landscape, AI visibility/AEO,
review growth/compliance, Foodics/restaurants, trust/security, video/campaigns,
and Meta/WhatsApp/Instagram messaging constraints. Sources include official Meta
and Google docs, Reddit/Quora/Stack Overflow/communities, reviews, and 2026
industry surveys.

## Positioning

> Muse is a general personal assistant that waits for a request and an approval.
> Sayvors is the reputation and customer-operations system that monitors 24/7,
> acts under business rules, and proves the outcome.

Muse is not a reputation-management system: it has no native Google Business
Profile connector, no team/role model, no review-request engine, no multi-location
governance, no finished media pipeline, and no system of record. Its approval model
(one account holder tapping Allow; sensitive writes every time) makes it an
on-demand task assistant, not an always-on operations layer.

## Ranked opportunities (Sayvors can, Muse cannot)

| # | Opportunity | Evidence | What to ship |
|---|---|---|---|
| 1 | **Policy-gated review reply queue + Review-to-Rescue** | 89% expect a response; only ~51% of SMBs reply; 50% are put off by templated replies. Muse has no native GBP connector and requires individual approvals. | AI reply per review with approval mode/rating gate; 1-tap approve/publish via Google API; ≤3★ review auto-opens ticket and sends private WhatsApp handoff with review context; track recovery. |
| 2 | **Order-triggered Review Growth Engine** | Only 47% of SMBs have 20+ reviews; 47% of consumers avoid businesses with fewer than 20; asking yields ~1 review per 10 requests, WhatsApp clicks strongest; Google bans gating/incentives. | Foodics/order webhook + QR per order -> WhatsApp/email review ask after fulfilment; reminder at day 3; dedupe per order; every guest gets public link; block incentive/quota language; per-branch ask/reply dashboard. |
| 3 | **Foodics/order-aware reputation operations** | Foodics exposes order/customer/branch context; Foodics MCP is aggregate/read-only and has no review workflow; delivery-app complaints (HungerStation/Jahez/Keeta) are missed by review tools. | Match review to order; reply with actual dish/order context; route late/cold/missing complaints with order + delivery source to an internal ticket and claim checklist; issue tracked coupon; morning branch brief (new reviews × orders × stockouts). |
| 4 | **Multi-location & agency control plane** | Groups with 50-600 locations need profile locks/approval tiers; agencies lose approvals across WhatsApp/email/screenshots; Hootsuite gates approval workflows to expensive tiers; Muse is one personal account. | Server-enforced branch RBAC, draft vs publish permissions, one approval queue with no-login client approval links, branded monthly PDF/portfolio report included, local-vs-corporate voice, competitor league table. |
| 5 | **AI Answer Accuracy Guard (AI Visibility / AEO)** | 45% of US adults used AI for local recommendations in 2026; ChatGPT recommended only 30.9% and AI Overviews 14.9% of tracked SMBs; 20-27% of AI answers contained details businesses do not publish; 93% of audited London firms had wrong/missing facts. Muse has no cross-engine visibility or accuracy layer. | Weekly probes across ChatGPT, Gemini, Perplexity and Google AI for hours/phone/services/locations; diff against verified facts; alert on wrong facts; fix queue (FAQ, services, schema, GBP fields, reviews); confidence-graded share-of-AI-voice report; MCP tool exposing it in Muse. |
| 6 | **Verified Business Facts Health** | Muse invented prices, wrong phone numbers and closed restaurants; 48% of developers trust AI only when output is verifiable; 93% want citations. | One verified facts ledger (hours, locations, services, prices, policies, staff) with staleness/conflict flags; publish to Google/website; pre-send claim check; citations in reports; audit trail. |
| 7 | **Finished content engine + one-compose multi-surface publishing** | Short-form video is top format (~60% use, 49% top ROI); 63% use AI video; but AI slop gets penalized (LinkedIn flagged posts ~40% fewer views; Snapchat removes AI video); carousels outperform; Muse drafts copy but produces no finished media and publishes Meta-only. | Brand kit + templates; photo/video/carousel/quote-card assembly; one asset fanned out to IG/FB/GBP/TikTok/LinkedIn/X/WhatsApp status/email with per-platform captions and sizes; human-provided photo flow via WhatsApp; disclosure flags; approval queue; performance loop. |
| 8 | **Local campaign packs / one brief -> full campaign** | SMB capacity is the blocker (66% spend <$1k/yr on marketing; consistency is hardest); Muse connects Meta surfaces but cannot run email/SMS/WhatsApp/POS offers; 93% say personalization lifts leads. | Offer brief -> GBP post/offer, social posts/reels, WhatsApp template, email sequence, QR/landing, DM follow-up; fact-checked claims; approvals; no Meta Ads write permissions required initially. |
| 9 | **Eval-gated Skills system** | Compact skills beat long docs (+19-21 pts); partial context worse than none (8.15 vs 9.18/10); review text/tool output is untrusted; retries without idempotency duplicate actions; only 5/18 AI review replies were postable in one test due invented promises. | Skill = procedure + tenant context + tools + guardrails + approval tier + evals + version + analytics. Ship review-reply, inbox-reply, review-recovery, review-request, ad-campaign-copy, email-sequence, video-script, social-calendar, performance-report. |
| 10 | **Trust, audit & rollback as a feature** | Muse incidents: leaked home address, 187k iMessages synced, bank balances cross-account leak, $888/mo accidental insurance plan, 6,800 enumerable share links, prompt-injection credential theft. 79% of IT leaders reversed an agent action; only 6% can detect/halt/rollback; 28% can trace actions. | Tenant isolation, append-only audit log export, scoped/expiring approvals, replay/rollback, no training on tenant data, fact-grounding checks, explicit data ownership. "Muse prepares; Sayvors executes and proves." |
| 11 | **Compliance runtime + fallback router** | WhatsApp 24h window/templates/quality/pacing; error codes such as 131049 (per-user marketing cap), 131047, 131064/132015; failures feel random (30-45% reported); Meta bans general-purpose bots on WhatsApp API; Muse approval/log is personal, not a tenant audit. | Policy gate per channel: consent proof, 24h window, template category/quality/pacing, portfolio limits, escalation SLA; exportable audit ledger per action (window, template version, policy decision, provider ID, error, retry, approver); fallback to email/SMS/inbox on block. |
| 12 | **Transparent, anti-contract-trap pricing** | Birdeye: 90-day written notice, 8% innovation fee, quote-only; Podium: $399-599/mo, 12-month auto-renew, $22k early termination complaint; SOCi feed lag/bland AI; GHL broad not best-of-breed. | Published per-branch pricing, month-to-month, one-click cancel, approvals/white-label/reports included, transparent usage. Counter-position as "reputation software without the contract trap." |

## Build-first sequence

1. **Skills foundation + first 2 skills** (`review-reply`, `review-recovery`) with eval tests, fact grounding, approval tiers, audit log.
2. **Policy-gated review queue + Review-to-Rescue** (uses existing review engine, tickets, handoff codes, WhatsApp).
3. **Order-triggered review requests** via Foodics/order webhook + WhatsApp template + compliance gate + QR per order.
4. **Branch RBAC + one approval queue + no-login client approval + monthly outcome PDF/report**.
5. **AI Answer Accuracy Guard + weekly Fix-It/Competitor report**.
6. **Finished media/content engine + cross-platform fan-out incl. GBP** and **campaign packs**.

## Guardrails / what not to do

- Never gate reviews, incentivize reviews, or ask only happy customers (Google policy, FTC).
- No AI-generated food photos presented as real; real photos via staff WhatsApp flow + brand templates.
- No generic chat assistant race against Muse; make Muse an MCP distribution channel and keep writes/approvals/audit in Sayvors.
- Do not request Meta Ads write permissions until deliberately scoped; campaign skills start with planning/copy/owned channels.

## Source research files saved

- `research-smb-reputation-pain-2026-12-17.md`
- `research-google-reviews-smb-2026-12-17.md`
- `research-social-media-pain-points-2026-12-17.md`
- Additional agent evidence embedded above from official Meta/Google docs, Reuters, BBC, Wirecutter/Verge/Ars/Decrypt, BrightLocal, Sprout, HubSpot, Wyzowl, Foodics API docs, etc.
