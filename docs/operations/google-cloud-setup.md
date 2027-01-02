# Sayvors on Google Cloud — what to create

Plain checklist for staging/pilot, sized so it runs without collapsing and can grow later.

## Short answer

| Need | Create | Starting size | Why |
|---|---|---|---|
| App + workers + Caddy + Redis | **Compute Engine VM** (`e2-standard-2`, Debian) | **2 vCPU / 8 GB RAM / 50 GB pd-balanced disk** | Sayvors runs long-lived background loops (`app.workers`), Caddy and Redis. **Cloud Run is not a good fit**: it is request-driven and times out long-running loops. This mirrors the current EC2 + Docker Compose setup. |
| PostgreSQL | **Cloud SQL for PostgreSQL 15** (`db-custom-2-4096`, PostgreSQL 15 + pgvector) | **2 vCPU / 4 GB RAM / 20 GB SSD**, autogrow on to 100 GB | The 1 vCPU / 0.6 GB `db-f1-micro` is too small for migrations, pgvector and concurrent API + worker pools. `DB_POOL_SIZE=5` × `MAX_OVERFLOW=5` × 2 uvicorn workers ≈ 20 connections. |
| Media + backups/documents | **Two Cloud Storage buckets**, `me-central2 (Dammam)`, Region, Standard | No capacity to pick — billed per GB used; set a **100 GB budget alert** | Buckets are not pre-provisioned. 10 GB of real data costs ~$0.30/month at $0.030/GB-month. |
| Redis | **Memorystore for Redis** `basic` 1 GB, or Redis in the VM's Docker Compose for staging | 1 GB | Auth sessions, rate limits, job admission counters. |
| Kafka | Skip for staging; **Managed Service for Apache Kafka** (smallest 1-broker) for pilot/prod | 1 broker | The API degrades gracefully when Kafka is absent (`KAFKA_BOOTSTRAP_SERVERS` unreachable); outbox rows still persist in Postgres. |
| Frontend | Keep on **Vercel** (already there) | current | Set `NEXT_PUBLIC_API_URL=https://api.<env>.sayvors.com`. |

If you truly want the smallest possible VM for a first test, `e2-small` (2 vCPU / 2 GB) works **only** if Redis and Kafka are managed outside the VM and `UVICORN_WORKERS=1`. For 2 uvicorn workers + `app.workers`, use 8 GB.

## The GCS bucket form you are looking at — exact choices

Create **two separate buckets** (never use one bucket for both public media and private backups):

1. `sayvors-staging-media` (later `sayvors-prod-media`)
2. `sayvors-staging-private` (later `sayvors-prod-private`) — admin backups, databank documents, exports

For both:
- **Name**: globally unique, no sensitive words. The `devstaging` name in your screenshot is fine only if nobody else owns it.
- **Location**: `me-central2 (Dammam)`, **Region** (matches your existing Saudi region and $0.030/GB-month).
- **Storage class**: `Standard`.
- **Hierarchical namespace**: **Enabled** is fine for new buckets; leave **Disabled** if you may need to enable object versioning later (HNS + versioning rules are stricter). Simplest: **Disabled**.
- **Prevent public access**: **ON for both buckets**, Access control = **Uniform**. Sayvors serves GCS media through its own authenticated **`/media-files`** route (no `allUsers` binding, no signed URLs, no service-account JSON key needed). This satisfies org policies like Domain Restricted Sharing and `iam.managed.disableServiceAccountKeyCreation`.
  - **Private bucket**: also turn **Object versioning = ON** and **Soft delete = 7 days**.
  - **Local testing**: grant **your own Google user email** `Storage Object Admin` on the bucket, run `gcloud auth application-default login`, and set `GCS_PUBLIC_BUCKET` (+ empty `S3_MEDIA_BUCKET`). No key file, no `GOOGLE_APPLICATION_CREDENTIALS`.

### Where the credentials come from

