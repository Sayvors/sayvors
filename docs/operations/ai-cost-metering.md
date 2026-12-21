# AI usage & cost accounting

How Sayvors records AI inference volume and cost so monthly provider bills can
be reconciled and projected.

## Sources of truth

| What | Stored where | Notes |
|---|---|---|
| Per-call AI inference | `llm_usage_events` | One row per provider call/retry attempt: `prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_cents`, `provider_cost_micro_usd`, `infrastructure_cost_micro_usd`, `delivery_cost_micro_usd`, `charge_micro_usd`, `credits_micro`, `ledger_id`, `purpose`, `status`. |
| Tenant wallet / charges | `billing_events` + `users.ai_credit_cents` | `ai_usage` holds reserve and settle to the real per-call cost in cents. Wallet is authoritative for money owed by a tenant. |
| Tenant usage views | `GET /api/v1/llm/usage/summary` | Tokens, calls, per model/purpose/daily (voice excluded). |
| Admin usage views | `GET /api/v1/admin/usage/overview`, `GET /api/v1/admin/usage/voice` | Token totals + TTS engine counts. |
| Monthly finance | `tenant_finance_month` via Admin -> Financials (`ensure_finance_rows`) | `credits_used_cents` = sum of `llm_usage_events.cost_cents`; `actual_cost_micro` = sum of `delivery_cost_micro_usd`. |

## What is measured exactly vs estimated

- **Non-streamed LLM calls:** provider-reported `usage` (`prompt_tokens` /
  `completion_tokens`) from OpenAI-compatible responses and Gemini
  `usage_metadata`. Recorded in `LLMProvider.complete`.
- **Streamed LLM calls:** provider-reported final usage chunk when available.
  OpenAI-compatible streaming requests `stream_options={"include_usage": true}`
  (with a fallback if a compatible server rejects it). Gemini captures
  `usage_metadata`. The usage is attached to the per-request `LLMRequest`
  (`stream_usage`), so concurrent streams never share provider-level token
  state. If no usage chunk arrives, the gateway estimates prompt/completion
  tokens at 4 characters/token and records that fallback.
- **Embeddings (`rag.embed`):** provider-reported token counts are captured when
  returned (OpenAI/compatible `usage.prompt_tokens`, Gemini/Ollama metadata);
  otherwise a 4-chars/token estimate is recorded. Model identity uses the
  provider family (`openai:text-embedding-3-small`) so pricing resolves the
  family rate. Document batches and retrieval query embeddings are both metered
  with tenant attribution where available.
- **Cost math:** `billing/pricing.py` computes provider cost from the editable
  rate card in micro-USD, adds optional `infra_cost_micro_usd`, applies the
  gross-margin multiplier (`margin_bp`), and rounds once to integer cents for
  the durable hold/wallet. Every row stores the rate-card snapshot fields
  (`margin_bp`, `sc_per_usd`, `pricing_version`).
- **Error/retry attempts:** provider failures record an event with zero
  token/cost fields; an auth retry can therefore produce one zero-cost error
  row plus one successful row. Call counts include failed attempts; token/cost
  sums do not.

## Known gaps / limits (check before projecting costs)

1. **Rate card granularity:** LLM provider cost uses family-level rates
   (e.g. `openai`, `openrouter`, `groq`) with editable defaults, not live
   per-model provider invoices. OpenRouter models with different resale prices
   share one family rate unless an admin edits the rate. Treat
   `provider_cost_micro_usd` as a controlled estimate, and reconcile against
   provider invoices for the first month. Per-model rates are not implemented
   yet.
2. **Voice is separate:** hosted ASR charges the wallet (when `asr_minute` rate
   is configured) but does not write an `llm_usage_events` row yet; TTS records
   a `voice.tts` event (characters) but does not yet debit the wallet or fill
   provider-cost fields. Voice costs therefore are not included in
   `tenant_finance_month.actual_cost_micro` / `credits_used_cents` until that
   path is closed.
3. **Embeddings are not wallet-charged:** document/query embedding events are
   metered for visibility, not reserved/settled against tenant AI credits or
   quotas yet. They also price with the family's LLM input rate, which can
   differ from embedding list prices.
4. **Fire-and-forget metering write:** `record_usage_event` schedules an
   independent DB insert and logs failures without raising. Normal operation
   records every call, but a hard crash/DB error in the small window after the
   provider reply can drop an event; the durable ledger settlement is separate
   and can still recover a paid hold from `cost_cents` when the usage row
   exists. Admin finance totals depend on usage rows.
5. **Provider-specific usage nuances:** cached/prompt-cache discounts, Gemini
   thinking/tool tokens and provider-side free tiers are not separately priced
   by the current rate card; multimodal image token accounting follows the
   provider's prompt token number.
6. **Unsuccessful/cancelled streams:** a completed-but-cancelled stream is
   charged from delivered text/usage; a provider failure refunds/reserves at
   zero even though an upstream may still bill partial tokens.
