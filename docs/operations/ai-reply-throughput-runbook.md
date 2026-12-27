# AI-Reply Throughput Runbook

**Target:** 10k msg/min (~167 msg/s) sustained inbound AI replies  
**Planning estimate:** ~2 msg/s per consumer slot; 4 slots per worker process by default  
**Gap:** ~84 consumer slots needed at the planning estimate (167 ÷ ~2 msg/s); the
96-partition ceiling gives ~192 msg/s theoretical capacity. **These are estimates,
not a measured benchmark — the k6 load/chaos test is still pending.**

## Architecture

The inbound AI-reply pipeline is:

```
Meta webhook
  -> meta_webhook_events + event_outbox row (one Postgres transaction)
  -> outbox relay publishes to meta-events Kafka topic
  -> meta_events_worker (Kafka consumer group meta-events-replier)
    -> _process_event -> handlers (_handle_message_received, etc.)
    -> LLM reply via llm/gateway.py (budgeted: check_feature + credit reserve)
    -> adapter.send_text_message() -> Meta Cloud API
```

Kafka topic `meta-events` is provisioned with **96 partitions** (Phase 2;
expanded additively from 12 by `provision_topics()` at worker startup —
idempotent, never shrinks, and tolerates two workers racing). Each worker
process runs `META_EVENTS_CONSUMER_CONCURRENCY` independent consumers (default
**4**) in the `meta-events-replier` group. Kafka assigns each partition to
exactly one consumer in the group, and each slot processes its messages
sequentially: per-partition ordering is preserved while different partitions
are processed concurrently. Offsets commit only after the DB outcome is
durable; a slot failure recreates only that slot's consumer.

Outbox publishing supports conversation keying behind
`OUTBOX_META_CONVERSATION_KEYING` (default **false**). When enabled, Meta
records are keyed by provider + external asset + hashed participant instead of
connection/tenant, so one busy number spreads over all 96 partitions while one
conversation stays ordered. Connection-level events (`smb.contacts`,
`connection.disconnect`, `account.update`) fall back to the connection/asset
key. Enable the flag only after the legacy backlog drains (see rollout section
below).

Every LLM call is bounded by `LLM_REQUEST_TIMEOUT_SECONDS` (default 60s) and
the inbound AI-reply generation by `AI_REPLY_DEADLINE_SECONDS` (default 90s).
A stalled provider raises `ProviderError(504)`, refunds the credit hold, marks
the usage row failed/zero cost and frees the consumer slot instead of holding
it indefinitely.

## Scaling knobs: WORKER_LOOPS and META_EVENTS_CONSUMER_CONCURRENCY

The worker entrypoint (`python -m app.workers`) starts every registered loop
by default. To run only the AI-reply loop:

```bash
WORKER_LOOPS=meta-events-ai-replies \
META_EVENTS_CONSUMER_CONCURRENCY=4 \
python -m app.workers
```

Unknown loop names fail fast (`SystemExit`), so a typo'd env var cannot
silently run nothing. Total active consumers in the group = replicas ×
`META_EVENTS_CONSUMER_CONCURRENCY`; consumers beyond the topic partition count
sit idle. Keep the value `>= 1`; the worker clamps it to `1..32`.

The default (unset `WORKER_LOOPS`) starts every loop on one process — the
single-container dev topology. For production, split by role:

| Role | WORKER_LOOPS | Purpose |
|------|-------------|---------|
| API | `RUN_BACKGROUND_WORKERS=false` | HTTP only, no loops |
| AI worker | `meta-events-ai-replies,escalation-sweeps` | Inbound replies + 24h resume |
| General worker | `google-reviews-auto-reply,lead-actions,post-publisher,analytics-consumer,...` | Everything else |

Multiple AI worker replicas can run in parallel; Kafka rebalances the 96
partitions across all consumer slots in the group.

## Throughput math

Planning estimates, not measured results:

| Metric | Value |
|--------|-------|
| Estimated per consumer slot | ~2 msg/s (~120 msg/min) |
| Slots per worker process | 4 (`META_EVENTS_CONSUMER_CONCURRENCY`, clamped `1..32`) |
| Per-worker theoretical | ~8 msg/s before provider/DB limits |
| Partitions (Phase 2 plan) | 96 (max active consumer slots = 96 → ~192 msg/s theoretical cap) |
| Target | 10k msg/min (~167 msg/s) |
| Worker processes needed at target | ceil(167 / (4 × 2)) = ~21 (84 slots) |
| Per-connection cap with conversation keying off (default) | ~2 msg/s (one partition/slot; see below) |

