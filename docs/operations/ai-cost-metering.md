# AI usage & cost accounting

How Sayvors records AI inference volume and cost so monthly provider bills can
be reconciled and projected.

## Sources of truth

| What | Stored where | Notes |
|---|---|---|
| Per-call AI inference | `llm_usage_events` | One row per provider call/retry attempt (LLM, embedding, TTS, ASR): `prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_cents`, `provider_cost_micro_usd`, `infrastructure_cost_micro_usd`, `delivery_cost_micro_usd`, `charge_micro_usd`, `credits_micro`, `ledger_id`, `purpose`, `status`. For voice rows `total_tokens` is the billable quantity (TTS characters, ASR audio milliseconds). |
| Tenant wallet / charges | `billing_events` + `users.ai_credit_cents` | `ai_usage` holds reserve and settle to the real per-call cost in cents. Wallet is authoritative for money owed by a tenant. Voice and embedding charges use the same durable hold/settle ledger. |
| Tenant usage views | `GET /api/v1/llm/usage/summary` | Tokens, calls, per model/purpose/daily (voice excluded; embeddings included). |
| Admin usage views | `GET /api/v1/admin/usage/overview`, `GET /api/v1/admin/usage/voice` | Token totals, TTS engine counts, and ASR transcription minutes/calls (`asr` block). |
| Admin pricing | `GET/PUT /api/v1/admin/pricing` | Editable rate card: `llm_input`, `llm_output`, `embed_input`, `asr_minute`, `tts_kchar`, credits/margin/infra. Supports provider-family keys and exact `provider:model` override keys. |
| Monthly finance | `tenant_finance_month` via Admin -> Financials (`ensure_finance_rows`) | `credits_used_cents` = sum of `llm_usage_events.cost_cents`; `actual_cost_micro` = sum of `delivery_cost_micro_usd`. Voice and embedding rows are included. |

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
  provider family (`openai:text-embedding-3-small`). Before the provider call
  the wallet reserves a conservative estimate; after the response the hold
  settles to the real token cost (or zero on failure). An empty wallet blocks
  the provider call and the feature degrades to keyword search / vectors-off.
  Document batches and retrieval query embeddings are both charged and metered
  with tenant attribution (cache hits make no provider call and cost nothing).
- **Text-to-speech (`voice.tts`):** characters are metered and the configured
  retail `tts_kchar` rate is debited to the wallet after synthesis. Each event
  stores the characters, provider/model identity, cost fields and `ledger_id`.
  Job/webhook idempotency keys prevent retried synthesis from double-charging
  or duplicating the event row. Failed synthesis records a zero-cost event.
- **Speech-to-text (`voice.asr`):** successful hosted or local transcriptions
  are metered with provider/model identity and audio milliseconds. The
  configured retail `asr_minute` rate is debited post-paid. Repeated delivery
  of the same webhook/job reuses the idempotency key so the wallet is charged
  once and only one event row is written. Local faster-whisper is metered for
  visibility; a zero `asr_minute` rate records zero charge.
- **Cost math:** `billing/pricing.py` computes provider cost from the editable
  rate card in micro-USD, adds optional `infra_cost_micro_usd`, applies the
  gross-margin multiplier (`margin_bp`), and rounds once to integer cents for
  the durable hold/wallet. LLM and embedding rates are provider-cost inputs;
  voice rates are retail charges, so the voice provider-cost basis is derived
  by backing the configured margin out of the retail charge. Every row stores
  the rate-card snapshot fields (`margin_bp`, `sc_per_usd`, `pricing_version`).
- **Per-model overrides:** an exact `provider:model` row in `pricing_rates`
  beats its provider family for both `llm_input`/`llm_output` and
  `embed_input`. Admin -> Pricing lists saved overrides and has an “Apply”
  action on the official OpenRouter price table that saves exact input/output
  overrides for that model (never applied automatically).
- **Error/retry attempts:** provider failures record an event with zero
  token/cost fields; an auth retry can therefore produce one zero-cost error
  row plus one successful row. Call counts include failed LLM/embedding
  attempts; token/cost sums do not.
- **Durable event writes:** `record_usage_event`, `record_voice_event` and
  embedding recording are awaited by the call path and retry transient DB
  failures (3 attempts). Voice events carry deterministic ids from their
  idempotency key so a duplicate write is a no-op. If every attempt fails, the
  failure is logged with tenant/model/tokens/cost context; generation is not
  turned into an error, and the durable ledger remains authoritative.

## Remaining limits (check before projecting costs)

1. **Rate-card defaults are estimates until reconciled.** Family defaults and
   embedding defaults are code rate-card values, not live provider invoices.
   Apply exact `provider:model` overrides in Admin -> Pricing (or the official
   OpenRouter table) for models whose wholesale price differs from the family
   default. `provider_cost_micro_usd` is a controlled estimate until reconciled
   against provider invoices for the first month.
2. **Voice provider-cost basis is derived from retail × margin.** The rate card
   stores retail voice prices (`asr_minute`, `tts_kchar`), not separate
   wholesale voice cost rates. `actual_cost_micro` for voice is therefore an
   estimate derived from the configured margin; calibrate the voice rate/margin
   against the ASR/TTS invoice before treating it as exact COGS.
3. **Per-call cent rounding.** Wallet ledger amounts are integer cents, so any
   positive embedding or voice charge rounds up to the next cent. Small
   embedding queries in particular can round to 1 cent per call; high-volume
   query workloads should be sized with this rounding in mind.
4. **Hard process death window.** Writes are awaited with retries, so normal
   operation records every call/charge. A hard crash/power loss between the
   provider reply and the DB commit can still lose a usage row; the durable
   hold ledger and reaper recover wallet settlement when a row carries
   `ledger_id` + `cost_cents`, but a missing row can require invoice
   reconciliation. Reconcile month one against provider dashboards.
5. **Provider-specific usage nuances:** cached/prompt-cache discounts, Gemini
   thinking/tool tokens and provider-side free tiers are not separately priced;
   multimodal image token accounting follows the provider's prompt token
   number. Failed ASR attempts are not written as usage rows (no duration is
   known); failed TTS attempts are written at zero cost.
6. **Unsuccessful/cancelled streams:** a completed-but-cancelled stream is
   charged from delivered text/usage; a provider failure refunds/reserves at
   zero even though an upstream may still bill partial tokens.
