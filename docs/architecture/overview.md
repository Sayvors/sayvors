# System Architecture Overview

> **Status note (2026-12-02, commit `64cfb680`).** Current-state overview. Stack and
> topology below were reconciled against `services/api/pyproject.toml`,
> `apps/*/package.json`, and `docker-compose.prod.yml`. Authoritative readiness/status:
> `readiness-report.html`. Deployment reality: API + worker + Redis + Kafka + Caddy on one
> EC2 host, PostgreSQL on AWS RDS, both Next.js frontends on Vercel.

## High-Level Components

```
┌─────────────────────────────────────────────────────────────────────────────┐
                              SAYVORS PLATFORM                                  
└─────────────────────────────────────────────────────────────────────────────┘

┌──────────────┐    ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
│   Web App    │    │  Admin App   │    │  Landing     │    │   Mobile     │
│  (Next.js)   │    │  (Next.js)   │    │  (Static)    │    │  (Future)    │
└──────┬───────┘    └──────┬───────┘    └──────┬───────┘    └──────┬───────┘
       │                   │                   │                   │
       └───────────────────┼───────────────────┼───────────────────┘
                           │                   │
                           ▼                   ▼
              ┌────────────────────────────────────────────────┐
              │              API GATEWAY (nginx)                │
              │         TLS Termination, CORS, Rate Limit      │
              └────────────────────┬───────────────────────────┘
                                   │
                                   ▼
              ┌────────────────────────────────────────────────┐
              │            SAYVORS API (FastAPI)                │
              │  ┌──────────────────────────────────────────┐   │
              │  │              MODULES                      │   │
              │  │  auth  locations  posts  analytics       │   │
              │  │  channels  llm  profile                 │   │
              │  │  tts  stt  rag  email  kafka  redis      │   │
              │  │  outbox  webhooks                         │   │
              │  └──────────────────────────────────────────┘   │
              └────────┬────────────────────┬──────────────────┘
                       │                    │
        ┌──────────────┼──────────────┐     │     ┌─────────────────┐
        ▼              ▼              ▼     ▼     ▼                 ▼
┌──────────────┐ ┌───────────┐ ┌──────────┐ ┌────────┐ ┌─────────────────────┐
│ PostgreSQL   │ │  Redis    │ │  Kafka   │ │ S3/    │ │  EXTERNAL APIs      │
│ (Primary DB) │ │ (Cache,   │ │ (Events, │ │ Local  │ │  Google Business    │
│              │ │  Sessions,│ │  Async)  │ │ Files  │ │  Profile API        │
│              │ │  Rate Lim)│ │          │ │        │ │  EmbedSocial        │
└──────────────┘ └───────────┘ └──────────┘ └────────┘ │  LLM Providers      │
                                                      │  (Groq, OpenAI,     │
                                                      │   Gemini, etc.)     │
                                                      │  Resend (Email)     │
                                                      └─────────────────────┘
```

## Service Boundaries

| Service | Responsibility | Technology |
|---------|---------------|------------|
| **API** | Core business logic, REST API, auth | FastAPI, Python ≥3.11 |
| **Worker** | Background loops + job lanes (`python -m app.workers`) | Python ≥3.11 (same image as API) |
| **Web App** | Customer dashboard | Next.js 16, React 19, TypeScript |
| **Admin App** | Internal operator console | Next.js 16, React 19, TypeScript (built) |
| **PostgreSQL** | Persistent storage | PostgreSQL on AWS RDS, asyncpg |
| **Redis** | Rate limits, sessions, JWT blacklist, OTPs, pub/sub | Redis 7 |
| **Kafka** | Event streaming, async dispatch | Apache Kafka 3.8 |

## Data Flow

### Request Flow (Synchronous)

```
Client → nginx → FastAPI → PostgreSQL
                ↓
           Redis (cache/rate limit)
                ↓
           Response → Client
```

### Async Flow (Event-Driven)

```
API Request → PostgreSQL (transaction) → Outbox Table
                                    ↓
                              Outbox Worker (polling)
                                    ↓
                              Kafka Topics
                                    ↓
                    ┌───────────────┼───────────────┐
                    ▼               ▼               ▼
             Analytics         Notifications    External Sync
             Consumer          (Email, Push)    (Google, etc.)
```

## Module Architecture (FastAPI)

### Module Structure
```
services/api/app/modules/
├── auth/           # Authentication, sessions, passwords
├── locations/      # Business locations (native Google)
├── posts/          # Google Business posts (create, schedule, publish)
├── analytics/      # Reviews, insights, intelligence, benchmarks
├── channels/       # Multi-platform channels (Google, FB, Insta, etc.)
├── llm/            # LLM conversations, chat, streaming
├── profile/        # User profile, databanks, settings
├── tts/            # Text-to-speech
├── stt/            # Speech-to-text
├── rag/            # Retrieval-Augmented Generation
├── email/          # OTP emails via Resend
├── kafka/          # Kafka producer/client
├── redis/          # Redis client, caching
├── outbox/         # Transactional outbox pattern
└── webhooks/       # Incoming webhook handlers (in channels/)
```

