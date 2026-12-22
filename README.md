# Sayvors

Monorepo for the Sayvors platform.

## Structure

```
apps/                        User-facing applications
  web/                       Next.js Customer App
  admin/                     Internal Dashboard
services/                    Business Microservices
  api/                       FastAPI backend + workers (MCP server lives here)
  crawler/                   Crawler package (skeleton; crawling lives in api/rag)
deploy/                      Deploy configs (Caddy, Prometheus, Alertmanager, env template)
scripts/                     Automation scripts
tests/                       Cross-service integration tests
docs/                        Architecture docs & ADRs (security docs in docs/security/)
.github/                     GitHub Actions

apps/docs/, configs/ and deployments/ are placeholder directories for now.
```
