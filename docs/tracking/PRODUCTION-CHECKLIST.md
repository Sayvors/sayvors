# Sayvors — Production Deployment Checklist

> **Status note (2026-12-02, commit `64cfb680`).** This is a deployment gate checklist, not
> a status ledger. Authoritative current status is `readiness-report.html`. Recorded
> topology today: one EC2 host (API + worker + Redis + Kafka + Caddy) + RDS PostgreSQL +
> Vercel frontends; **OPS-1** (rehearsed restore) and **OPS-4/INS-5** (SHA-pinned deploys,
> verified sizing, DR) plus **LAUNCH-S8/S9** (Redis/Kafka hardening) and **CVE-3/4** remain
> open. Verify each row against the live environment before launch; do not assume a box is
> configured from this document alone.
>
> **2026-12-21 deploy hardening (DEPLOY-1..4):** repo-side production path,
> backup/restore hardening, Alertmanager env passing, uploads-worker mount and
> uploads backup script now exist (see `docs/operations/production-deploy.md`).
> Server-only actions still open: provision prod hosts/DNS + `.env.production`;
> configure GitHub `production` protection and run `promote-production.yml`;
> create separate `S3_BACKUP_BUCKET` + IAM and apply migration
> `20261231310200_default_backup_enabled.py`; set real `ALERT_WEBHOOK_SECRET`
> and verify a firing alert; escrow `CHANNEL_ENCRYPTION_KEY` off-host and
> schedule `scripts/uploads_backup.py`. Full list in
> `docs/tracking/production-later.md` § Dec 21 deploy hardening.

1M-user production readiness checklist. Review every item before pointing a
production domain at the API. Items marked **[Cookie]** are G2/G1 security
controls; breaking them reintroduces the vulnerabilities we just fixed.

---

## 1. TLS / HTTPS (Mandatory)

| # | Check | Notes |
|---|-------|-------|
| T-1 | **Edge terminates HTTPS** (Caddy, ALB, Cloudflare, etc.) | API must never serve plain HTTP in production |
| T-2 | **API and frontend both on HTTPS** | Browsers refuse `Secure` cookies over HTTP |
| T-3 | **HTTP → HTTPS redirect** | Catch any plain-HTTP requests at the edge |
| T-4 | **HSTS header** (`Strict-Transport-Security: max-age=63072000; includeSubDomains; preload`) | Tells browsers to always use HTTPS |
| T-5 | **TLS 1.2+ only** | Disable TLS 1.0/1.1 at the edge |
| T-6 | **Valid cert from public CA** | Let's Encrypt, ACM, or your org's CA — no self-signed in prod |

**Config impact:** `COOKIE_SECURE=True` (your current default) — browsers only send cookies over HTTPS. Do NOT set this to `False` in production.

---

## 2. Cookie Security (G2 / G1 controls)

| # | Check | Notes |
|---|-------|-------|
| C-1 | **`COOKIE_SECURE=True`** | Cookies marked `Secure` — HTTPS only |
| C-2 | **`COOKIE_SAMESITE` correct** | `"none"` if API + frontend on **different** domains; `"lax"` if same domain |
| C-3 | **`COOKIE_DOMAIN` set** if split-domain | e.g. `.sayvors.com` so `app.sayvors.com` and `api.sayvors.com` share cookies |
| C-4 | **Access token cookie** (`ACCESS_COOKIE_NAME`) | httpOnly, Secure, 12 h TTL |
| C-5 | **Refresh token cookie** (`REFRESH_COOKIE_NAME`) | httpOnly, Secure, 12 h TTL (rotated on refresh) |
| C-6 | **CSRF cookie** (`CSRF_COOKIE_NAME`) | httponly=False (JS reads it for X-CSRF-Token), Secure, SameSite=lax/none |
| C-7 | **Access token NOT in JSON body** | G2 — any endpoint returning `access_token` in JSON reintroduces XSS token theft |

**Cookie behavior:**
- Browser sends httpOnly cookies automatically with `credentials: "include"` — no JS access needed
- Frontend `apiFetch` already uses `credentials: "include"` — verify this stays intact
- WebSocket inbox reads the access token from cookies (same-origin)

---

## 3. Auth & Session Security (G1)