`app/core/storage.py` builds `google.cloud.storage.Client()` with **Application Default Credentials** — there are two ways to give it access:

**Option A — VM service account (recommended on GCE, no key file):**
1. IAM & Admin → Service Accounts → create `sayvors-app`.
2. On each bucket → Permissions → Add → `sayvors-app@<project>.iam.gserviceaccount.com` → role **Storage Object Admin**.
3. Create/Update the VM with that service account and `cloud-platform` scope:
   ```bash
   gcloud compute instances set-service-account sayvors-staging \
     --service-account=sayvors-app@<project>.iam.gserviceaccount.com \
     --scopes=https://www.googleapis.com/auth/cloud-platform
   ```
4. Set `GCS_PUBLIC_BUCKET` / `GCS_PRIVATE_BUCKET` in `.env.prod`. **Do not set `GOOGLE_APPLICATION_CREDENTIALS`** — the client uses the VM metadata identity automatically. Restart `api` + `workers`.

**Option B — JSON key (for VMs outside GCP or explicit key):**
1. Same service account + `Storage Object Admin` on both buckets.
2. Keys → Add key → **JSON** → download `sayvors-app-xxx.json`.
3. Copy to the VM as `~/sayvors/gcs-key.json`, `chmod 640` (readable by container uid 10001), and mount it on **both `api` and `workers`** in `docker-compose.prod.yml`:
   ```yaml
   - ./gcs-key.json:/run/secrets/gcs-key.json:ro
   ```
4. Set `GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/gcs-key.json` in `.env.prod` and recreate the containers.

`deploy/env.prod.example` documents these variables; `docker-compose.prod.yml` currently has no `/run/secrets` mount, so Option A avoids editing Compose entirely.

## Env vars that must match

See `deploy/env.prod.example` for the full list. The GCS-specific part:

```env
S3_MEDIA_BUCKET=                       # must be EMPTY so GCS takes effect
GCS_PUBLIC_BUCKET=sayvors-staging-media
GCS_PRIVATE_BUCKET=sayvors-staging-private
GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/gcs-key.json
DATABASE_URL=postgresql+asyncpg://postgres:<pwd>@<cloud-sql-ip>:5432/sayvors?ssl=require
REDIS_URL=redis://<redis-ip>:6379/0
KAFKA_BOOTSTRAP_SERVERS=<kafka-ip>:9092   # optional in staging
UVICORN_WORKERS=2
DB_POOL_SIZE=5
DB_POOL_MAX_OVERFLOW=5
FRONTEND_URL=https://staging.sayvors.com
```

Admin backups (`services/api/app/modules/admin/backup.py`) prefer the private bucket; media reads/writes use the public bucket. No schema migration is needed to switch storage.

## Minimal CLI equivalent (optional)

```bash
# Buckets
gcloud storage buckets create gs://sayvors-staging-media \
  --location=me-central2 --default-storage-class=STANDARD --uniform-bucket-level-access
gcloud storage buckets create gs://sayvors-staging-private \
  --location=me-central2 --default-storage-class=STANDARD --uniform-bucket-level-access
gcloud storage buckets update gs://sayvors-staging-private --public-access-prevention
gcloud storage buckets update gs://sayvors-staging-private --versioning

# VM (Docker Compose host)
gcloud compute instances create sayvors-staging \
  --machine-type=e2-standard-2 --image-family=debian-12 --image-project=debian-cloud \
  --boot-disk-size=50GB --boot-disk-type=pd-balanced

# Cloud SQL
gcloud sql instances create sayvors-staging-db \
  --database-version=POSTGRES_15 --cpu=2 --memory=4GB \
  --storage-size=20GB --storage-auto-increase --region=me-central2
gcloud sql databases create sayvors --instance=sayvors-staging-db
```

## Scaling later — no new VM needed

Compute Engine VMs scale **in place**; you do not recreate the VM or move data:

- **More CPU/RAM**: stop the VM, change the machine type within the `e2` family, start it. Same IP, same disk, same Docker Compose, ~1–2 min downtime:
  ```bash
  gcloud compute instances stop sayvors-staging
  gcloud compute instances set-machine-type sayvors-staging --machine-type=e2-standard-4
  gcloud compute instances start sayvors-staging
  ```
  Then bump `UVICORN_WORKERS=3` in `deploy/env.prod.example` / `.env` and restart the compose stack.
- **More disk**: increase the boot disk size in place (`gcloud compute disks resize ... --size=100GB`), then extend the filesystem inside the VM. Disks can grow but not shrink.
- **Cloud SQL** also scales in place (CPU/RAM with a brief restart; disk autogrows to 100 GB with no downtime). **GCS** scales automatically — nothing to resize.
- **When you would create a new VM**: switching machine *families* (e2 → n2/c3), changing OS, or horizontal scaling (2+ API VMs behind a load balancer / managed instance group). For horizontal scaling, point every VM at the same Cloud SQL + Memorystore (job claims already use `FOR UPDATE SKIP LOCKED` and leases, so multiple workers are safe) and put Caddy behind the load balancer.
## How to divide 8 GB RAM (single `e2-standard-2`, Redis inside the VM)

RAM is consumed by **concurrent activity**, not by the number of stored tenant rows. These budgets keep one 8 GB VM healthy for roughly **50–150 simultaneously active businesses**:

| Consumer | Budget | Guardrail |
|---|---:|---|
| OS + page cache | 1.0 GB | keep ≥500 MB free for disk cache |
| API `uvicorn` × 2 workers | 1.6 GB | ~0.8 GB each; `UVICORN_WORKERS=2` |
| `app.workers` (all background loops + job runners) | 1.5 GB | `WORKER_LOOPS` allowlist; bounded queue polls |
| Redis (in VM) | 0.7 GB | `maxmemory 512mb`, `maxmemory-policy allkeys-lru` |
| Caddy | 0.1 GB | — |
| PDF / media / Google import spikes | 2.0 GB | bounded concurrent publish/import workers |
| Headroom | 1.1 GB | alert at 75% used |
| **Total** | **8.0 GB** | |

At **1,000 businesses**, that VM is only safe if most are dormant. 1,000 idle tenants cost a few MB of DB rows + ~1–2 MB of Redis sessions; ~50 *concurrently active* tenants at ~100–120 MB each already fills the app budget. With 1,000 active tenants polling Google/Meta, drafting replies and generating monthly PDFs, **one 8 GB VM with in-VM Redis is not enough** — move to 2–4 × `e2-standard-4` (16 GB each) behind a load balancer, external Memorystore Redis, Cloud SQL `db-custom-4-16384`, and managed Kafka. Scaling by tenant count should be driven by active concurrency and memory/CPU alerts, not a fixed MB-per-business number.

## Rough monthly estimate — 1 × `e2-standard-2` (on-demand, me-central2)

Approximate, billed by the hour (~730 h/month); committed-use discounts can cut 20–37% once steady.

| Item | Monthly |
|---|---:|
| `e2-standard-2` VM (2 vCPU / 8 GB) | ~$50–55 |
| 50 GB `pd-balanced` boot disk | ~$5 |
| Cloud SQL `db-custom-2-4096` (2 vCPU / 4 GB) + 20 GB SSD | ~$105–120 |
| Redis **in the VM** (staging shortcut) | $0 |
| *or* Memorystore `basic` 1 GB | *~$35* |
| Cloud Storage (10–100 GB actually stored @ $0.030/GB) | ~$0.30–3 |
| Internet egress (small pilot) | ~$5–15 |
| **Total minimal (Redis in VM)** | **~$165–195/mo** |
| **Total with managed Redis** | **~$200–230/mo** |

Cheaper first test: `db-custom-1-3840` (1 vCPU / 3.75 GB) instead of 2/4 saves ~$50/mo → **~$115–145/mo**. Do **not** use `db-f1-micro` (0.6 GB) — it cannot handle migrations + pgvector comfortably.