### Module Pattern
Each module follows:
```
module/
├── __init__.py
├── router.py       # FastAPI routes (thin)
├── service.py      # Business logic
├── models.py       # SQLAlchemy models
├── schemas.py      # Pydantic schemas
└── worker.py       # Background workers (if needed)
```

## Key Design Patterns

### 1. Transactional Outbox
```python
# In service: write to DB + outbox in same transaction
async def create_post(db, user_id, data):
    post = Post(...)
    db.add(post)
    await db.flush()
    
    await enqueue_event("post.created", {"post_id": post.id}, "post-events")
    await db.commit()
```

### 2. Background Workers (Async)
```python
# Lifespan starts workers
async def run_analytics_consumer():
    consumer = AIOKafkaConsumer("review-events", ...)
    async for msg in consumer:
        await process_review_event(msg.value)
```

### 3. External API Clients
```python
# Each integration has a client class
class GoogleReviewsClient:
    async def list_locations(self, account_id): ...
    async def reply_to_review(self, review_id, text): ...
```

### 4. Encrypted Token Storage
```python
# Channel tokens encrypted at rest
access_token = Column(Text, nullable=False)  # Actually encrypted via property
```

## Authentication Flow

```
Login → JWT (12h) + Refresh Cookie (12h) + CSRF Cookie
         │
         ├─ Access Token → Authorization header
         ├─ Refresh Token → HttpOnly cookie (auto-sent)
         └─ CSRF Token → Readable cookie + X-CSRF-Token header
```

## Multi-Tenancy (Current State)

**Multi-tenant with per-tenant RBAC.** Every request resolves a `TenantContext` from the
DB and enforces role/channel permissions (`require_perm`, `team/context.py`); suspension is
enforced in `get_current_user`. Resources are scoped to the tenant (`user_id`/`tenant_id`),
with channel-level roles and a separate admin/operator surface. Demo mode overrides affect
analytics display only. See `docs/security/authorization.md`.

## Scaling Characteristics

| Component | Current | Bottleneck / note |
|-----------|---------|-------------------|
| API | 1+ replicas; `RUN_BACKGROUND_WORKERS=false` on API, dedicated worker for loops | CPU on LLM calls |
| PostgreSQL | Primary on RDS; reader engine present (`get_db_read`) | Connections; replica wiring is infra-gated |
| Redis | Single 7.x instance (auth infra, fail-closed) | Memory; HA/AOF is open infra |
| Kafka | Single broker, RF=1 | Partition count; HA is open infra |
| Workers | Split process; lanes claim with `FOR UPDATE SKIP LOCKED` | Per-process lane concurrency; scales with replicas |

> Infra ceilings (single host, single broker, Redis sizing/HA, no rehearsed DR) are the
> open items in `readiness-report.html` — not code gaps.

## Observability (Current)

| Signal | Implementation |
|--------|----------------|
| Logs | Structured JSON to stdout with request_id / tenant_id |
| Metrics | Prometheus `/metrics` on the API; scrape config + alert rules in `deploy/` |
| Traces | None (OpenTelemetry not added) |
| Health | `/health`, `/readyz` (probes DB/Redis/Kafka), container HEALTHCHECKs |
| Errors | GlitchTip/Sentry (if DSN configured) |

## Deployment (Current)

- **Local**: Docker Compose (API, Postgres, Redis, Kafka in KRaft mode, PgBouncer sidecar)
- **Staging**: single EC2 host running `docker-compose.prod.yml` (API + worker + Redis + Kafka + Caddy ingress), frontends on Vercel; manual SSH deploy of mutable `:staging` images. `deploy/Caddyfile` serves `api.staging.sayvors.com`.
- **Production**: promotion path not defined yet (no production compose/Caddyfile, no digest-pinned rollout). See OPS-4 in `readiness-report.html`.
- **CI/CD**: GitHub Actions — `ci.yml` (pytest on real Postgres+Redis, migration guard, tsc, ESLint) and `deploy-staging.yml` (CI gate → GHCR image build; deploy is operator-driven).

## Technical Debt / Known Gaps

1. **No metrics/tracing** - Cannot debug performance
2. **Workers in-process** - Cannot scale independently
3. **Single Kafka broker** - No HA
4. **No DB read replicas** - All queries on primary
5. **No CDN for assets** - Direct serving
6. **No API versioning strategy** - v1 only
7. **No integration tests** - Only unit tests
8. **No load testing** - Unknown capacity