| # | Check | Notes |
|---|-------|-------|
| A-1 | **`JWT_SECRET` is strong and unique** | `python -c "import secrets; print(secrets.token_urlsafe(64))"` — never the default |
| A-2 | **Fail-fast on default JWT secret** | `config.py` already exits if `change-me-in-production` — keep it |
| A-3 | **Token blacklist checked in `get_current_user`** | G1 — `is_token_blacklisted()` called on every authenticated request |
| A-4 | **Token version check** | `payload.get("ver") != user.token_version` revokes on password change / logout-all |
| A-5 | **Redis fail-closed** | `AUTH_RATE_LIMIT_FAIL_CLOSED=True` — Redis down = auth denied (not bypassed) |
| A-6 | **Refresh token rotation + reuse detection** | Already implemented — reuse kills all sessions for the user |
| A-7 | **Logout blacklists access token JTI** | G1 — stolen access tokens die at logout |

---

## 4. Infrastructure (from production-later.md)

| # | Check | Notes |
|---|-------|-------|
| I-1 | **Kafka: 3-broker cluster** | Single broker = SPOF; KRaft quorum of 3 |
| I-2 | **`KAFKA_AUTO_CREATE_TOPICS_ENABLE=false`** | Prevents 1-partition topics; provision explicitly (24/12/6/6 per lane) |
| I-3 | **Redis: 1–2 GB, AOF on → multi-AZ** | Auth infrastructure — memory alarm at 75%, `noeviction` policy. Code side done; deployment steps tracked in §8 |
| I-4 | **Postgres read replica** | Offload analytics queries; binding constraint is connection pool |
| I-5 | **PgBouncer connection pooling** | `DATABASE_URL` → PgBouncer port 6432, `DB_POOL_MODE=transaction`, prevents connection exhaustion |
| I-6 | **DB pool right-sized** | `DB_POOL_SIZE=5`, `MAX_OVERFLOW=5` per process; boot-time headroom check |
| I-7 | **Write/read session splitting** | `get_db()` for writes (primary), `get_db_read()` for reads (replica) |
| I-8 | **S3 buckets configured** | `S3_DOCS_BUCKET` + `S3_MEDIA_BUCKET` — customer uploads never on local volume |
| I-9 | **Second box / AZ / container platform** | One OOM kill shouldn't take auth + messaging + ingestion down together |
| I-10 | **RDS PITR ≥ 7 days + restore rehearsed** | Backups tested — two migration incidents already happened |
| I-11 | **CI/CD pipeline** | GitHub Actions: lint → test → build → deploy; 82 backend tests must run before image builds |
| I-12 | **Monitoring** | Sentry (errors) + Prometheus/Grafana (metrics) scraping `/metrics` + `/readyz` |

---

## 5. Security Headers (frontend)

| # | Check | Notes |
|---|-------|-------|
| H-1 | **CSP nonce-based** (no `unsafe-inline` scripts) | G2 — XSS can't run unrestrained |
| H-2 | **`frame-ancestors 'none'`** | Clickjacking protection |
| H-3 | **`X-Content-Type-Options: nosniff`** | MIME sniffing prevention |
| H-4 | **`X-Frame-Options: DENY`** | Clickjacking |
| H-5 | **`referrer-policy: strict-origin-when-cross-origin`** | Limit referrer data |

Your `next.config.ts` already sets COOP/COEP/CSP headers — verify they're production-grade.

---

## 6. Pre-launch validation

| # | Check | How to verify |
|---|-------|---------------|
| V-1 | **Login sets httpOnly cookies** | DevTools → Application → Cookies: `access_token`, `refresh_token` both marked Secure + HttpOnly |
| V-2 | **No `access_token` in JSON response** | Login response body should NOT contain `access_token` |
| V-3 | **Cookie sent on cross-origin API call** | `apiFetch` with `credentials: "include"` — check Network tab for `Cookie` header |
| V-4 | **WebSocket connects via cookie** | Inbox WS works without `?token=` in URL |
| V-5 | **Logout clears cookies** | DevTools → cookies gone after logout |
| V-6 | **HTTP request is redirected to HTTPS** | `http://` → `https://` at the edge |
| V-7 | **Rate limiting fails closed** | Stop Redis → login should be denied (not allowed) |

## 7. Job system — Phase 4 (load / chaos / multi-replica)