## Moving to `e2-standard-4` (cutover expectations)

If storage, Postgres and Redis are **external** (Cloud SQL + Memorystore + GCS), cutting over is just infrastructure config — no DB migration and no file copy:

1. Create the `e2-standard-4` VM with the same Docker Compose image and `.env` (same `DATABASE_URL`, `REDIS_URL`, `GCS_*`, `GOOGLE_APPLICATION_CREDENTIALS`). Bump `UVICORN_WORKERS=3`.
2. Point `https://api.<env>.sayvors.com` (DNS or load balancer backend) at the new VM.
3. `NEXT_PUBLIC_API_URL` is read at **frontend build time** — if the API hostname changes, redeploy the Vercel frontend with the new URL. If the hostname stays the same (DNS/LB swap), no frontend redeploy is needed.

**Downtime reality:**
- In-place resize (`stop` → `set-machine-type` → `start`): **~1–2 minutes**, not 1–3 seconds.
- New VM + load-balancer backend swap: **a few seconds** of dropped/retried in-flight requests; DNS-only cutover depends on TTL (set TTL 60 s beforehand → ~1–5 min for everyone).
- Sessions and cookies stay valid because auth state lives in Cloud SQL + Memorystore; an open browser tab may need **one refresh** to pick up the new endpoint. If Redis is still inside the old VM, all sessions/CSRF tokens reset and every user must sign in again — move Redis to Memorystore first.

During any overlap, run background workers (`RUN_BACKGROUND_WORKERS=true`) on **one** VM only, then stop the old VM once traffic has drained.

## Two `e2-standard-2` VMs + load balancer — the minimum setup

Two VMs is the **minimum** for horizontal scaling (not the maximum). Only one thing is a hard requirement beyond the single-VM setup:

1. **Move Redis out of the VM to Memorystore (1 GB).** If Redis runs inside VM #1's Docker Compose, sessions, CSRF tokens, rate limits and job admission counters split between the two VMs and users get random logouts / 403s. Both VMs must share the same Redis URL.
2. **Share Cloud SQL and GCS** (already external): same `DATABASE_URL`, same two bucket names, same service account JSON on both VMs.
3. **Identical VM image** with the Docker Compose stack and `.env` (no VM-local state). Add both VMs to a **Managed Instance Group (size 2)** with a `/health` check.
4. **HTTP(S) Load Balancer** with a managed SSL certificate: terminate TLS at the LB and forward HTTP to port 8000 on the VMs. Caddy can be removed on the backend or kept as a plain proxy without its own TLS.
5. **Kafka is optional in staging** (the app degrades gracefully when unreachable); if used, both VMs must point at the same managed Kafka broker.
6. `app.workers` can run on **both** VMs: job claims use `FOR UPDATE SKIP LOCKED` and leases, so no job runs twice.

Budget Roughly: 2 × `e2-standard-2` (~$97/mo) + LB (~$18/mo) + Memorystore 1 GB (~$35/mo) + Cloud SQL `db-custom-2-4096` (~$100/mo) ≈ **$250/mo**, plus GCS usage/egress. To scale further, raise the MIG size to 3–5+; watch DB connections (~20–30 per VM), adding PgBouncer and a read replica at 4+ VMs.

**Admin backups:** `app/modules/admin/backup.py` now supports **both S3 and GCS**. With no S3 bucket set and `GCS_PRIVATE_BUCKET` configured, backups upload `pg_dump` gzip files to `gs://<GCS_PRIVATE_BUCKET>/backups/...`, list object versions, delete versions, and generate short-lived download URLs — using Application Default Credentials (no service-account JSON key). GCS media (`GCS_PUBLIC_BUCKET`) is served via `/media-files` from the same ADC identity.

- Same credentials/keys **can** be reused for production, but use **separate buckets, separate DB instance, and separate VM** — never point production at the staging bucket or database.
