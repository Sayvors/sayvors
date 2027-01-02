# Production deployment runbook

This is the repo-side production path added for DEPLOY-1. It promotes an
already-built, CI-verified image by immutable digest and deploys the same
Compose stack as staging with production config. No step here was executed
against a production host yet — the live infra steps remain operator work and
are also tracked in `docs/tracking/production-later.md`.

## 1. One-time operator prerequisites

Do these before the first production deploy:

1. **Hosts + DNS**: provision the production host(s), point `api.sayvors.com`
   at the API/Caddy host and `app.sayvors.com` / `admin.sayvors.com` at the
   frontends; open only 80/443 publicly. Confirm HTTPS certificates resolve.
2. **Environment file**: copy `deploy/env.production.example` to
   `.env.production` on the production host (mode `600`) and replace every
   `CHANGE_ME`. It supplies production hosts, `ADMIN_CONSOLE_URL`, admin CORS,
   `TRUSTED_PROXIES`, `DB_MAX_CONNECTIONS`, `GCS_BACKUP_BUCKET`, alerting and
   pub/sub values that the staging template was missing.
3. **Secrets escrow (DEPLOY-4)**: store `CHANNEL_ENCRYPTION_KEY`,
   `JWT_SECRET`, `EMAIL_UNSUBSCRIBE_SECRET`, `DATABASE_URL` and provider keys
   in AWS Secrets Manager (or an offline vault/password manager) before first
   boot. The repo does not contain escrow credentials; the operator must create
   the secret entry and verify it can be retrieved by a second admin.
4. **Buckets + IAM (DEPLOY-2/4)**: create distinct private GCS buckets —
   media, private docs and private **backups** (`GCS_BACKUP_BUCKET`).
   Enable versioning and public access prevention on the backup bucket; grant
   the VM's attached service account **Storage Object Admin** on the buckets
   (Application Default Credentials — no JSON key). Keep backup access separate
   from media permissions.
5. **GitHub Environment**: create the `production` environment in GitHub with
   required reviewers (and any branch/tag restrictions) so
   `.github/workflows/promote-production.yml` needs manual approval.
6. **Migrations**: `api` runs `alembic upgrade head` on boot. Apply the
   pending migration chain (including `20261231310200_default_backup_enabled.py`)
   with the normal deploy; confirm `alembic current` reports the single head.
7. **Alerts (DEPLOY-3)**: set a non-empty `ALERT_WEBHOOK_SECRET` (32+ random
   chars) and `OPS_ALERT_EMAIL` in `.env.production`. Both the API and the
   Alertmanager service now load `.env.production` via `env_file` so they see
   the same secret.

## 2. Promote an image (GitHub Actions)

1. Find the full 40-char commit SHA already built and tested on staging.
2. Run **Actions → Promote production image → Run workflow**, entering that SHA.
   Approve the `production` environment deployment when prompted.
3. The workflow checks that `test-backend`, `lint-frontend` and `check-admin`
   passed on that commit, resolves the SHA tag to its `sha256:...` digest, and
   adds immutable `:production-<sha>` (plus `:production`) tags via
   `docker buildx imagetools create` — no rebuild.
4. Copy the **Immutable deploy ref** from the workflow summary, e.g.
   `ghcr.io/sayvors/sayvors-api@sha256:<64 hex>`.

## 3. Deploy on the production host

Set `SAYVORS_API_IMAGE` in `.env.production` (or export it in the shell) to the
immutable digest ref from the promotion summary. The Compose file fails fast if
this variable is missing or if empty values remain.

```bash
cd /opt/sayvors   # or your checkout path on the production host
docker compose --env-file .env.production -f docker-compose.production.yml pull
docker compose --env-file .env.production -f docker-compose.production.yml up -d --remove-orphans
docker compose --env-file .env.production -f docker-compose.production.yml ps
docker compose --env-file .env.production -f docker-compose.production.yml logs --tail=80 api
```

The `api` command executes `alembic upgrade head` before starting uvicorn; the
worker waits for the api healthcheck. Verify after deploy:

```bash
curl -fsS https://api.sayvors.com/readyz
docker compose --env-file .env.production -f docker-compose.production.yml \
  exec -T api alembic current   # expect single head (20261231310200 at time of writing)

# Internal metrics (Caddy blocks this on the public edge)
docker compose --env-file .env.production -f docker-compose.production.yml \
  exec -T api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/metrics').read(200).decode())"

# Alerting path: API and Alertmanager must share the same non-empty secret
docker compose --env-file .env.production -f docker-compose.production.yml \
  exec -T alertmanager sh -c 'test -s /tmp/am/webhook-secret && echo secret-present || echo secret-empty'
```

Also check the admin console login, one full tenant sign-in, MCP metadata
discovery (`https://api.sayvors.com/.well-known/oauth-protected-resource`), and
an end-to-end synthetic Alertmanager alert delivered to the admin bell.

## 4. Backups and uploads

- Scheduled DB backups are now enabled by default (`admin_backup_config.enabled`
  default `TRUE` plus migration `20261231310200`). Confirm a scheduled run
  appears in Admin → Backups after the first interval.
- Manual backup from the repo checkout on the production host (root
  `scripts/db_backup.py` needs `DATABASE_URL` and `GCS_BACKUP_BUCKET` in its
  environment; the admin console runs the same pipeline in-process via
  `admin/backup.py`):
  `python scripts/db_backup.py`
- The `uploadsdata` volume is mounted on both `api` and `worker`. Archive and
  upload it to the private backup bucket from the host checkout with
  `python scripts/uploads_backup.py` (set `UPLOADS_DIR` to the mount point
  exported from the volume if it is not `./data/uploads`). Schedule both
  scripts on the host (cron/systemd timer) — the repo does not install a host
  timer; that is an operator step.
- **Restore rehearsal** (never against production): download a backup into a
  scratch Postgres and run `scripts/db_restore.py` with
  `RESTORE_CONFIRM=drop-and-restore`. The script now requires that exact token,
  validates the target database name, quotes identifiers, and converts
  SQLAlchemy/asyncpg URLs and `ssl=require` for libpq. Verify row counts and
  that `CHANNEL_ENCRYPTION_KEY` from escrow decrypts stored tokens.

## 5. Rollback

Keep the previous immutable digest ref in your deploy notes.

```bash
# put the previous digest in SAYVORS_API_IMAGE then:
docker compose --env-file .env.production -f docker-compose.production.yml pull
docker compose --env-file .env.production -f docker-compose.production.yml up -d --remove-orphans
curl -fsS https://api.sayvors.com/readyz
```

Because `api` runs Alembic on boot, a schema-changing migration may not be
backward-compatible: capture a fresh backup before promotion and use the
`db_restore.py` flow if a rollback requires restoring data.

## 6. Still operator/server-only (tracked in production-later.md)

These cannot be completed in the repo:

- Provision hosts/DNS/TLS, create `.env.production` with real secrets, create
  GitHub `production` protection rules. (DEPLOY-1)
- Create separate private backup bucket/IAM, enable schedule and run the first
  real restore rehearsal on the server. (DEPLOY-2)
- Set real alert secret values on the host and verify a firing alert reaches
  the bell/email. (DEPLOY-3)
- Store/verify escrowed `CHANNEL_ENCRYPTION_KEY`, enable off-host uploads
  backup on a timer, and verify restore/recovery. (DEPLOY-4)