| # | Check | Notes |
|---|-------|-------|
| J-1 | **k6 load test at 10x current peak** | Run before and after lanes land. Scripted peak-hour profile. Free (open source). |
| J-2 | **Chaos test** | Kill a worker mid-job; verify lease reclaim + no duplicate external calls. |
| J-3 | **Multi-replica scaling test** | 2+ API replicas + 2+ workers; verify no double-processing. |
| J-4 | **Single Kafka broker → HA** | 3-broker KRaft cluster or accept single-broker risk with documented RTO. |
| J-5 | **Single box → managed container platform** | ECS/Fly/Render to retire hand-SSH deploys. |
| J-6 | **SHA-pinned deploy images** | Pin to digest, not mutable `:staging` tags. |
| J-7 | **Production host in Caddy** | Stand up prod host + secrets + startup validator (redirect URIs, CORS). |
| J-8 | **Uptime monitor on /readyz** | External: UptimeRobot / Better Stack. |
| J-9 | **Prometheus scrape /metrics** | Scrape config in `deploy/prometheus.yml` (already added). |
| J-10 | **Redis memory alarm** | Alert on `sayvors_redis_memory_utilization_ratio > 0.75` (metric exported by `/metrics`); keep `noeviction`. See §8. |

---

## 8. Redis reliability (auth infrastructure)

Redis holds rate limits, the JWT blacklist, sessions and OTPs, and the auth path
fails closed — a Redis outage locks every tenant out. Keep `noeviction`:
once sizing and alarms are real, evicting an OTP or blacklist key is worse than
erroring.

| # | Check | Type | Status |
|---|-------|------|--------|
| R-1 | **Re-arm prober runs in the API process** | Code | ✅ Done — `run_redis_rearmer()` is started in the API lifespan and cancelled on shutdown (the worker already ran it). `get_redis()` also re-probes after `REDIS_REPROBE_COOLDOWN_SECONDS = 5s`. |
| R-2 | **Redis health + memory on `/metrics`** | Code | ✅ Done — `sayvors_redis_available`, `sayvors_redis_used_memory_bytes`, `sayvors_redis_maxmemory_bytes`, `sayvors_redis_memory_utilization_ratio`; the scrape stays 200 with `available 0` when Redis is down (`tests/test_metrics_redis.py`). |
| R-3 | **AOF enabled** | Infra | ⬜ Open — `--appendonly yes` plus a persistent volume in `docker-compose.prod.yml`; automatic on ElastiCache. |
| R-4 | **Raise `maxmemory` to 1–2 GB** | Infra | ⬜ Open — compose flag / ElastiCache parameter group. |
| R-5 | **Alarm at 75% of `maxmemory`** | Infra | ⬜ Open — Prometheus/Grafana (or CloudWatch) rule on `sayvors_redis_memory_utilization_ratio > 0.75`. The metric already exists. |
| R-6 | **Multi-AZ (ElastiCache replication group)** | Infra | ⬜ Open — automatic failover when spend allows. |
| R-7 | **Blacklist fail-closed policy** | Code decision | ⏸ Hold — keep `AUTH_RATE_LIMIT_FAIL_CLOSED=true` once HA exists; fail-open with alerting is defensible before that. No change made. |

**Smoke tests after each change**

- Stop Redis → `/readyz` reports 503, `/metrics` shows `sayvors_redis_available 0`, login is denied (fail-closed), and the API recovers within one prober interval of Redis returning — without a restart.
- `redis-cli config get appendonly` → `yes`; `redis-cli info memory` → `maxmemory` matches the plan and `maxmemory_policy:noeviction`.
- Scrape the rule: `sayvors_redis_memory_utilization_ratio` crosses 0.75 in a staging load test and the alert fires once.

---

## 9. Cloud portability (AWS staging → Google Cloud)

The runtime is URL-configured and the image is plain Docker, so the move is a
deployment project, not a rewrite. Two code items must land before the switch;
everything else is config or docs.

