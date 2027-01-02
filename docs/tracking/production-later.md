# Sayvors — Production-Later Items

> **Status note (2026-12-02, commit `64cfb680`).** The `t3.small` / 2 GB framing below is
> **historical** — the recorded host is now an 8 GiB EC2 (`m7i-flex.large`) and several
> “can do now” items (producer hardening, manual offset commit, outbox SKIP LOCKED, CI test
> gating, SEC-H1) have since shipped. For what is **actually still open**, use
> `readiness-report.html` (OPS-1, OPS-4/INS-5, LAUNCH-S8/S9, CVE-3/4, Phase 4 load/chaos)
> and `PRODUCTION-CHECKLIST.md`. Treat the tables here as background, not a live to-do list.

## Dec 22 note — production/server-side work deferred until infrastructure exists

Per the 2026-12-22 decision, the server-side deploy / ops items below
(`OPS-1` restore rehearsal, real `ALERT_WEBHOOK_SECRET` + synthetic alert,
`CHANNEL_ENCRYPTION_KEY` escrow, uploads backups, production host/DNS/TLS,
SHA-pinned production deploy, etc.) are **deferred until a production
deployment and online storage (S3/object storage for backups, restores and
uploads) are actually provisioned**. They cannot be executed or rehearsed
against a local-only developer machine, so keep them parked here and revisit
as one deployment block when the production server and storage are available.
The repo-side code/scripts/templates for these items are already in place.

## Dec 21 deploy hardening (DEPLOY-1..4) — server-only steps remaining

The repo-side fixes for the four-audit deployment findings are in the working
tree / local commit on 2026-12-21 (see `readiness-report.html` § Dec 21 pass and
`docs/operations/production-deploy.md`). **Nothing below is activated on a
server yet**; these steps need production host/cloud/GitHub access, not more
code:

| ID | What still needs the server / operator | Where |
|----|----------------------------------------|-------|
| DEPLOY-1-SERVER | Provision production host(s) and DNS (`api.sayvors.com`, `app.sayvors.com`, `admin.sayvors.com`) + TLS; create `.env.production` on the host from `deploy/env.production.example` with real values; configure GitHub `production` environment required reviewers; run `promote-production.yml` to get the immutable digest; deploy `docker-compose.production.yml` with `SAYVORS_API_IMAGE`; run smoke checks and one rollback drill. | `docs/operations/production-deploy.md`, `.github/workflows/promote-production.yml`, `docker-compose.production.yml`, `deploy/Caddyfile.production` |
| DEPLOY-2-SERVER | Create a private versioned `GCS_BACKUP_BUCKET` separate from docs/media; grant the VM service account `Storage Object Admin` (ADC, no JSON key) and set the bucket in `.env.production`; apply migration `20261231310200_default_backup_enabled.py` (scheduled backups now default on); confirm the first scheduled admin backup lands; run a real restore rehearsal into a scratch DB with `RESTORE_CONFIRM=drop-and-restore`; schedule `scripts/uploads_backup.py` on the host. | `scripts/db_backup.py`, `scripts/db_restore.py`, `scripts/uploads_backup.py`, `admin/backup.py` |
| DEPLOY-3-SERVER | Put a non-empty real `ALERT_WEBHOOK_SECRET` (32+ random chars) and `UVICORN_WORKERS` in the server `.env.prod` / `.env.production`; recreate api/worker/alertmanager; confirm `/tmp/am/webhook-secret` is non-empty inside Alertmanager and send a synthetic firing alert that reaches the admin bell/ops email. Compose now passes `.env.prod`/`.env.production` via `env_file` and escapes `$${UVICORN_WORKERS}`; the real value still lives only on the server. | `docker-compose.prod.yml`, `docker-compose.production.yml`, `docs/operations/alerting.md` |
| DEPLOY-4-SERVER | Store `CHANNEL_ENCRYPTION_KEY` in AWS Secrets Manager / offline vault (off-host escrow) and prove a second operator can retrieve it; verify recovery using the escrowed key against a restored DB; create off-host uploads backups (schedule `uploads_backup.py`, IAM for the `uploads/` prefix) and verify a restore; uploads volume is now mounted on the worker in both compose files. | `scripts/uploads_backup.py`, `docs/operations/production-deploy.md`, `deploy/env.production.example` |

Items **deferred for later** because they need a production VM (not your laptop, not a t3.small EC2).