The 2 msg/s per-slot estimate assumes processing is dominated by:
1. LLM generation (typically 2–3 sequential calls per reply, budgeted with
   reserve/settle; each provider call is bounded by `LLM_REQUEST_TIMEOUT_SECONDS`
   and reply generation by `AI_REPLY_DEADLINE_SECONDS`)
2. Meta Cloud API send latency
3. DB round trips in the reply path
4. One message per poll (`max_poll_records=1`) preserving per-partition order

The outbox relay adds ingress-to-consumer lag outside the slot; check outbox
backlog and consumer lag separately (see Monitoring).

Raising slots per process multiplies throughput only until total slots reach
the `meta-events` partition count (96 after expansion). With conversation
keying disabled (default), meta events without a usable conversation key are
keyed by connection/tenant, so one busy connection/tenant can be pinned to a
single partition (~1 slot ≈ ~2 msg/s) regardless of total cluster slots.
Conversation keying spreads one tenant/number across partitions; enable it
after draining legacy backlog so old and new keys cannot interleave one
conversation.

## Ingress commit batching (Phase 3)

The webhook ingress previously committed per raw event (~4 round trips: begin,
insert outbox, insert webhook row, commit). At 10k msg/min that was ~40k commit
round trips/min just for ingress. `ingress` now stages all raw events from one
Meta delivery on the request session and commits once; `_store_event` uses a
SAVEPOINT for its insert so a duplicate mid-batch rolls back only that insert
and never discards sibling events already staged. An unexpected failure rolls
back the whole delivery and Meta's retry re-processes it idempotently.

This does not change the consumer path — only the ingress publisher.

## Consumer round-trip consolidation (Phase 3)

The normal reply path used to read the tenant `users` row four times (typing
flag in its own new session, chat settings, response style/voice/lead settings,
then the prompt user object) and reload `whatsapp_thread_states` up to three
times. It now:

- loads the tenant row once (`_load_reply_user`) and passes it through typing,
  chat voice settings, response style, lead settings and `_generate_reply`;
- lets `_typing_indicator_enabled` use a shared session or preloaded value
  instead of opening a second session per message;
- loads `WhatsAppThreadState` once and hands it to `apply_classification` and
  `_generate_reply` (which returns the updated state);
- reuses the loaded tenant row for Instagram/Facebook response style and
  Facebook follow-up settings;
- checks `prompt_once` with `LIMIT 1` instead of `COUNT(*)`.

Net effect on a normal WhatsApp reply: **4 tenant SELECTs → 1**, one fewer
connection checkout, and up to **2 repeated thread-state SELECTs removed**.
Further opportunities are sharing the history window between the classifier
and reply prompt and moving optional post-reply enrichment off the slot.

## Runbook: scaling up

### 1. Verify current throughput

```bash
# Check consumer lag (should be near 0 in steady state)
kafka-consumer-groups --bootstrap-server kafka:9092 \
  --describe --group meta-events-replier

# Check outbox backlog (should be near 0)
psql -c "SELECT status, count(*) FROM event_outbox WHERE event_type LIKE 'meta.%' GROUP BY status;"
```

### 2. Add AI worker replicas

```bash
# On each AI worker host:
WORKER_LOOPS=meta-events-ai-replies,escalation-sweeps \
META_EVENTS_CONSUMER_CONCURRENCY=4 \
python -m app.workers
```

Start with 2-4 replicas (each 4 slots), then double until consumer lag stays
near 0 under load. More than 96 active consumers against the 96 partitions
leaves the extras idle; raise `META_EVENTS_CONSUMER_CONCURRENCY` or replicas
within the partition budget.

### 3. Watch for rebalancing

Kafka rebalances partitions when consumers join/leave. During rebalance,
message processing pauses briefly. Scale in steps (add 2-4 replicas at a
time) and wait for lag to clear between steps.

### 4. Partitions and topic expansion