| # | Check | Type | Status |
|---|-------|------|--------|
| G-1 | **Backup scripts off S3-only** | Code | ⬜ Open — `scripts/db_backup.py` / `db_restore.py` import `boto3` and require `S3_DOCS_BUCKET`; on GCP the nightly backup silently stops. Add a GCS backend (`google-cloud-storage` is already a dependency) or a pluggable uploader. |
| G-2 | **Remove the duplicate S3 adapter** | Code | ⬜ Open — `integrations/storage/s3.py` (repo root) and `services/api/integrations/storage/s3.py` both exist and differ by ~540 lines; the effective adapter depends on the launch directory. Keep the `services/api/` one. |
| G-3 | **GCS storage config** | Config | ✅ Supported — `GCS_PUBLIC_BUCKET` / `GCS_PRIVATE_BUCKET` + `GOOGLE_APPLICATION_CREDENTIALS`; clear the `S3_*` vars so GCS wins. No code change. |
| G-4 | **Cloud SQL for PostgreSQL** | Infra | ⬜ Open — enable `pgvector`, confirm the tier's `max_connections` before reusing `DB_POOL_SIZE`, point `DATABASE_URL` at the instance (Cloud SQL connector or TLS). |
| G-5 | **Memorystore for Redis** | Infra | ⬜ Open — set `maxmemory-policy=noeviction`, size 1–2 GB, point `REDIS_URL` at it. No `CONFIG SET` at runtime. |
| G-6 | **Kafka** | Infra | ⬜ Open — Cloud Run cannot host the compose sidecars; a lift-and-shift Compute Engine VM keeps the current topology, otherwise use a managed Kafka and set `KAFKA_BOOTSTRAP_SERVERS`. |
| G-7 | **Compute target** | Infra | ⬜ Open — Compute Engine VM (day one, same compose file) or Cloud Run + managed Redis/Kafka. The web app's `standalone` build already runs as a container. |
| G-8 | **Registry** | Infra | ⬜ Optional — GHCR still works; private pulls from Cloud Run need credentials. Artifact Registry removes that. |
| G-9 | **Secrets + observability** | Infra | ⬜ Open — Secret Manager → env/file; Cloud Monitoring/Logging scrape `/metrics` (Prometheus config already exists); Cloud Audit Logs replace CloudTrail. |
| G-10 | **Docs rewrite** | Docs | ⬜ Open — `docs/security/infrastructure.md` (Secrets Manager, External Secrets `aws-secretsmanager`, CloudTrail, CloudWatch, KMS), `data-protection.md`, `incident-response.md`, `docs/database/migration-safety.md` and the two 2026-10-10 design specs still name AWS. |

**Smoke tests after the move**

- Upload a media file and a databank doc → both land in the GCS buckets (public URL fetchable, private object not public).
- Run `python scripts/db_backup.py` against the new bucket and restore it into a scratch DB.
- `/readyz` green; `/metrics` shows `sayvors_redis_available 1`; login + refresh work (Redis-backed sessions).
- `docker compose -f docker-compose.prod.yml up -d` is unchanged on a Compute Engine VM (only `.env.prod` differs).

---

```
# Security
JWT_SECRET=<strong-random-64-chars>
COOKIE_SECURE=true
COOKIE_SAMESITE=none          # or "lax" if same domain
COOKIE_DOMAIN=.sayvors.com    # only if split-domain
ACCESS_COOKIE_NAME=access_token
ACCESS_COOKIE_MAX_AGE=900
REFRESH_COOKIE_NAME=refresh_token
REFRESH_COOKIE_MAX_AGE=604800
CSRF_COOKIE_NAME=csrf_token

# Auth
AUTH_RATE_LIMIT_FAIL_CLOSED=true

# Database
DATABASE_URL=postgresql+asyncpg://...?ssl=require
DATABASE_READER_URL=postgresql+asyncpg://replica-host:5432/sayvors   # optional; empty = reads hit primary
DB_POOL_MODE=transaction          # session | transaction — for PgBouncer pooling
DB_POOL_SIZE=5
DB_POOL_MAX_OVERFLOW=5
DB_POOL_TIMEOUT_SECONDS=30

# Redis (auth infrastructure)
REDIS_URL=rediss://<elasticache-endpoint>:6379/0   # rediss = TLS to Redis

# Kafka
KAFKA_BOOTSTRAP_SERVERS=<broker1:9092,broker2:9092,broker3:9092>
KAFKA_AUTO_CREATE_TOPICS_ENABLE=false

# S3
S3_DOCS_BUCKET=sayvors-docs-prod
S3_MEDIA_BUCKET=sayvors-media-prod

# Observability
GLITCHTIP_DSN=<your-sentry-dsn>
ENVIRONMENT=production
```

---

**Bottom line:** HTTPS + Secure/httpOnly cookies + G1 token revocation + G2 no-token-in-body = a production-grade auth foundation for 1M users. Everything else (Kafka HA, Redis HA, Postgres replica, S3, backups, monitoring) scales on top of it.
