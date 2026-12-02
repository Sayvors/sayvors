# Sayvors — Tracking Index

> **Authority (read this first).** Per `AGENTS.md`, `readiness-report.html` (repo root)
> is the consolidated, authoritative audit and status view. This folder holds the
> supporting audits, checklists, and point-in-time progress notes. Where anything here
> disagrees with `readiness-report.html`, **the readiness report wins.**
>
> **As of:** 2026-12-02 · **Commit:** `64cfb680` · **Branch:** `development`

This folder is the **single source of truth** for the supporting tracking material:
audits, checklists, and progress logs. The historical root-level audits and plans
(`SECURITY-AUDIT.md`, `FIXES-NEEDED.md`, `DEEP-SCAN-REPORT.md`, `FIX-PLAN-SCALE.md`,
`PENDING-QUEUE.md`) were consolidated here; their root copies were removed on 2026-10-26
so they can no longer contradict the current ledger. Archived originals live in
`source-files/` and are **snapshots only — not current status.**

## Folders

| Folder | Purpose |
|--------|---------|
| `action-items.md` | **SUPERSEDED** legacy consolidated list — kept for history; see `readiness-report.html` for current status |
| `production-later.md` | Items deferred for later (production VM, 3-broker Kafka, Redis HA, etc.) — not actionable today |
| `source-files/` | Archived originals (snapshots only — never current status) |
| `2026-*-*.md` | Dated audit/progress snapshots — historical evidence, not live status |

## Quick status (authoritative source: `readiness-report.html`)

| Area | Status | Where |
|------|--------|-------|
| Overall readiness | Most of the original audit closed; 2 open (OPS-1 restore rehearsal, OPS-4 SHA-pinned deploys + verified DR) plus infra items (INS-5, LAUNCH-S8/S9, CVE-3/4) | `readiness-report.html` → Current status / Stats |
| Security posture | Auth, tenant isolation, SSRF, WS auth, billing/credits, admin access documented as implemented | `docs/security/` + `readiness-report.html` |
| Job queue design | **Built (Phase 0–3)** — lanes, handlers, publish endpoint; Phase 4 (load/chaos/multi-replica) open | `docs/specs/2026-10-10-unified-job-processing-design.md` |
| Production infra | Single-host EC2 + Vercel + RDS; no rehearsed restore/DR; Redis/Kafka hardening open | `readiness-report.html` + `PRODUCTION-CHECKLIST.md` |

## How to use

1. **Start at `readiness-report.html`** for what is done, pending in code, and pending infra.
2. Use the dated `2026-*` audits here as **evidence/history**, not as live status.
3. Items in `production-later.md` need production infrastructure — not a laptop.
4. Treat `action-items.md` and `source-files/` as **historical**; do not re-do work based on them without checking the readiness report first.