The checked-in topic plan is 96 partitions for `meta-events`. On worker
startup `provision_topics()` expands any existing topic below its planned
count with `create_partitions`; it never shrinks a larger topic and re-checks
if another worker expanded concurrently. Verify partition counts:

```bash
kafka-topics --bootstrap-server kafka:9092 --describe --topic meta-events
```

If `KAFKA_PROVISION_TOPICS=false`, expand manually (96 is additive; Kafka
cannot reduce partitions):

```bash
kafka-topics --bootstrap-server kafka:9092 \
  --alter --topic meta-events --partitions 96
```

Increasing partitions requires the consumer group to rebalance. Plan for a
brief processing pause. Kafka's default partitioner hashes keys modulo the
partition count, so an expansion remaps where a key lands; perform the 12→96
expansion after draining the meta outbox/Kafka backlog (same pre-check as the
conversation-key rollout) to avoid an in-flight conversation straddling old
and new partitions.

### 5. Conversation-key rollout

Conversation keying is gated by `OUTBOX_META_CONVERSATION_KEYING` (default
false) so a deploy cannot mix old connection/tenant-keyed and new
conversation-keyed events for one conversation across partitions during
rollout:

1. Let legacy outbox backlog drain:
   ```bash
   psql -c "SELECT status, count(*) FROM event_outbox WHERE event_type LIKE 'meta.%' GROUP BY status;"
   kafka-consumer-groups --bootstrap-server kafka:9092 \
     --describe --group meta-events-replier
   ```
   Wait until pending/failed meta rows and consumer lag are near zero.
2. Set `OUTBOX_META_CONVERSATION_KEYING=true` on every outbox-relay process
   (API/worker that runs `OutboxWorker`) and restart them.
3. Watch consumer lag per partition and error rate; roll back by setting the
   flag false only after the new backlog drains for the same reason.

## Runbook: scaling down

Reduce `META_EVENTS_CONSUMER_CONCURRENCY` and/or replicas in steps. Kafka will
rebalance partitions to remaining consumers. Consumer lag may rise briefly
during rebalance but should clear.

Each slot owns its own DB session during message processing plus short
metering/budget sessions; size `DB_POOL_SIZE` + `DB_POOL_MAX_OVERFLOW` per
worker process for the slot count before raising concurrency.

## Monitoring

| Metric | Healthy | Alert threshold |
|--------|---------|-----------------|
| Consumer lag | ~0 | > 100 for 5 min |
| Outbox backlog (meta.*) | ~0 | > 1000 for 5 min |
| AI reply latency (p95) | < 5s | > 15s |
| Worker errors/min | ~0 | > 10 |

## Code check (2026-12-27)

Verified against the current code:
- `config.py`: `META_EVENTS_CONSUMER_CONCURRENCY=4` (clamped `1..32` by the
  worker), `OUTBOX_META_CONVERSATION_KEYING=False`,
  `LLM_REQUEST_TIMEOUT_SECONDS=60.0`, `AI_REPLY_DEADLINE_SECONDS=90.0`.
- `meta_events_worker.py`: independent consumer slots in group
  `meta-events-replier`, `max_poll_records=1`, manual commit only after the DB
  outcome, per-slot failure isolation/recreation, unique `client_id` per slot.
- `kafka/topics.py`: `meta-events` planned at 96 partitions;
  `provision_topics()` expands existing topics additively and tolerates
  concurrent expansion; called from worker startup.
- `outbox/worker.py` and `partition_key.py`: legacy connection/tenant key by
  default; conversation key (`provider + asset + hashed participant`) only
  when `OUTBOX_META_CONVERSATION_KEYING=true`.
- `webhooks/router.py`: one commit per Meta delivery with per-event
  `SAVEPOINT` duplicate isolation.
- `llm/providers/base.py` / `consumer.py`: provider timeout and per-reply
  generation deadline enforcement with hold refund and usage finalization.
- Tests pinning the contract: `test_meta_events_worker_concurrency.py`,
  `test_meta_partitioning.py`.

## Related

- `docs/operations/workers-and-jobs.md` — worker startup and loop selection
- `docs/database/README.md` — PgBouncer + reader URL config
- M-9(d): composite index on `llm_usage_events(tenant_id, created_at)` and
  GIN trigram indexes on `review_insights` — already applied
  (migrations `f5a8c2d6e9b14371`, `f5a8c2d6e9b14372`)
