"""Public MCP discovery content: ``/llms.txt`` and docs-page fragments.

Content is static except for public origins and the skill catalog, so the
document stays cacheable and contains no tenant data or secrets.
"""
from __future__ import annotations

import html

from .links import dashboard_links
from .skills import SKILLS


PROMPT_SUMMARIES: dict[str, str] = {
    slug: skill["description"] for slug, skill in SKILLS.items()
}

PUBLIC_RESOURCES: tuple[tuple[str, str], ...] = (
    ("sayvors://facts", "Business profile, services, locations and contact facts (Markdown)"),
    ("sayvors://locations", "Google locations and channels with ids and public Sayvors review links (Markdown)"),
    ("sayvors://today-brief", "What needs attention today: reviews, tickets, inbox (Markdown)"),
    ("sayvors://reviews/recent", "Recent reviews with ratings and reply state (Markdown)"),
    ("sayvors://social/inbox", "Messaging, comments, mentions and leads summary (Markdown)"),
    ("sayvors://reports/latest", "Latest archived monthly reports (Markdown)"),
    ("sayvors://guard/changes", "Recent Guard profile changes and restore eligibility (Markdown)"),
    ("sayvors://guard/performance", "30-day daily Google performance trend (JSON)"),
    ("sayvors://approvals", "Pending approval requests with dashboard links (JSON)"),
    ("sayvors://rank-grid/latest", "Latest stored rank-grid runs and summary points (JSON)"),
    ("sayvors://links", "Absolute dashboard and documentation deep links (JSON)"),
    ("sayvors://skills", "Index of workflow skills (Markdown)"),
    ("sayvors://skills/{slug}", "One workflow skill as SKILL.md (Markdown, template)"),
    ("ui://sayvors/today-brief.html", "MCP Apps interactive card for sayvors_today_brief (HTML)"),
    ("ui://sayvors/rank-grid.html", "MCP Apps rank-grid heatmap for sayvors_local_rank_latest (HTML)"),
    ("ui://sayvors/review-sentiment.html", "MCP Apps review sentiment overview for sayvors_reviews_summary (HTML)"),
    ("ui://sayvors/report-snapshot.html", "MCP Apps report snapshot card for sayvors_get_report (HTML)"),
)

SETUP_GUIDES = {
    "muse": """Send this to Meta Muse:
Create a custom connector named Sayvors with remote MCP endpoint
{api}/api/v1/mcp. Use OAuth sign-in if offered; otherwise use the Bearer token
copied from Sayvors Settings -> Connections. Then ask "Give me the weekly
business review for this workspace." """,
    "chatgpt": """In ChatGPT (developer mode / custom connector), add a connector named
Sayvors with MCP server URL {api}/api/v1/mcp. Choose OAuth if the connector UI
supports it (Sayvors advertises OAuth 2.1 + PKCE and protected-resource
metadata); otherwise paste a Bearer token from Sayvors Settings -> Connections.
Start with the prompt "Run a weekly business review".""",
    "claude": """In Claude (Connectors / custom MCP server), add Sayvors with URL
{api}/api/v1/mcp. OAuth discovery will guide you through sign-in and consent;
a personal bearer token also works for custom setups. Use the prompt
"Run a weekly business review" or read the sayvors://skills resource.""",
    "copilot": """In Microsoft Copilot / MCP-capable agent builder, add a remote MCP server
at {api}/api/v1/mcp. Prefer OAuth 2.1 discovery; if unavailable, configure a
Bearer token from Sayvors Settings -> Connections and read {api}/llms.txt for
the tool and prompt catalog.""",
    "generic": """For any MCP client: connect to {api}/api/v1/mcp using Streamable HTTP.
Prefer OAuth 2.1 (protected resource metadata lives at
{api}/.well-known/oauth-protected-resource/api/v1/mcp) or use an
Authorization: Bearer svm_... token from Sayvors Settings -> Connections.
Then list tools, prompts, and resources. Start with prompt
weekly_business_review and read resource sayvors://links for deep links.""",
}


def _api_base(base_url: str | None) -> str:
    return (base_url or "").strip().rstrip("/") or "https://api.sayvors.com"


