"""MCP workflow skills: reusable operating playbooks for AI clients.

Skills are exposed two ways: as MCP prompts (so a client can start a guided
workflow) and as tenant-safe MCP resources under ``sayvors://skills``. They
contain instructions only — no tenant data and no credentials — and every
client still calls the usual scoped, audited Sayvors tools to fetch live data
or create approval-gated requests.
"""
from __future__ import annotations

from .links import dashboard_links


SKILLS: dict[str, dict[str, str]] = {
    "weekly_business_review": {
        "title": "Weekly business review",
        "description": "A weekly owner briefing across reviews, tickets, inbox, performance and Guard.",
        "body": """# Weekly business review

Use the Sayvors MCP read tools for the current workspace only. Never invent
numbers: every claim must come from a tool result.

1. Call `sayvors_business_overview(period_days=30)` and
   `sayvors_today_brief(since_hours=168)`.
2. Call `sayvors_reviews_summary(days=30)` and `sayvors_review_topics(days=30)`.
3. Check operations: `sayvors_list_tickets(status="open")`,
   `sayvors_inbox_summary(days=7)` and `sayvors_list_leads(limit=10)`.
4. Check protection and visibility: `sayvors_guard_status`,
   `sayvors_guard_performance_history(days=30)`, `sayvors_guard_brand_status`,
   `sayvors_guard_brand_alerts(status="OPEN")`, `sayvors_compare_benchmark`
   and `sayvors_competitor_report`.
5. Read `sayvors://locations` if you need branch ids.
6. Automatically visualize the most important trend or comparison with
   `sayvors_create_chart(dataset="google_performance", days=30)` for
   performance or `dataset="reviews_over_time"` for review trends — do not
   ask the user whether they want a chart; include one rendered image when
   the data is visual (skip only for a single number or a plain list).

Return:
- 5 concise bullets: headline wins, risks, why the numbers moved, and 3 next
  actions with owners or deadlines.
- Deep links: {dashboard}, {reviews}, {guard}, {benchmark}.
- Say clearly when a metric has no data rather than estimating it.

Safety: this server cannot send, publish or spend directly. Any draft or
request tool only creates a draft or approval request; a human in Sayvors must
approve unless workspace Auto Pilot is explicitly enabled.""",
    },
    "weekly_reputation_review": {
        "title": "Weekly reputation review",
        "description": "Focus on rating movement, unanswered low reviews, complaints and review requests.",
        "body": """# Weekly reputation review

1. Call `sayvors_reviews_summary(days=30)` and
   `sayvors_review_topics(days=30)`.
2. Call `sayvors_list_reviews(max_rating=3, replied=False, limit=20)` to find
   low reviews that still need a reply.
3. Call `sayvors_list_review_issues(status="open")`,
   `sayvors_list_review_replies(status="pending_approval")` and
   `sayvors_review_growth(days=30)`.
4. Compare the local cohort with `sayvors_compare_benchmark`.
5. Include an automatic visual with `sayvors_create_chart` —
   `dataset="reviews_over_time"` or `dataset="review_sentiment"` — whenever the
   answer contains a trend or split. Never ask "do you want a chart?".

Return a short rating trend, the top complaint themes with counts, reviews that
need a reply now, and next actions. Link to {reviews} and {analytics}.

Safety: reply tools create drafts or approval requests only. Never claim a
review reply was posted and never invent a review id.""",
    },
    "visibility_audit": {
        "title": "Local visibility audit",
        "description": "Audit Google performance, local benchmark peers, competitor changes, rank grid and AI visibility.",
        "body": """# Local visibility audit

1. Call `sayvors_list_locations()` to resolve a location id, then
   `sayvors_google_performance(days=30)` and
   `sayvors_google_performance_live(location_id=...)` when live data is needed.
2. Call `sayvors_local_rank_latest()` and read `sayvors://rank-grid/latest`,
   then read structured links from `sayvors://links`.
   Related: `sayvors_list_ai_visibility_runs(location_id=...)` plus
   `sayvors_get_ai_visibility_run(run_id=...)` for stored research detail.
3. Call `sayvors_compare_benchmark(location_id=...)`,
   `sayvors_competitor_report()` and `sayvors_list_competitor_changes(days=30)`.
4. Use `sayvors_ai_visibility(location_id=..., days=30)` for grounded public-web
   research overview when available; request a new scan only with
   `sayvors_request_ai_visibility_scan(...)` (approval/credits apply).
5. Use `sayvors_google_profile` and `sayvors_google_pending_edits` to explain
   what customers actually see.
6. Visualize the main trend or ranking automatically with
   `sayvors_create_chart`: use `dataset="google_performance"`,
   `dataset="local_rank_grid"` or `dataset="location_comparison"` (or pass
   exact tool values as `data`). Include one chart without making the user ask
   for a picture.

Return: a ranked list of visibility gaps with evidence, the location and query,
and a small action plan. Include deep links {analytics}, {benchmark},
{local_rank}. Do not claim rankings that no tool returned.""",
    },
    "review_triage": {
        "title": "Review triage",
        "description": "Prioritise unanswered low reviews, complaints and pending replies.",
        "body": """# Review triage

1. Call `sayvors_list_reviews(max_rating=3, replied=False, limit=20)`.
2. Call `sayvors_list_review_issues(status="open")` and
   `sayvors_review_topics(days=30)`.
3. Call `sayvors_list_review_replies(status="pending_approval")` to see drafts
   already waiting.
4. Group reviews by urgency: safety/legal issue, repeated complaint, simple
   unanswered question. For each top review, call `sayvors_get_review` and then
   `sayvors_draft_review_reply(review_id=...)` only if the connection has the
   `sayvors:draft` scope and the user wants a draft.

Output a prioritised triage table with review ids and deep links to {reviews}.
Drafts are not posted; publishing needs a separate approved request or the
existing web workflow. Never fabricate a review or promise a refund/compensation.""",
    },
    "draft_review_reply": {
        "title": "Draft a review reply",
        "description": "Read one review and prepare a grounded draft reply for human approval.",
        "body": """# Draft a review reply

1. Use the provided review id with `sayvors_get_review(review_id=...)`.
2. Call `sayvors_draft_review_reply(review_id=...)` if the connection has the
   `sayvors:draft` scope. If the scope is missing, explain how to create or
   update a connection in {settings_connections}.
3. Inspect the returned draft and warnings. Do not claim it was posted.
4. Tell the user where to approve or edit it: {approvals} or {reviews}.

Never invent facts about the customer's visit, and never promise discounts or
compensation. Follow the review-reply compliance rules already enforced by the
draft tool.""",
    },
    "inbox_triage": {
        "title": "Inbox triage",
        "description": "Triage unanswered conversations, leads, social comments and mentions.",
        "body": """# Inbox triage

1. Call `sayvors_inbox_summary(days=7)` and
   `sayvors_list_conversations(unread_only=True, limit=20)`.
2. Call `sayvors_list_leads(limit=20)`, `sayvors_list_comments(limit=20)` and
   `sayvors_list_mentions(limit=20)`.
3. Identify urgent customer issues, sales leads waiting for a response, and
   conversations that need a human handoff.
4. If the `sayvors:draft` scope is present, you may call a draft tool for the
   single highest-priority conversation; otherwise summarise and ask the user
   which one to answer.

Return a prioritised queue with channel, age, why it matters and links to
{inbox} and {tickets}. Never send a message directly and never expose a full
customer email or phone number in your summary beyond the masked values tools
return.""",
    },
    "gbp_update_plan": {
        "title": "Google Business Profile update plan",
        "description": "Audit a profile and prepare an approval-gated update plan.",
        "body": """# Google Business Profile update plan

1. Resolve the location id with `sayvors_list_locations()`.
2. Inspect live state: `sayvors_google_profile(location_id=...)`,
   `sayvors_google_attributes(location_id=...)`,
   `sayvors_google_pending_edits(location_id=...)`,
   `sayvors_google_verification(location_id=...)`,
   `sayvors_google_service_items(location_id=...)` and
   `sayvors_list_google_posts_live(location_id=...)`. Check action links with
   `sayvors_list_google_action_links(location_id=...)` when useful.
3. Compare with business facts from `sayvors_business_facts()` and recent
   customer themes from `sayvors_review_topics(days=30)`.
4. Propose a prioritized plan: hours, categories, attributes, description,
   services, posts, media or action links — each with why and the exact value.

If the user explicitly asks to apply an item, use the matching
`sayvors_request_*` tool (for example `sayvors_request_hours_update`) only if the
connection has `sayvors:publish`. That creates an approval request; a human must
approve in {approvals} unless Auto Pilot is enabled for that area. Never claim
Google accepted an edit until a later `sayvors_google_pending_edits` read shows
it. Link to {locations}.""",
    },
    "complaint_escalation": {
        "title": "Complaint escalation",
        "description": "Turn a serious review or conversation complaint into a clear escalation plan.",
        "body": """# Complaint escalation

1. Locate the complaint with `sayvors_list_review_issues(status="open")` or
   `sayvors_list_tickets(status="open")`, then refresh with
   `sayvors_get_ticket(ticket_id=...)` or `sayvors_get_review(review_id=...)`.
2. Check related conversation context with `sayvors_inbox_summary(days=7)` and
   `sayvors_get_conversation(thread_id=...)` when available.
3. Summarise: what happened, customer impact, repeated theme count from
   `sayvors_review_topics`, SLA/overdue status, and what evidence is missing.
4. Recommend one immediate owner action and one prevention action. Link to
   {tickets} and {reviews}.

Do not invent internal policy or promise compensation. Do not send or post a
reply automatically; if a draft is appropriate and `sayvors:draft` is granted,
use the draft tool and ask the user to approve.""",
    },
    "content_calendar": {
        "title": "Content calendar",
        "description": "Plan a channel-ready content calendar grounded in business facts and customer themes.",
        "body": """# Content calendar

1. Ground the plan in `sayvors_business_facts()`,
   `sayvors_reviews_summary(days=30)`, `sayvors_review_topics(days=30)` and
   `sayvors_google_performance(days=30)`.
2. Use `sayvors_list_services(location_id=...)` for one branch when relevant.
3. Propose 5–10 dated posts across Google Business Profile, Instagram and
   Facebook with a clear goal and CTA each. Avoid invented promotions or claims.
4. If the user wants drafts and the connection has `sayvors:draft`, call
   `sayvors_draft_content_calendar(...)` and point to {approvals}. Publishing
   separately needs `sayvors:publish` and approval.

Link the output to {dashboard} and {approvals}. Never say content was scheduled
or published unless a tool explicitly returned that state.""",
    },
    "draft_campaign_brief": {
        "title": "Draft a campaign brief",
        "description": "Create a campaign brief and optional draft pack from real business data.",
        "body": """# Draft a campaign brief

1. Call `sayvors_business_facts()`, `sayvors_business_overview(period_days=30)`,
   `sayvors_review_topics(days=30)` and `sayvors_compare_benchmark()`.
2. Build a brief with audience, insight, offer (only if it exists in the
   facts), channel mix, key message, and measurement.
3. If the user asks for copy and `sayvors:draft` is granted, call
   `sayvors_draft_campaign_pack(...)`; otherwise provide the brief only.
4. Link to {approvals} and {analytics}.

Do not invent offers, discounts, awards or customer quotes. Drafts are not
published automatically.""",
    },
    "guard_restore_plan": {
        "title": "Guard restore plan",
        "description": "Review Guard changes, performance context and plan approval-gated restores.",
        "body": """# Guard restore plan

1. Call `sayvors_guard_status()`, `sayvors_list_guard_changes(days=30)` and
   `sayvors_guard_performance_history(days=30)`. Read
   `sayvors://guard/changes` for the stored change resource when useful.
2. For each open change, explain the field, previous value, current value,
   likely impact, and whether the previous value is restorable. Remember that
   address components, labels, services, open status and standard profile
   fields are restorable through approval, while map pin coordinates, Place ID,
   Maps URL and review link are Google-managed and history-only.
3. If the user chooses changes to restore, call
   `sayvors_request_guard_restore(change_ids=[...])` only when the connection
   has `sayvors:publish`. It creates an approval request; a human must approve
   in {approvals} unless Auto Pilot is on for Google profile & Guard.
4. Link to {guard} and {approvals}. Never claim a restore succeeded until the
   tool result reports it executed.""",
    },
    "monthly_owner_report": {
        "title": "Monthly owner report",
        "description": "Assemble a concise monthly owner report from stored metrics and reports.",
        "body": """# Monthly owner report

1. Call `sayvors_business_overview(period_days=30)`,
   `sayvors_reviews_summary(days=30)`, `sayvors_review_growth(days=30)`,
   `sayvors_google_performance(days=30)` and `sayvors_compare_benchmark()`.
2. Call `sayvors_list_reports(limit=5)` and `sayvors_get_report(report_id=...)`
   for the latest archived report if one exists.
3. Add Guard context with `sayvors_guard_status()` and
   `sayvors_guard_performance_history(days=30)`, and competitor changes with
   `sayvors_list_competitor_changes(days=30)`.
4. Produce an executive summary (5 bullets), a metrics table with exact
   values/windows, what changed and why, and next month's 3 priorities.

Link to {reports}, {analytics} and {guard}. If archived report generation is
needed, `sayvors_trigger_report` creates an approval request only. Never fill
missing numbers with estimates.""",
    },
}


