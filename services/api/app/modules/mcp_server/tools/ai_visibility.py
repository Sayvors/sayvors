"""MCP tools for stored AI-visibility research and approval-gated scans.

Reads expose durable runs, validated claims, competitor mentions and fetched
sources scoped to the tenant. A scan request goes through the shared approval
queue and executor, re-checking the same feature/credit/monthly-quota gates as
the web route before queueing the existing ai_visibility.research job.
"""
from __future__ import annotations

import json

from ..auth import current_tenant
from ..links import dashboard_url
from ..scope import is_channel_allowed
from ..tooling import register_publish_request_tool, register_read_tool
from .actions import _action_markdown, _create_action
from .common import (
    as_of_line,
    clamp_int,
    location_label,
    no_location_message,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


def _tristate(value) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "-"


def _claim_line(item) -> str:
    if isinstance(item, dict):
        status = str(item.get("status") or "unknown")
        claim = short(item.get("claim") or item.get("text") or "", 220)
        sources = item.get("source_ids") or []
        source_text = ", ".join(str(s) for s in sources[:8]) if isinstance(sources, list) else ""
        suffix = f" [{source_text}]" if source_text else ""
        return f"- ({status}) {claim}{suffix}"
    return f"- {short(str(item), 220)}"


def _action_line(item) -> str:
    if isinstance(item, dict):
        title = short(item.get("title") or item.get("category") or "Action", 140)
        rationale = short(item.get("rationale") or "", 260)
        sources = item.get("source_ids") or []
        source_text = ", ".join(str(s) for s in sources[:8]) if isinstance(sources, list) else ""
        suffix = f" [{source_text}]" if source_text else ""
        return f"- {title}: {rationale}{suffix}"
    return f"- {short(str(item), 220)}"


@register_read_tool
async def sayvors_list_ai_visibility_runs(
    location_id: str,
    status: str | None = None,
    prompt_id: str | None = None,
    limit: int = 20,
) -> str:
    """List stored AI-visibility research runs for one Google location.

    Args:
        location_id: Google location id, channel id or listing key.
        status: optional run status filter (queued, completed, failed, etc.).
        prompt_id: optional prompt id filter.
        limit: maximum rows (1-50).

    Returns:
        Markdown table of research runs with outcome flags, source counts,
        validation status and timestamps, plus the AI visibility dashboard link.
    """
    from ...ai_visibility import service as visibility_service

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 50)
    clean_status = str(status or "").strip().lower()[:24] or None
    clean_prompt = str(prompt_id or "").strip()[:36] or None
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        try:
            rows, total = await visibility_service.list_runs(
                db,
                tenant,
                channel.id,
                status=clean_status,
                prompt_id=clean_prompt,
                limit=limit,
                offset=0,
            )
        except visibility_service.OwnedChannelRequired:
            return no_location_message(location_id)
        name = location_label(channel)
    if not rows:
        return (
            f"No AI visibility runs stored for {short(name, 80)}. Request a scan with "
            "sayvors_request_ai_visibility_scan. "
            f"Dashboard: {dashboard_url('/dashboard/ai-visibility')}"
        )
    lines = [
        f"# AI visibility runs — {short(name, 80)}",
        as_of_line(),
        f"- Runs shown: {len(rows)} / {total} · Dashboard: "
        f"{dashboard_url('/dashboard/ai-visibility?channel=' + str(channel.id))}",
        "",
    ]
    lines.extend(
        table(
            [
                "run id",
                "when",
                "prompt",
                "status",
                "mentioned",
                "cited",
                "recommended",
                "incorrect",
                "sources",
                "validation",
            ],
            [
                [
                    run.id,
                    when(run.created_at),
                    short(title or run.prompt_snapshot, 50),
                    run.status,
                    _tristate(run.mentioned),
                    _tristate(run.cited),
                    _tristate(run.recommended),
                    _tristate(run.incorrect),
                    run.source_count,
                    run.validation_status,
                ]
                for run, title in rows
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_get_ai_visibility_run(run_id: str) -> str:
    """Read one AI-visibility research run with claims, sources and actions.

    Args:
        run_id: run id from sayvors_list_ai_visibility_runs.

    Returns:
        Markdown with the answer excerpt, outcome flags, validation state,
        evidence coverage, competitor mentions, claims, suggested actions and
        fetched source links. Returns a clear not-found message when absent.
    """
    from ...ai_visibility import service as visibility_service

    tenant = current_tenant()
    ident = str(run_id or "").strip()[:36]
    if not ident:
        return "Provide an AI visibility run id from sayvors_list_ai_visibility_runs."
    async with session() as db:
        run, sources = await visibility_service.get_run(db, tenant, ident)
        if run is None or not is_channel_allowed(run.channel_id):
            return f"No AI visibility run '{short(ident, 60)}' in this workspace."
        channel = await resolve_google_channel(db, tenant, run.channel_id)
        name = location_label(channel) if channel is not None else run.channel_id
    lines = [
        f"# AI visibility run — {short(name, 80)}",
        as_of_line(),
        f"- Run id: {run.id} · Status: {run.status} · Depth: {run.research_depth} · Locale: {run.locale}",
        f"- Prompt: {short(run.prompt_snapshot, 300)}",
        f"- Mentioned: {_tristate(run.mentioned)} · Cited: {_tristate(run.cited)} · "
        f"Recommended: {_tristate(run.recommended)} · Incorrect: {_tristate(run.incorrect)}",
        f"- Validation: {run.validation_status} · Sources: {run.source_count} · "
        f"Validated claims: {run.validated_claim_count} · Unsupported: {run.unsupported_claim_count}",
        f"- Created: {when(run.created_at)} · Completed: {when(run.completed_at)}",
        f"- Dashboard: {dashboard_url('/dashboard/ai-visibility?channel=' + str(run.channel_id))}",
    ]
    if run.error:
        lines.append(
            f"- Error ({short(run.failure_code or 'failed', 60)}): {short(run.error, 300)}"
        )
    if run.answer_text:
        lines.extend(["", "## Answer (excerpt)", short(run.answer_text, 1500)])
    coverage = run.evidence_coverage if isinstance(run.evidence_coverage, dict) else {}
    if coverage:
        lines.extend(["", "## Evidence coverage"])
        for key, value in list(coverage.items())[:20]:
            if isinstance(value, (list, dict)):
                rendered = json.dumps(value, ensure_ascii=False, default=str)
            else:
                rendered = str(value)
            lines.append(f"- {short(key, 60)}: {short(rendered, 240)}")
    mentions = run.competitor_mentions if isinstance(run.competitor_mentions, list) else []
    if mentions:
        lines.extend(["", "## Competitor mentions"])
        for item in mentions[:20]:
            if isinstance(item, dict):
                sources_text = ", ".join(
                    str(s) for s in (item.get("source_ids") or [])[:8]
                )
                suffix = f" [{sources_text}]" if sources_text else ""
                lines.append(
                    f"- {short(item.get('name') or '-', 100)}: "
                    f"{short(item.get('quote') or '', 260)}{suffix}"
                )
            else:
                lines.append(f"- {short(str(item), 260)}")
    claims = run.claims_json if isinstance(run.claims_json, list) else []
    if claims:
        lines.extend(["", "## Claims"])
        lines.extend(_claim_line(item) for item in claims[:20])
    actions = run.actions_json if isinstance(run.actions_json, list) else []
    if actions:
        lines.extend(["", "## Suggested actions"])
        lines.extend(_action_line(item) for item in actions[:10])
    if sources:
        lines.extend(["", "## Sources"])
        lines.extend(
            table(
                ["label", "title", "url", "fetch"],
                [
                    [
                        f"S{row.position + 1}",
                        short(row.title or "-", 70),
                        short(row.url, 120),
                        short(row.fetch_error or f"ok {row.http_status or ''}".strip(), 60),
                    ]
                    for row in sources[:20]
                ],
            )
        )
    lines.append(
        "- Note: this is grounded public-web research stored by Sayvors, not a direct measurement of ChatGPT/Gemini/Perplexity answers."
    )
    return "\n".join(lines)


@register_publish_request_tool
async def sayvors_request_ai_visibility_scan(
    location_id: str,
    prompt: str | None = None,
    prompt_id: str | None = None,
    depth: str = "quick",
    idempotency_key: str | None = None,
) -> str:
    """Request approval to run one AI-visibility research scan.

    Args:
        location_id: Google location id, channel id or listing key.
        prompt: customer question/prompt to research (3-1000 chars). Omit when
            passing prompt_id.
        prompt_id: existing prompt id from the AI visibility prompt library.
        depth: "quick" or "deep" research depth (default "quick").
        idempotency_key: optional request idempotency key.

    Returns:
        Markdown with request id, approval link and status. Nothing is queued
        until a human with ai.edit approves, unless workspace Auto Pilot is
        enabled for AI visibility scans. Entitlement, monthly research quota and
        AI credit balance are re-checked at approval execution.
    """
    from ...ai_visibility import service as visibility_service

    tenant = current_tenant()
    clean_depth = str(depth or "quick").strip().lower()[:16]
    if clean_depth not in ("quick", "deep"):
        return "depth must be 'quick' or 'deep'."
    clean_prompt = str(prompt or "").strip()
    clean_prompt_id = str(prompt_id or "").strip()[:36] or None
    if not clean_prompt and not clean_prompt_id:
        return "Provide prompt text or an existing prompt_id."
    if clean_prompt and not (3 <= len(clean_prompt) <= 1000):
        return "prompt must be between 3 and 1000 characters."
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if channel.status != "active":
            return (
                f"Google location is not active (status: {channel.status}); "
                "reconnect Google first."
            )
        prompt_label = ""
        if clean_prompt_id:
            existing_prompt = await visibility_service.get_prompt(
                db, tenant, clean_prompt_id
            )
            if (
                existing_prompt is None
                or existing_prompt.channel_id != channel.id
            ):
                return (
                    f"No AI visibility prompt '{short(clean_prompt_id, 60)}' "
                    "for this location."
                )
            if not existing_prompt.is_active:
                return "That AI visibility prompt is archived/inactive; choose another or pass prompt text."
            clean_prompt = ""
            prompt_label = existing_prompt.title
        else:
            prompt_label = clean_prompt.splitlines()[0][:120]
        try:
            await visibility_service.mcp_scan_preflight(db, tenant, clean_depth)
        except visibility_service.ResearchFeatureDisabled as exc:
            return f"AI visibility scan unavailable: {exc}"
        except visibility_service.ResearchQuotaExceeded as exc:
            return f"AI visibility scan unavailable: {exc}"
        except visibility_service.ResearchCreditsUnavailable as exc:
            return f"AI visibility scan unavailable: {exc}"
        except visibility_service.InsufficientResearchCredits:
            return (
                "AI visibility scan unavailable: insufficient AI credits. "
                "Top up the workspace balance in Billing first."
            )
        except ValueError as exc:
            return f"AI visibility scan unavailable: {exc}"
        label = location_label(channel)
        listing_id = str(
            channel.listing_key or channel.platform_user_id or channel.id
        )
        payload = {
            "title": f"Run AI visibility scan — {short(label, 60)} · {short(prompt_label, 60)}",
            "text": (
                f"Queue one AI visibility research run for {label}.\n"
                f"- Prompt: {clean_prompt or prompt_label}\n"
                f"- Depth: {clean_depth}\n"
                "- Cost: uses AI credits and one monthly research run."
            ),
            "prompt": clean_prompt or None,
            "prompt_id": clean_prompt_id,
            "depth": clean_depth,
            "location_id": listing_id,
            "citations": [
                f"Location: {label} · channel id: {channel.id} · Google location id: {listing_id}",
                "Results are stored in Sayvors and exposed by sayvors_list_ai_visibility_runs / sayvors_get_ai_visibility_run.",
            ],
            "warnings": [
                "Nothing has run yet. Approving queues the research job through the existing AI visibility pipeline.",
                "AI credits and the plan's monthly quick/deep research quota are re-checked at execution; failures are visible on the approval row.",
                "Research uses grounded public-web evidence, not direct ChatGPT/Gemini/Perplexity measurement.",
                "No Google Business Profile data is changed and no email is sent.",
            ],
        }
        target = {"channel_id": channel.id}
        try:
            row, created = await _create_action(
                db,
                tenant,
                kind="ai_visibility_scan",
                target=target,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Action request not created: {exc}"
        return _action_markdown(row, created)