**Rule:** None of these can be meaningfully tested or run on a single 2GB box running API + worker + Redis + Kafka together. Do them when you provision the production VM.

---

## Kafka — 3-broker cluster (not 1)

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| Run 3 Kafka broker containers | Each broker needs 512MB–1GB heap; a t3.small (2GB) would OOM with API+worker+Redis+caddy also running | 3 `kafka-1/2/3` services in `docker-compose.prod.yml`, each with unique `KAFKA_NODE_ID`, shared `KAFKA_CONTROLLER_QUORUM_VOTERS` |
| `KAFKA_AUTO_CREATE_TOPICS_ENABLE: "false"` | The topic provisioning code now exists (`app/modules/kafka/topics.py`, explicit partition counts) — flip it together with the 3-broker change | Set to `"false"` + provision topics with real partitions (24/12/6/6 per lane) |
| `min.insync.replicas=2` | Meaningless with 1 broker | Set when 3 brokers exist |
| Producer `acks="all"`, `enable_idempotence=True` | Code change — can do now | Also do now, safe with 1 broker |
| Consumer `enable_auto_commit=False` + manual commit | Code change — can do now | Also do now, safe with 1 broker |

## Redis — HA (6–8 GB)

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| Redis multi-AZ (ElastiCache or 2+ nodes) | Single 128MB `noeviction` box is all a t3.small can hold | ElastiCache replication group, AOF on, **6–8 GB**, memory alarm at 75% |
| `mark_redis_available()` prober | Code change — can do now | Background prober so a blip doesn't disable Redis for process lifetime |

### Redis TTL coverage — what auto-expires, what doesn't

| Use case | File | Has TTL? | Notes |
|----------|------|----------|-------|
| Auth rate limits | `auth/rate_limit.py` | ✅ Yes | `expire(key, window_seconds)` |
| Token blacklist (`bl:{jti}`) | `auth/rate_limit.py` | ✅ Yes | `setex(..., expires_in_seconds, "1")` |
| User sessions | `auth/rate_limit.py` | ✅ Yes | `setex(..., expires_in_seconds, ...)` |
| OTP codes + attempts | `email/service.py` | ✅ Yes | `setex(..., OTP_TTL_SECONDS, code)` (10 min) |
| Admin fail counter | `admin/router.py` | ✅ Yes | `expire(..., 900)` (15 min) |
| Connect tickets (`gct:{jti}`) | `channels/router.py` | ✅ Yes | `setex(..., GOOGLE_CONNECT_TICKET_TTL_SECONDS, "1")` |
| RAG cache (embeddings/chunks) | `rag/cache.py` | ✅ Yes | `ex=EMBED_CACHE_TTL` |
| Job progress | `rag/cache.py` | ✅ Yes | `ex=3600` (1 hour) |
| Profile cache | `profile/service.py` | ✅ Yes | `setex(..., ttl, ...)` |
| Billing budget mirror | `billing/budget.py` | ❌ **No TTL — on purpose** | The durable balance is `users.ai_credit_cents` + `billing_events` in Postgres. This key is only a read mirror; the 24h TTL was the original disappearing-balance bug. Deleting it does not change the true balance, and reserve/settle repair it after commit. |

**Bottom line:** Almost every Redis key has a TTL, so nothing critical is lost on Redis restart. Auth, OTP, sessions, rate limits, and connect tickets all auto-expire. The billing key is an exception by design: it is a mirror of durable Postgres state, not the state itself.

With 6–8 GB, you have plenty of headroom for: 100k+ active sessions, rate-limit windows, blacklist JTIs, OTP codes, connect tickets, and billing balances — all with TTLs keeping growth bounded.

## Postgres

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| Read replica for analytics queries | Single RDS instance | Add read replica, route analytics reads there |
| Connection pool right-sizing | Code/config change — can do now | `DB_POOL_SIZE=5`, `MAX_OVERFLOW=5`, boot-time headroom check |
| PgBouncer connection pooling | Code/config change — can do now | `DATABASE_URL` points to PgBouncer (port 6432), `DB_POOL_MODE=transaction`, PgBouncer service in docker-compose |
| DATABASE_READER_URL routing | Code change — done, env-gated | Set `DATABASE_READER_URL` to replica connection string; reads route there automatically |
| Write/read session splitting | Code change — done | `get_db()` for writes (primary), `get_db_read()` for reads (replica) |

