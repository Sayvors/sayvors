# Sayvors — Archived Source Files (snapshots only)

> **⚠️ ARCHIVE — NOT CURRENT STATUS.** Every file in this folder is a **point-in-time
> snapshot** of an original root-level tracking/audit/plan document, kept only for
> historical reference. They were consolidated out of the repo root on 2026-10-26 so they
> could no longer contradict the live ledger. **Do not treat anything here as current.**
> For current status use `readiness-report.html`; for current implementation use
> `docs/security/`. **As of:** 2026-12-02 · **Commit:** `64cfb680`.

The original monorepo structure note that introduced these files follows verbatim as a
historical artifact (paths like `gateway/`, `mobile/`, `packages/` no longer describe the
current tree — see the root `README.md` for the current layout):

```
apps/                        User-facing applications
  web/                       Next.js Customer App
  admin/                     Internal Dashboard
  landing/                   Marketing Website
  docs/                      Documentation Site
  mobile/                    Future Flutter/React Native
gateway/                     API Gateway
services/                    Business Microservices
integrations/                External APIs & Third-party Platforms
  channels/
  payments/
  ai/
  storage/
  email/
  sms/
  webhooks/
packages/                    Shared libraries
infrastructure/              Infrastructure as Code
deployments/                 Environment-specific deployment
configs/                     Global configuration templates
scripts/                     Automation scripts
tools/                       Internal developer tools
tests/                       Cross-service integration tests
docs/                        Architecture docs & ADRs
.github/                     GitHub Actions
```