def _fill_links(text: str) -> str:
    links = dashboard_links()
    for key, value in links.items():
        text = text.replace("{" + key + "}", value)
    return text


def render_skill_body(slug: str) -> str:
    skill = SKILLS.get(slug)
    if skill is None:
        raise KeyError(slug)
    return _fill_links(skill["body"]).strip()


def skill_markdown(slug: str) -> str:
    skill = SKILLS.get(slug)
    if skill is None:
        raise KeyError(slug)
    front = (
        "---\n"
        f"name: {slug}\n"
        f"title: {skill['title']}\n"
        f"description: {skill['description']}\n"
        "---\n\n"
    )
    return front + _fill_links(skill["body"]).strip() + "\n"


def skills_index_markdown() -> str:
    lines = [
        "# Sayvors MCP skills",
        "",
        "Reusable operating playbooks. Start one as an MCP prompt or read its",
        "SKILL.md from `sayvors://skills/{slug}`.",
        "",
    ]
    for slug, skill in SKILLS.items():
        lines.append(f"- `{slug}` — **{skill['title']}**: {skill['description']}")
    lines.extend(
        [
            "",
            "Links:",
            f"- Dashboard: {dashboard_links()['dashboard']}",
            f"- MCP docs: {dashboard_links()['mcp_docs']}",
            f"- llms.txt: {dashboard_links()['llms_txt']}",
            "",
        ]
    )
    return "\n".join(lines)
