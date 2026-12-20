# Security Documentation

> **Last verified:** 2026-12-09 (commit `64cfb680`). These are the durable
> "how it is implemented" documents. For release/audit **status** (what is open vs done),
> use `readiness-report.html` — it is authoritative. If a topic doc and the readiness
> report disagree on status, the readiness report wins; if they disagree on *how* something
> is implemented, the topic doc (and the code) wins.

This directory contains security-related documentation for the Sayvors platform.

## Contents

- [Overview](overview.md) — Security architecture and principles
- [Authentication](authentication.md) — JWT, sessions, CSRF
- [Authorization](authorization.md) — RBAC, resource ownership
- [Data Protection](data-protection.md) — Encryption, PII handling
- [API Security](api-security.md) — Rate limiting, input validation
- [Infrastructure](infrastructure.md) — Network, secrets, compliance
- [Incident Response](incident-response.md) — Security incident procedures
- [Vulnerability Management](vulnerability-management.md) — Scanning, patching
- [Secure Development](secure-development.md) — Coding practices, reviews
- [SSRF Guard](ssrf-guard.md) — DNS-pinned fetching, per-hop redirect validation, SEC-H1 + SEC-M5
- [WebSocket Auth](websocket-auth.md) — inbox WS JWT auth, revocation checks, SEC-H3
- [Admin Operator Access](admin-operator-access.md) — named operator accounts, bootstrap, lockout, CSRF, audit log
- [Plans and Credits](plans-and-credits.md) — plan catalog, entitlements, free trial, wallet ledger, admin grants
- [X (Twitter) Integration](x-integration.md) — OAuth/PKCE connect, webhook ingress + subscriptions, DM/mention flows, publishing, analytics cadence, per-tenant usage metering and admin limits
- [Sayvors Guard](guard.md) — GBP snapshot monitoring, change history, failure-safe diffing, approval-gated restore, MCP tools and create-token Auto Pilot
- [GBP Live Reads and Actions](google-business-live.md) — live GBP MCP read tools, approval-gated media/post/competitor actions, SSRF and entitlement re-checks