def build_llms_txt(base_url: str | None = None) -> str:
    api = _api_base(base_url)
    links = dashboard_links()
    lines = [
        "# Sayvors",
        "",
        "> AI-powered local-business platform for Google Business Profile, reviews,",
        "> local visibility, social inbox, monthly reports and Guard change monitoring.",
        "",
        "## Product overview",
        "- Sayvors gives local businesses and agencies one workspace for Google reviews,",
        "  review replies, Google Business Profile auditing, local rank grids, competitor",
        "  snapshots, AI-visibility research, inbox/leads, tickets, monthly reports and",
        "  Guard monitoring of Google Business Profile changes.",
        "- Public dashboard: " + links["dashboard"],
        "",
        "## MCP connector",
        f"- Endpoint (Streamable HTTP, stateless JSON responses): POST {api}/api/v1/mcp",
        f"- Documentation: {api}/api/v1/mcp/docs",
        f"- This file: {api}/llms.txt",
        f"- OAuth protected resource metadata: {api}/.well-known/oauth-protected-resource/api/v1/mcp",
        f"- OAuth authorization server metadata: {api}/.well-known/oauth-authorization-server",
        "- Authentication: OAuth 2.1 Authorization Code + PKCE (recommended) or",
        "  personal bearer token (`Authorization: Bearer svm_...` from Settings -> Connections).",
        "- Scopes: `sayvors:read` (default read-only), `sayvors:draft` (prepare drafts",
        "  and approval requests), `sayvors:write` (routine ticket actions),",
        "  `sayvors:publish` (create approval-gated publish/send/moderation requests).",
        "- Location scope (optional): PAT creation or OAuth consent can restrict a",
        "  credential to selected owned locations/channels (`channel_scope`); tools,",
        "  resources and approvals then stay inside those branches. Omitted = all locations.",
        "- The MCP server has 113 tools: 67 read, 7 draft, 13 write and 26 publish-request tools.",
        "- Public review links: `sayvors_list_locations` (and review-request drafts)",
        "  return the Sayvors-hosted `/review/<token>` URL for a location. Share that",
        "  URL with customers or friends — anyone can open it without signing in —",
        "  never a Google Maps URL. The page shows public location details, sends",
        "  3-5 star visitors to Google reviews and stores 1-2 star private feedback.",
        "- Visualization: `sayvors_create_chart` renders a professional Sayvors chart PNG on",
        "  the server (line, bar, stacked bar, area, scatter, pie/donut, heatmap, KPI) from",
        "  curated datasets or bounded ad-hoc data. Call it automatically when an answer",
        "  contains a trend/comparison/distribution, even if the user did not ask for a",
        "  chart; include the inline image plus table fallback and signed URL.",
        "- Every tool call is tenant-scoped by the credential, rate-limited and audited.",
        "- Availability: included on all active plans (Free Trial, Starter, Pro, Growth,",
        "  Enterprise/custom/promo). Access pauses automatically when the plan expires or",
        "  the free trial ends and resumes on renewal. AI-backed tools (review-reply",
        "  drafts, AI visibility research) spend the workspace's Sayvors AI credits; the",
        "  connector's own AI model/inference tokens stay with the connector.",
        "- MCP Apps (`io.modelcontextprotocol/ui`): hosts that support it render inline",
        "  interactive HTML widgets for `sayvors_today_brief` (Today Brief card),",
        "  `sayvors_local_rank_latest` (rank-grid heatmap), `sayvors_reviews_summary`",
        "  (review sentiment overview) and `sayvors_get_report` (report snapshot).",
        "  Other clients receive the same Markdown text as before.",
        "",
        "## Two checkbox groups in Settings -> Connections",
        "- Connection management is owner-only: only the workspace owner can create,",
        "  list or revoke MCP tokens/OAuth connections or approve OAuth consent. Team",
        "  members can still review MCP approval requests they have inbox access to.",
        "- **Workspace MCP Auto Pilot** (top list of 10 feature checkboxes + Turn on all /",
        "  Turn off all): workspace-wide policy controlling which MCP action areas may run",
        "  without manual approval for every connection. Turn on all = Auto Pilot ON;",
        "  Turn off all = Auto Pilot OFF. Partial selections auto-run only checked areas.",
        "- **Permissions for this new connection** (lower checkboxes in the create form):",
        "  scopes for that one newly created token. Read-only is always included; drafts,",
        "  ticket actions and publish requests are optional.",
        "- **Grant all permissions + turn on Auto Pilot** is a shortcut: it selects all",
        "  scopes for the new token and turns on every Workspace Auto Pilot area.",
        "- Reads and drafts stay unchanged; rule/approval checks still apply.",
        "",
        "## MCP prompts (prompts/list)",
    ]
    for name, desc in PROMPT_SUMMARIES.items():
        lines.append(f"- `{name}`: {desc}")
    lines.extend(
        [
            "",
            "## MCP resources (resources/list; template resources/templates/list)",
        ]
    )
    for uri, desc in PUBLIC_RESOURCES:
        lines.append(f"- `{uri}`: {desc}")
    lines.extend(
        [
            "",
            "## MCP skills (sayvors://skills and sayvors://skills/{slug})",
        ]
    )
    for slug, skill in SKILLS.items():
        lines.append(f"- `{slug}`: **{skill['title']}** - {skill['description']}")
    lines.extend(
        [
            "",
            "## One-click setup guides",
            "### Generic MCP client",
            f"Connect to {api}/api/v1/mcp using OAuth discovery or a bearer token; then list",
            "tools, prompts and resources. Start with prompt `weekly_business_review`.",
            "",
            "### Meta Muse",
            "Create a custom connector named Sayvors with endpoint " + api + "/api/v1/mcp,",
            "Bearer token from Settings -> Connections, then ask for a weekly business review.",
            "",
            "### ChatGPT",
            "Add a custom connector / developer-mode MCP server with URL " + api + "/api/v1/mcp;",
            "choose OAuth if available, otherwise paste a bearer token. Start with",
            "`weekly_business_review`.",
            "",
            "### Claude",
            "Add a Connector with URL " + api + "/api/v1/mcp; OAuth sign-in and consent are",
            "discovered automatically. Read `sayvors://skills` for workflows.",
            "",
            "### Microsoft Copilot / other MCP clients",
            "Use remote MCP URL " + api + "/api/v1/mcp with OAuth discovery or a bearer",
            "token. The endpoint speaks Streamable HTTP JSON-RPC 2.0.",
            "",
            "## Deep links",
            f"- Dashboard: {links['dashboard']}",
            f"- Reviews: {links['reviews']}",
            f"- Guard: {links['guard']}",
            f"- Analytics: {links['analytics']}",
            f"- Benchmark: {links['benchmark']}",
            f"- Locations: {links['locations']}",
            f"- Reports: {links['reports']}",
            f"- Inbox: {links['inbox']}",
            f"- Rank grid: {links['local_rank']}",
            f"- Approvals: {links['approvals']}",
            f"- MCP connection settings: {links['settings_connections']}",
            "",
            "## Safety",
            "- MCP reads never mutate. Draft/request tools write only local drafts or",
            "  approval requests; external execution requires human approval in Sayvors",
            "  unless the workspace enabled Auto Pilot for that action area.",
            "- Tools include only minimum necessary data and never expose cross-tenant rows.",
            "- Privacy: https://www.sayvors.com/privacy · Terms: https://www.sayvors.com/terms",
            "",
        ]
    )
    return "\n".join(lines)


