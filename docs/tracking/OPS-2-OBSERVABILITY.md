# OPS-2 — Observability

> **✅ DONE.** Marked Fixed in `readiness-report.html`. `/metrics`, `/readyz`,
> `/health`, container HEALTHCHECKs, Sentry/GlitchTip, JSON structured logs, and
> Request-ID middleware are implemented. Alert rules now exist in `deploy/prometheus-rules/`
> with Alertmanager routing; Grafana dashboards and distributed tracing remain
> production-later / Phase 4 in the readiness report.
> **As of:** 2026-12-02 · **Commit:** `64cfb680`.

## Overview

Production observability stack: metrics endpoint, health checks, structured logging, request tracing, error tracking.

## What's Implemented

| Item | File | Status |
|------|------|--------|
| `/metrics` Prometheus endpoint | `app/main.py` | ✅ Done |
| HEALTHCHECK on API/worker image | `services/api/Dockerfile` (one image, both roles) | ✅ Done |
| Sentry error tracking | `app/observability.py` | ✅ Done |
| JSON structured logs | `app/observability.py` | ✅ Done |
| Request-ID header | `app/middleware.py` | ✅ Done |
| `/readyz` readiness probe | `app/healthcheck.py` | ✅ Done |

## Files

| File | Purpose |
|------|---------|
| `app/observability.py` | Sentry init, JSON formatter, GlitchTip integration |
| `app/healthcheck.py` | `/readyz` probe — checks DB, Redis, Kafka |
| `app/middleware.py` | Request-ID middleware, structured logging |

## Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /metrics` | Prometheus metrics (request count, latency, errors) |
| `GET /readyz` | Readiness probe — DB/Redis/Kafka connectivity |
| `GET /health` | Basic health check |

## Docker HEALTHCHECK

The single `services/api/Dockerfile` (used for both the API and worker roles) includes:
```
HEALTHCHECK --interval=30s --timeout=15s --retries=3 \
  CMD python -m app.healthcheck
```

## Status

✅ Done — marked Fixed in `readiness-report.html`. All four observability items implemented.

## Production-Later (Deferred)

- Grafana dashboards (need Prometheus scraping `/metrics`)
- Distributed tracing (OpenTelemetry)

Alert rules are no longer deferred: `deploy/prometheus-rules/sayvors.yml`
(API down, 5xx rate, p95 latency, Redis down/memory, job backlog, email DLQ)
with routing in `deploy/alertmanager.yml`.
