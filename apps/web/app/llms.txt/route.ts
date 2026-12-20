import { NextResponse } from "next/server";

/**
 * Public /llms.txt for AI clients and directory reviewers.
 *
 * The API owns the canonical content (tools, prompts, resources, skills,
 * setup guides); this route proxies it at the web origin and falls back to a
 * short stable summary when the API is unreachable during a request.
 */
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const API_BASE = (
  process.env.API_PROXY_TARGET ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://127.0.0.1:8000"
).replace(/\/$/, "");

const HEADERS = {
  "content-type": "text/markdown; charset=utf-8",
  "cache-control": "public, max-age=300",
};

function fallback(): string {
  return `# Sayvors

> AI-powered local-business platform for Google Business Profile, reviews,
> local visibility, social inbox, monthly reports and Guard change monitoring.

## MCP connector
- Endpoint (Streamable HTTP): ${API_BASE}/api/v1/mcp
- Documentation: ${API_BASE}/api/v1/mcp/docs
- Authentication: OAuth 2.1 + PKCE (recommended) or Authorization: Bearer svm_... token from Sayvors Settings -> Connections.
- Scopes: sayvors:read (default), sayvors:draft, sayvors:write, sayvors:publish (approval-gated).
- Workspace MCP Auto Pilot (workspace-wide, 10 feature areas + Turn on all / off all) is separate from Permissions for this new connection (scopes on one token). "Grant all permissions + turn on Auto Pilot" selects all scopes for the new token and turns on every Auto Pilot area.
- Prompts include weekly_business_review, visibility_audit, review_triage, inbox_triage, gbp_update_plan, complaint_escalation, content_calendar, guard_restore_plan.
- Resources include sayvors://facts, sayvors://locations, sayvors://today-brief, sayvors://approvals, sayvors://rank-grid/latest, sayvors://guard/changes, sayvors://links, sayvors://skills.

## Dashboard
- ${API_BASE.replace(/\/api$/, "")}
- Settings -> Connections: /dashboard/settings#mcp-connections

## Safety
MCP reads never mutate. Drafts and approval requests wait for a human in Sayvors unless workspace Auto Pilot is explicitly enabled for that feature area.
`;
}

export async function GET() {
  try {
    const res = await fetch(`${API_BASE}/llms.txt`, {
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    if (res.ok) {
      const text = await res.text();
      if (text.trim()) {
        return new NextResponse(text, { headers: HEADERS });
      }
    }
  } catch {
    // API unavailable: serve the static fallback below.
  }
  return new NextResponse(fallback(), { headers: HEADERS });
}