def docs_prompt_items_html() -> str:
    return "".join(
        f"<li><code>{html.escape(name)}</code> — {html.escape(desc)}</li>"
        for name, desc in PROMPT_SUMMARIES.items()
    )


def docs_resource_items_html() -> str:
    return "".join(
        f"<li><code>{html.escape(uri)}</code> — {html.escape(desc)}</li>"
        for uri, desc in PUBLIC_RESOURCES
    )


def docs_skill_items_html() -> str:
    return "".join(
        f"<li><code>{html.escape(slug)}</code> — <strong>{html.escape(skill['title'])}</strong>: "
        f"{html.escape(skill['description'])}</li>"
        for slug, skill in SKILLS.items()
    )


def docs_setup_sections_html(api: str) -> str:
    blocks = []
    titles = {
        "chatgpt": "ChatGPT",
        "claude": "Claude",
        "muse": "Meta Muse",
        "copilot": "Microsoft Copilot",
        "generic": "Generic MCP client",
    }
    for key in ("generic", "muse", "chatgpt", "claude", "copilot"):
        text = SETUP_GUIDES[key].format(api=api).strip()
        blocks.append(
            f"<h3>{html.escape(titles[key])}</h3><pre>{html.escape(text)}</pre>"
        )
    return "\n".join(blocks)
