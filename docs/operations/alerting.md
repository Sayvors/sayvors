# Alerting and error tracking

Two separate paths: GlitchTip answers "what broke?", Prometheus answers
"is it up, slow, or backing up?".

## Error tracking (GlitchTip)

Code is wired in every app: `apps/web`, `apps/admin` (`sentry.*.config.ts`) and
the API/worker (`services/api/app/observability.py`). It only reports when the
DSN is set:

| Variable | Used by |
| --- | --- |
| `GLITCHTIP_DSN` | API, worker, web/admin server + edge |
| `NEXT_PUBLIC_GLITCHTIP_DSN` | web/admin browser |
| `NEXT_PUBLIC_GLITCHTIP_ENVIRONMENT` | separates staging from production |
| `NEXT_PUBLIC_GLITCHTIP_RELEASE` | ties issues to a deploy |

An unset DSN is logged as a **warning** outside development. Check the api
container's first log lines after a deploy:

```bash
docker compose -f docker-compose.prod.yml logs api | grep -i glitchtip
```

## Metrics and alerts (Prometheus + Alertmanager)

```
api /metrics ──▶ Prometheus (rules) ──▶ Alertmanager ──▶ POST /api/v1/ops/alerts
                                                          ├─ admin bell notification
                                                          └─ ops email (if OPS_ALERT_EMAIL)
```

- The API exposes request count, 5xx/4xx counters, latency histogram and
  p90/p95, job queue depth/age, Redis availability and memory, and email
  outbox depth by status.
- Rules: `deploy/prometheus-rules/sayvors.yml` (API down, 5xx rate > 5%,
  p95 > 2s, Redis down/memory, job backlog/stuck lane, dead emails).
- Alertmanager config: `deploy/alertmanager.yml`.
- Prometheus UI is bound to the host loopback only: `http://127.0.0.1:9090`.

Required variables:

```env
ALERT_WEBHOOK_SECRET=<32+ random chars>   # shared by Alertmanager and the API
OPS_ALERT_EMAIL=ops@sayvors.com           # optional; bell always works
```

Empty `ALERT_WEBHOOK_SECRET` makes the webhook answer 503 rather than accept
anonymous alerts. The compose files load this value from `.env.prod` /
`.env.production` into Alertmanager via `env_file` — Compose `${...}`
interpolation would read the host shell and silently write an empty file.

Check the shared secret actually reached Alertmanager after deploying:

```bash
docker compose --env-file .env.production -f docker-compose.production.yml \
  exec -T alertmanager sh -c 'test -s /tmp/am/webhook-secret && echo secret-present || echo secret-empty'
```

### Verify after deploy

```bash
# 1. Metrics reachable internally (Host must be the compose service name)
docker compose -f docker-compose.prod.yml exec -T api \
  python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/metrics').read(200).decode())"

# 2. Prometheus sees the target as UP
curl -s 'http://127.0.0.1:9090/api/v1/targets?state=active' | python3 -m json.tool | grep -E '"health"|lastError'

# 3. Rules loaded
curl -s http://127.0.0.1:9090/api/v1/rules | python3 -m json.tool | grep '"name"'

# 4. End-to-end: fire a synthetic alert
curl -s -X POST http://127.0.0.1:9093/api/v2/alerts \
  -H 'Content-Type: application/json' \
  -d '[{"labels":{"alertname":"SayvorsTestAlert","severity":"warning"},"annotations":{"summary":"synthetic test"}}]'
```

Then check the admin console bell and the ops mailbox.

## Email domain health

```bash
cd services/api
python scripts/check_email_dns.py --dkim-selector <selector-from-resend>
```

Exit code 1 means SPF or DMARC is missing. A `p=none` DMARC policy is
reported as a warning (monitor only, no enforcement).

## Current limits

- One Prometheus target (the API); Kafka and Redis health come indirectly
  through the API gauges, not exporters.
- No Grafana dashboard: use the Prometheus UI or the admin Email health page.
- The ops webhook is internal-only; it is not routed by Caddy.
