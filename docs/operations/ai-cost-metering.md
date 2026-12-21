# AI usage & cost accounting

How Sayvors records AI inference volume and cost so provider bills can be
reconciled, projected and audited.

## Sources of truth

| What | Stored where | Notes |
|---|---|---|
| Per-call AI inference | `llm_usage_events` | One row per provider attempt (LLM, embedding, TTS, ASR). Starts as `pending` **before** the provider call, then is updated to `ok` / `error` / `cancelled` with tokens, provider/model identity, `provider_cost_micro_usd`, `infrastructure_cost_micro_usd`, `delivery_cost_micro_usd`, `charge_micro_usd`, `credits_micro`, `cost_cents` (legacy display), `ledger_id`, `purpose`, `status`. Voice rows use `total_tokens` as the billable quantity (TTS characters, ASR audio milliseconds). |
| Tenant wallet / charges | `users.ai_credit_micro_usd` + `billing_events` | Canonical unit is **micro-USD** integer (1 USD = 1,000,000 micro-USD; 1 cent = 10,000). Holds reserve/settle exact micro-USD. Legacy `ai_credit_cents` / `*_cents` columns remain whole-cent display snapshots derived from micro. Redis mirror holds legacy whole-cent display and is never authoritative. |
| Tenant usage views | `GET /api/v1/llm/usage/summary` | Tokens, calls, per model/purpose/daily (voice excluded; embeddings included). |
| Admin usage views | `GET /api/v1/admin/usage/overview`, `GET /api/v1/admin/usage/voice` | Token totals, TTS engine counts, ASR transcription minutes/calls (`asr` block). |
| Admin pricing | `GET/PUT /api/v1/admin/pricing`, `POST /api/v1/admin/pricing/official/sync` | Editable rate card: `llm_input`, `llm_output`, `embed_input`, retail voice `asr_minute` / `tts_kchar`, wholesale voice `asr_minute_cost` / `tts_kchar_cost`, credits/margin/infra. Supports family/provider keys and exact `provider:model` overrides. |
| Monthly finance | `tenant_finance_month` via Admin -> Financials (`ensure_finance_rows`) | `credits_used_micro_usd` = exact sum of usage `charge_micro_usd`; `credits_used_cents` is the aggregate whole-cent display value. `actual_cost_micro` = sum of `delivery_cost_micro_usd`. Voice and embedding rows are included. |

## Exact accounting rules

- **Exact micro-USD wallet.** LLM, embedding and voice charges settle at
  micro-USD precision; there is no per-call rounding to the next cent. A
  $0.000375 call debits 375 micro-USD, and a month of small calls accumulates
  only their real total. `*_cents` columns/APIs are derived snapshots for
  compatibility and are never used as the authoritative balance. Monthly
  finance keeps both exact `credits_used_micro_usd` and aggregate cents.
- **Per-model rates.** `llm_input`, `llm_output` and `embed_input` support
  exact `provider:model` overrides that beat provider-family rates. Curated
  list-price defaults (cents per 1M tokens) cover the built-in catalog models
  and common embedding models; family defaults remain the fallback for
  custom/unknown ids and every default is admin-editable.
- **Official OpenRouter sync.** `POST /api/v1/admin/pricing/official/sync`
  (Admin Pricing → “Sync configured”) fetches the official OpenRouter model
  list and saves exact `openrouter:<model>` input/output overrides for every
  configured OpenRouter model in `llm_model_configs`. Models missing from the
  official list are reported, never guessed. The per-model “Apply” action
  saves one model.
- **Voice provider cost is independent wholesale data.** Retail voice charges
  come from `asr_minute` / `tts_kchar`. Finance provider cost comes from
  `asr_minute_cost` / `tts_kchar_cost`, keyed by provider or
  `provider:model`, and is **not** derived from retail × margin. Defaults:
  ElevenLabs ASR 2¢/min, faster-whisper 0, generic fallback 5¢/min; Edge TTS
  0, Fish 1.5¢/1k chars, ElevenLabs 5¢, OpenAI 2¢, generic fallback 5¢.
  Admins should replace defaults with negotiated wholesale rates and reconcile
  against the first invoice.
- **Non-streamed LLM calls:** provider-reported `usage` (`prompt_tokens` /
  `completion_tokens`) from OpenAI-compatible responses and Gemini
  `usage_metadata`. Recorded in `LLMProvider.complete`.
- **Streamed LLM calls:** provider-reported final usage chunk when available.
  OpenAI-compatible streaming requests `stream_options={"include_usage": true}`
  (with a fallback if a compatible server rejects it). Gemini captures
  `usage_metadata`. Usage attaches to the per-request `LLMRequest.stream_usage`,
  so concurrent streams never share provider token state. If no usage chunk
  arrives, prompt/completion tokens are estimated at 4 characters/token.
- **Embeddings (`rag.embed`):** provider-reported token counts when returned
  (OpenAI/compatible/Gemini/Ollama); else 4-chars/token estimate. A
  conservative micro-USD hold is reserved before the call, settled to exact
  tokens after, and refunded on failure. An empty wallet blocks the provider
  call and the caller degrades to keyword search / vectors-off. Cache hits
  make no provider call and cost nothing.
- **TTS (`voice.tts`) and ASR (`voice.asr`):** a `pending` usage row is created
  before the provider call. On success the row is finalized with exact
  characters/duration, retail micro charge, separate provider cost fields and
  ledger link; failures finalize as zero-cost error rows. Deterministic event
  ids + ledger idempotency keys make job/webhook retries bill and record once.
- **LLM metering writes:** events are pre-written before the provider call and
  finalized with 3 bounded retries. A hard process death after the provider
  reply leaves a `pending` row; the reaper marks pending rows older than the
  stale window (`USAGE_PENDING_STALE_SECONDS`) as `error` with an “abandoned”
  marker, so no attempt disappears silently. The durable ledger hold still
  settles/expires independently; a priced finalized row lets the reaper recover
  a missed `settle` via `ledger_id` + `charge_micro_usd`.
- **Error/retry attempts:** provider failures record a zero token/cost event;
  auth retries can produce one error row plus one successful row. Call counts
  include failed attempts; token/cost sums do not.

## Remaining limits (honest scope)

1. **Invoice reconciliation is still an operator step, not magic.** Curated
   defaults and OpenRouter official sync cover known catalog/OpenRouter models,
   but OpenAI/Gemini/Groq/etc. have no universal public price API and custom
   models start from family defaults. Confirm month-one invoices and set exact
   `provider:model` overrides; treat `provider_cost_micro_usd` as a controlled
   estimate until then.
2. **Voice wholesale defaults are estimates.** The rate card now stores
   provider cost separately (no retail-margin inversion), but the code defaults
   must be aligned with your actual ASR/TTS contracts.
3. **Abandoned in-flight calls.** If the process dies after a provider replied
   but before finalization, the pending row is preserved and marked abandoned
   with zero recorded cost; exact provider tokens/cost for that one in-flight
   call cannot be known locally. Reconcile rare abandoned rows against the
   provider dashboard. The wallet hold expires/refunds independently.
4. **Provider-specific usage nuances:** cached/prompt-cache discounts, Gemini
   thinking/tool tokens and provider-side free tiers are not separately priced;
   multimodal image token accounting follows the provider's prompt token count.
5. **Unsuccessful/cancelled streams:** a completed-but-cancelled stream is
   charged from delivered text/usage; a provider failure refunds at zero even
   though an upstream may still bill partial tokens.