## Object storage

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| GCS buckets for uploads | `GCS_PRIVATE_BUCKET` empty; uploads go to local Docker volume | Set `GCS_PUBLIC_BUCKET` + `GCS_PRIVATE_BUCKET` (+ `GCS_BACKUP_BUCKET`), attach a VM service account with `Storage Object Admin` |

## Compute HA

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| Second box / AZ / container platform | One t3.small runs everything; one OOM kills auth + messaging + ingestion | Second box behind LB, or ECS/Fly/Render |
| Fan the job workers out | The worker container runs one runner per lane; a second box means a second copy of each lane | `docker compose --scale worker=N` (or two hosts) — the claim is `FOR UPDATE SKIP LOCKED`, so replicas never double-claim. Each replica now names itself (`lane-host-pid`), so a heartbeat says which machine holds a job |
| Lane concurrency is per process | Decided 2026-10-22: it stays per process | Global realtime concurrency = replicas × cap. The fairness guarantee is the per-tenant in-flight cap (2 per lane, Redis, deferred not dropped) — write the arithmetic down when the fleet grows |

## Job queue at scale (added 2026-10-22)

The job system itself is built and verified (`readiness-report.html` §§5). What is left is
infrastructure and two decisions:

| Item | Kind | Status / what to do later |
|------|------|---------------------------|
| Kafka replication factor 1, single broker | Infra | 3 brokers + `min.insync.replicas=2`. The `jobs` table means a broker loss is a *delay*, not data loss — but dispatch still has one point of failure |
| `KAFKA_AUTO_CREATE_TOPICS_ENABLE: "true"` | Config | The topic provisioning code now exists (`app/modules/kafka/topics.py`, explicit partition counts), so this can be flipped to `"false"` — it is listed here because flipping it on a 1-broker cluster is best done together with the 3-broker change |
| Lane concurrency is per process | Decision | Global realtime concurrency = replicas × cap. Either write it down as intended, or move the cap to a shared counter |
| Worker id per replica | Decision | Every replica of a lane currently reports `realtime-1` in its heartbeat; make it unique so a stuck job names its holder |

## Backups & monitoring

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| RDS PITR ≥ 7 days + restore rehearsal | AWS console config | Verify PITR on; rehearse restore using `RESTORE_CONFIRM=drop-and-restore` and a scratch DB; confirm `GCS_BACKUP_BUCKET` is separate and the default-on schedule fires. |
| Grafana/CloudWatch dashboards | Need `/metrics` endpoint (just added) + Prometheus target | Hook Prometheus to `/metrics`, build dashboards |
| Off-host uploads backup + key escrow (DEPLOY-4) | Ops/secret store | Schedule `scripts/uploads_backup.py` to the private backup bucket; store `CHANNEL_ENCRYPTION_KEY` in AWS Secrets Manager / offline vault and verify recovery. |

## CI/CD

| Item | Why it can't be done now | What to do later |
|------|-------------------------|------------------|
| GitHub Actions: lint → test → build → deploy | ✅ Done — `.github/workflows/ci.yml` gates the image build (pytest + migration guard + tsc + eslint) and the deploy's `ci-gate` refuses to build until every check is green. 103 test files. The admin console is type-checked in CI; its eslint is not gated. | Remaining: widen the eslint scope (8 files of `apps/web` today) |

---

## What you CAN do today (no new infra)

| Item | Where | Notes |
|------|-------|-------|
| Job queue Phase 0: `jobs` table + migration | `docs/specs/2026-10-10-unified-job-processing-design.md` | Runs fine with existing Postgres |
| Producer hardening (`acks=all`, idempotence) | `app/modules/kafka/client.py` | Safe with 1 broker |
| Consumer manual offset commit | `app/modules/kafka/client.py` | Safe with 1 broker |
| Outbox `FOR UPDATE SKIP LOCKED` drain | `app/modules/outbox/` | Safe with 1 broker |
| DLQ + operator replay | New code | Safe with 1 broker |
| SEC-H1 SSRF fix | `meta/router.py:1507–1553` | Code only |
| CI test gating | `.github/workflows/` | Code only |
| OPS-1 backups (RDS PITR) | AWS console | Config only |
| **Blocker 06 — Backup & restore story** | Needs production VM | RDS PITR on + 7-day retention, nightly pg_dump → S3 (30-day retention), rehearse one restore into scratch DB, write runbook. See launch-readiness-report.html #06. |
