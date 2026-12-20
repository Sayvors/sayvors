"""MCP prompt workflows for common Sayvors operating tasks.

Prompts are plain instruction templates: they tell the AI client which scoped
Sayvors tools and resources to read for the task and which safety rules apply.
They contain no tenant data and cannot execute anything themselves.
"""
from __future__ import annotations

from .instance import mcp
from .skills import render_skill_body


def _prompt_messages(
    slug: str,
    *,
    location_id: str | None = None,
    channel_id: str | None = None,
    review_id: str | None = None,
) -> list[dict[str, str]]:
    context: list[str] = []
    if location_id:
        context.append(f"Focus location reference: {location_id}")
    if channel_id:
        context.append(f"Focus channel reference: {channel_id}")
    if review_id:
        context.append(f"Target review id: {review_id}")
    body = render_skill_body(slug)
    if context:
        body = body + "\n\nContext supplied by the user:\n" + "\n".join(
            f"- {line}" for line in context
        )
    return [{"role": "user", "content": body}]


@mcp.prompt(
    name="weekly_business_review",
    title="Weekly business review",
    description="Guided weekly owner briefing using Sayvors overview, reviews, tickets, inbox, Guard and benchmark tools.",
)
async def weekly_business_review(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("weekly_business_review", location_id=location_id)


@mcp.prompt(
    name="weekly_reputation_review",
    title="Weekly reputation review",
    description="Guided review of rating trend, unanswered low reviews, complaint themes and review requests.",
)
async def weekly_reputation_review(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("weekly_reputation_review", location_id=location_id)


@mcp.prompt(
    name="visibility_audit",
    title="Local visibility audit",
    description="Guided audit of Google performance, benchmark peers, rank grid, competitor changes and AI visibility.",
)
async def visibility_audit(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("visibility_audit", location_id=location_id)


@mcp.prompt(
    name="review_triage",
    title="Review triage",
    description="Prioritise unanswered low reviews, complaints and pending review replies.",
)
async def review_triage(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("review_triage", location_id=location_id)


@mcp.prompt(
    name="draft_review_reply",
    title="Draft a review reply",
    description="Inspect one review and prepare a grounded draft reply for human approval.",
)
async def draft_review_reply(review_id: str) -> list[dict[str, str]]:
    return _prompt_messages("draft_review_reply", review_id=review_id)


@mcp.prompt(
    name="inbox_triage",
    title="Inbox triage",
    description="Triage unanswered conversations, leads, social comments and mentions.",
)
async def inbox_triage(
    channel_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("inbox_triage", channel_id=channel_id)


@mcp.prompt(
    name="gbp_update_plan",
    title="Google Business Profile update plan",
    description="Audit a location profile and produce an approval-gated update plan.",
)
async def gbp_update_plan(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("gbp_update_plan", location_id=location_id)


@mcp.prompt(
    name="complaint_escalation",
    title="Complaint escalation",
    description="Turn a serious review or conversation complaint into a clear escalation plan.",
)
async def complaint_escalation(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("complaint_escalation", location_id=location_id)


@mcp.prompt(
    name="content_calendar",
    title="Content calendar",
    description="Plan a grounded content calendar across Google Business Profile and social channels.",
)
async def content_calendar(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("content_calendar", location_id=location_id)


@mcp.prompt(
    name="draft_campaign_brief",
    title="Draft a campaign brief",
    description="Create a campaign brief and optional draft pack from real business facts.",
)
async def draft_campaign_brief(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("draft_campaign_brief", location_id=location_id)


@mcp.prompt(
    name="guard_restore_plan",
    title="Guard restore plan",
    description="Review Guard changes and build an approval-gated restore plan.",
)
async def guard_restore_plan(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("guard_restore_plan", location_id=location_id)


@mcp.prompt(
    name="monthly_owner_report",
    title="Monthly owner report",
    description="Assemble a concise monthly owner report from stored metrics, reports, Guard and competitors.",
)
async def monthly_owner_report(
    location_id: str | None = None,
) -> list[dict[str, str]]:
    return _prompt_messages("monthly_owner_report", location_id=location_id)


PROMPT_NAMES: tuple[str, ...] = (
    "weekly_business_review",
    "weekly_reputation_review",
    "visibility_audit",
    "review_triage",
    "draft_review_reply",
    "inbox_triage",
    "gbp_update_plan",
    "complaint_escalation",
    "content_calendar",
    "draft_campaign_brief",
    "guard_restore_plan",
    "monthly_owner_report",
)

__all__ = ["PROMPT_NAMES", "weekly_business_review", "weekly_reputation_review"]
