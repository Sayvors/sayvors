"""Sayvors Guard MCP tools: monitor status, change history, restore requests.

Read tools are tenant-scoped and bounded. Restore is always approval-gated:
``sayvors_request_guard_restore`` creates an executable request in the same
approval queue as every other MCP action; nothing is written to Google until
a human with ``locations.manage`` approves (or workspace MCP Auto Pilot is
explicitly enabled and auto-approves it).
"""
from __future__ import annotations

from sqlalchemy import select

from ..auth import current_credential, current_tenant
from ..scope import (
    allowed_channel_ids,
    channel_out_of_scope_message,
    is_channel_allowed,
)
from ..tooling import (
    register_publish_request_tool,
    register_read_tool,
    register_write_tool,
)
from .common import (
    as_of_line,
    clamp_int,
    escape_cell,
    no_location_message,
    short,
    table,
    when,
)


def _when(value) -> str:
    return when(value) if value else "-"


def _detected_by(value) -> str:
    return {
        "manual": "manual (UI)",
        "mcp": "MCP",
        "scheduled": "scheduled",
    }.get(str(value or "").lower(), str(value or "-"))


def _perf_line(performance: dict | None) -> str:
    if not isinstance(performance, dict) or not performance.get("available"):
        return "-"
    totals = performance.get("totals")
    if not isinstance(totals, dict):
        return "-"
    return (
        f"{int(totals.get('impressions_maps') or 0):,} map views · "
        f"{int(totals.get('calls') or 0):,} calls · "
        f"{int(totals.get('website_clicks') or 0):,} clicks · "
        f"{int(totals.get('directions') or 0):,} directions"
    )


@register_read_tool
async def sayvors_guard_status(
    location_id: str | None = None,
    limit: int = 50,
) -> str:
    """Sayvors Guard monitoring status: last check, open changes, metrics.

    Args:
        location_id: optional Google location id, channel id or listing key.
        limit: maximum locations to list when location_id is omitted (1-100).

    Returns:
        Markdown: monitored Google Business Profiles with last check, next
        check, open change count, last error and latest performance summary.
    """
    from ...guard import service as guard_service
    from .common import session

    tenant = current_tenant()
    limit = clamp_int(limit, 50, 1, 100)
    async with session() as db:
        if location_id:
            channel = await guard_service.resolve_owned_channel(
                db, tenant, location_id
            )
            if channel is None or not is_channel_allowed(channel.id):
                return (
                    channel_out_of_scope_message(location_id)
                    if channel is not None
                    else no_location_message(location_id)
                )
            summary = await guard_service.location_summary(db, tenant, channel)
            changes, total = await guard_service.list_changes(
                db,
                tenant,
                channel_id=channel.id,
                days=365,
                include_acknowledged=True,
                include_restored=True,
                limit=10,
            )
            lines = [
                f"# Sayvors Guard — {escape_cell(summary['name'])}",
                as_of_line(),
                f"- Channel id: {summary['channel_id']} · Location id: {summary['location_id']}",
                f"- Monitoring: {'ON' if summary['monitor_enabled'] else 'PAUSED'} · Status: {summary['status']}",
                f"- Last checked: {_when(summary['last_checked_at'])} · Next check: {_when(summary['next_check_at'])}",
                f"- Last changed: {_when(summary['last_changed_at'])} · Open changes: {summary['open_changes']} (total {summary['change_count']})",
            ]
            if summary.get("last_error"):
                lines.append(
                    f"- Last error ({summary['consecutive_failures']} consecutive): "
                    f"{short(summary['last_error'], 240)}"
                )
            perf = (
                _perf_line(summary.get("performance"))
                if summary.get("performance")
                else "no performance snapshot yet"
            )
            lines.append(f"- Performance (last 7d): {perf}")
            if changes:
                lines.extend(["", "## Recent changes"])
                lines.extend(
                    table(
                        ["id", "when", "field", "previous", "current", "status"],
                        [
                            [
                                row.id,
                                _when(row.detected_at),
                                row.label,
                                short(str(row.old_value), 50),
                                short(str(row.new_value), 50),
                                "restored"
                                if row.restored_at
                                else ("acknowledged" if row.acknowledged_at else "open"),
                            ]
                            for row in changes
                        ],
                    )
                )
            else:
                lines.extend(["", "No Guard changes recorded yet."])
            return "\n".join(lines)

        allowed = allowed_channel_ids()
        if allowed is not None:
            all_items, _ = await guard_service.list_locations(
                db, tenant, limit=200, offset=0
            )
            items = [
                item
                for item in all_items
                if is_channel_allowed(item["channel_id"])
            ][:limit]
            total = len(items)
        else:
            items, total = await guard_service.list_locations(
                db, tenant, limit=limit, offset=0
            )
        if not items:
            return "No Google locations are connected in this workspace yet."
        rows = [
            [
                item["channel_id"],
                item["name"],
                "on" if item["monitor_enabled"] else "paused",
                _when(item["last_checked_at"]),
                item["open_changes"],
                short(item["last_error"] or "-", 60),
            ]
            for item in items
        ]
        monitored = sum(1 for item in items if item["monitor_enabled"])
        open_total = sum(item["open_changes"] for item in items)
        lines = [
            "# Sayvors Guard status",
            as_of_line(),
            f"- Locations shown: {len(items)} / {total} · monitoring enabled: {monitored} · open changes: {open_total}",
            "",
        ]
        lines.extend(
            table(
                ["channel id", "location", "monitor", "last check", "open changes", "last error"],
                rows,
            )
        )
        return "\n".join(lines)


@register_read_tool
async def sayvors_guard_performance_history(
    location_id: str | None = None,
    days: int = 30,
) -> str:
    """Historical daily Google performance metrics stored for a location.

    Args:
        location_id: optional Google location id, channel id or listing key.
            Omit to aggregate all locations in the workspace.
        days: lookback window in days (1-90, default 30).

    Returns:
        Markdown with totals and a daily table of map views, search views,
        calls, website clicks and direction requests from persisted
        ``location_daily_metrics`` rows.
    """
    from ...guard import service as guard_service
    from .common import session

    tenant = current_tenant()
    days = clamp_int(days, 30, 1, 90)
    async with session() as db:
        scope_channel_id = None
        label = "All locations"
        if location_id:
            channel = await guard_service.resolve_owned_channel(
                db, tenant, location_id
            )
            if channel is None or not is_channel_allowed(channel.id):
                return (
                    channel_out_of_scope_message(location_id)
                    if channel is not None
                    else no_location_message(location_id)
                )
            scope_channel_id = channel.id
            label = channel.display_name or channel.id
        elif allowed_channel_ids() is not None:
            return (
                "This MCP connection is restricted to selected locations: pass "
                "location_id (use sayvors_list_locations) to read Guard performance "
                "history for an allowed location."
            )
        history = await guard_service.performance_history(
            db, tenant, channel_id=scope_channel_id, days=days
        )
    lines = [
        f"# Guard performance history — {escape_cell(label)}",
        as_of_line(),
        f"- Window: {history['start_date']} → {history['end_date']} ({days}d) · Source: {history['source']}",
    ]
    if not history["has_data"]:
        lines.extend(
            [
                "",
                "No persisted Google performance metrics in this window yet.",
            ]
        )
        return "\n".join(lines)
    totals = history["totals"]
    lines.append(
        "- Totals: "
        f"{totals['impressions_maps']:,} map views · "
        f"{totals['impressions_search']:,} search views · "
        f"{totals['calls']:,} calls · "
        f"{totals['website_clicks']:,} website clicks · "
        f"{totals['directions']:,} directions"
    )
    lines.extend(["", "## Daily"])
    lines.extend(
        table(
            ["date", "map views", "search views", "calls", "clicks", "directions"],
            [
                [
                    item["date"],
                    item["impressions_maps"],
                    item["impressions_search"],
                    item["calls"],
                    item["website_clicks"],
                    item["directions"],
                ]
                for item in history["items"]
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_guard_changes(
    location_id: str | None = None,
    field: str | None = None,
    days: int = 30,
    include_restored: bool = False,
    limit: int = 30,
) -> str:
    """List detected Google Business Profile changes from Sayvors Guard.

    Args:
        location_id: optional Google location id, channel id or listing key.
        field: optional canonical field key (hours, title, phone_primary, ...).
        days: lookback window in days (1-365).
        include_restored: include changes already restored (default false).
        limit: maximum rows (1-100).

    Returns:
        Markdown table with change ids, timestamps, where the check came from
        (scheduled, manual UI or MCP), field, readable previous/current values
        and whether a field can be restored via approval.
    """
    from ...guard import service as guard_service
    from .common import session

    tenant = current_tenant()
    days = clamp_int(days, 30, 1, 365)
    limit = clamp_int(limit, 30, 1, 100)
    async with session() as db:
        allowed = allowed_channel_ids()
        resolved_channel_id = None
        if location_id:
            channel = await guard_service.resolve_owned_channel(
                db, tenant, location_id
            )
            if channel is None or not is_channel_allowed(channel.id):
                return (
                    channel_out_of_scope_message(location_id)
                    if channel is not None
                    else no_location_message(location_id)
                )
            resolved_channel_id = channel.id
        if allowed is not None and resolved_channel_id is None:
            rows, total = await guard_service.list_changes(
                db,
                tenant,
                channel_ids=sorted(allowed),
                field=field,
                days=days,
                include_acknowledged=True,
                include_restored=bool(include_restored),
                limit=limit,
                offset=0,
            )
        else:
            rows, total = await guard_service.list_changes(
                db,
                tenant,
                location_id=location_id,
                field=field,
                days=days,
                include_acknowledged=True,
                include_restored=bool(include_restored),
                limit=limit,
                offset=0,
            )
        if not rows:
            return (
                f"No Guard changes found in the last {days} days"
                + (f" for location {location_id}." if location_id else ".")
            )
        lines = [
            "# Sayvors Guard changes",
            as_of_line(),
            f"- Showing {len(rows)} of {total} changes in the last {days} days",
            "",
        ]
        lines.extend(
            table(
                [
                    "change id",
                    "when",
                    "detected by",
                    "location",
                    "field",
                    "previous",
                    "current",
                    "status",
                ],
                [
                    [
                        row.id,
                        _when(row.detected_at),
                        _detected_by(row.source),
                        row.location_id,
                        row.label,
                        short(
                            guard_service.guard_fields.value_preview(
                                row.old_value
                            ),
                            55,
                        ),
                        short(
                            guard_service.guard_fields.value_preview(
                                row.new_value
                            ),
                            55,
                        ),
                        "restored"
                        if row.restored_at
                        else (
                            "restorable via approval"
                            if guard_service.guard_fields.change_restorable(
                                row.field, row.old_value
                            )
                            else "history only"
                        ),
                    ]
                    for row in rows
                ],
            )
        )
        return "\n".join(lines)


@register_write_tool
async def sayvors_monitor_location(
    location_id: str,
    enabled: bool = True,
) -> str:
    """Enable or pause Sayvors Guard monitoring for one Google location.

    Args:
        location_id: Google location id, channel id or listing key.
        enabled: True to monitor twice daily, False to pause.

    Returns:
        Confirmation with the location's updated monitoring state.
    """
    from ...guard import service as guard_service
    from .common import session

    tenant = current_tenant()
    async with session() as db:
        channel = await guard_service.resolve_owned_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        if not is_channel_allowed(channel.id):
            return channel_out_of_scope_message(location_id)
        state = await guard_service.set_monitoring(
            db, tenant, channel.id, bool(enabled)
        )
        if state is None:
            return no_location_message(location_id)
        summary = await guard_service.location_summary(db, tenant, channel)
    name = summary["name"] if summary else location_id
    return (
        f"Sayvors Guard monitoring is now {'ON' if enabled else 'PAUSED'} "
        f"for {escape_cell(name)} ({escape_cell(location_id)})."
    )


@register_write_tool
async def sayvors_check_guard_now(
    location_id: str,
) -> str:
    """Run one live Sayvors Guard check for a Google location now.

    Captures the live Google Business Profile snapshot, compares it with the
    stored baseline, records field-level changes and sends the normal change
    notifications. Use sayvors_guard_status or sayvors_list_guard_changes to
    review the result. Shares the workspace limit of 30 manual checks per hour.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations or sayvors_guard_status.

    Returns:
        Markdown with the check result (baseline saved, changed fields or
        concurrent check), last checked time and latest 7-day performance.
    """
    from ...auth.rate_limit import rate_limit
    from ...guard import service as guard_service
    from .common import session

    tenant = current_tenant()
    if not await rate_limit(
        f"guard:check:{tenant}", 30, 3600, fail_closed=True
    ):
        return (
            "Guard manual check limit reached (30 checks per hour for this "
            "workspace). Try again later."
        )
    async with session() as db:
        channel = await guard_service.resolve_owned_channel(
            db, tenant, location_id
        )
        if channel is None:
            return no_location_message(location_id)
        if not is_channel_allowed(channel.id):
            return channel_out_of_scope_message(location_id)
        name = channel.display_name or channel.listing_key or channel.id
        if channel.status != "active":
            return (
                f"Google connection for {escape_cell(name)} is not active "
                f"(status: {channel.status}); reconnect Google first."
            )
        try:
            out = await guard_service.capture_channel(
                db, channel, source="mcp"
            )
        except Exception as exc:  # noqa: BLE001 - provider failure shown to caller
            return (
                f"Guard check failed for {escape_cell(name)}: "
                f"{short(str(exc), 300)}"
            )
        lines = [
            f"# Sayvors Guard check — {escape_cell(name)}",
            as_of_line(),
            (
                f"- Channel id: {channel.id} · Location id: "
                f"{out.get('location_id') or guard_service.location_id_of(channel)}"
            ),
        ]
        if out.get("concurrent"):
            lines.append(
                "- Another check finished while this one was running; no "
                "duplicate alert was recorded."
            )
        elif out.get("baseline"):
            lines.append(
                "- Baseline saved. Future checks alert on field changes."
            )
        else:
            changed = int(out.get("changed") or 0)
            lines.append(f"- Changed fields: {changed}")
            labels = out.get("labels") or out.get("fields") or []
            if labels:
                lines.append(
                    "- " + ", ".join(short(str(label), 60) for label in labels[:30])
                )
        lines.append(f"- Last checked: {_when(out.get('last_checked_at'))}")
        perf = out.get("performance")
        if isinstance(perf, dict) and perf.get("available"):
            lines.append(f"- Performance (last 7d): {_perf_line(perf)}")
        return "\n".join(lines)


@register_write_tool
async def sayvors_acknowledge_guard_changes(
    change_ids: list[str],
) -> str:
    """Mark Sayvors Guard changes as seen while keeping them in history.

    Acknowledging clears them from the open-change count. History is kept and
    restorable changes can still be selected for an approval-gated restore.

    Args:
        change_ids: Guard change ids from sayvors_list_guard_changes
            (1-100 ids, all from this workspace).

    Returns:
        Confirmation with how many changes were newly acknowledged.
    """
    from ...guard import service as guard_service
    from .common import session

    tenant = current_tenant()
    ids = [str(cid).strip() for cid in (change_ids or []) if str(cid).strip()]
    if not ids:
        return "Provide at least one Guard change id."
    if len(ids) > 100:
        return "At most 100 Guard changes can be acknowledged at once."
    async with session() as db:
        if allowed_channel_ids() is not None:
            from ...guard.models import GuardChange

            rows = (
                await db.execute(
                    select(GuardChange).where(
                        GuardChange.tenant_id == tenant,
                        GuardChange.id.in_(ids),
                    )
                )
            ).scalars().all()
            ids = [row.id for row in rows if is_channel_allowed(row.channel_id)]
            if not ids:
                return "No unacknowledged Guard changes matched the provided ids."
        try:
            count = await guard_service.acknowledge_changes(
                db, tenant, ids, None
            )
        except ValueError as exc:
            return f"Guard changes not acknowledged: {exc}"
    if count:
        return (
            f"Acknowledged {count} Guard change(s). They stay in history and "
            "restorable changes can still be requested for restore."
        )
    return "No unacknowledged Guard changes matched the provided ids."


@register_publish_request_tool
async def sayvors_request_guard_restore(
    change_ids: list[str],
    idempotency_key: str | None = None,
) -> str:
    """Request approval to restore previous Google Business Profile values.

    Args:
        change_ids: Guard change ids from sayvors_list_guard_changes, for one
            location (1-20 fields; one change per field).
        idempotency_key: optional key; replaying it returns the same request.

    Returns:
        Markdown with request id, approval link and preview. Nothing is written
        to Google until a human with locations.manage approves (unless the
        workspace explicitly enabled MCP Auto Pilot, which executes it through
        the same approval executor).
    """
    from ...guard import service as guard_service
    from .. import autopilot
    from ..approvals import KIND_LABELS, decode_payload
    from .common import session

    tenant = current_tenant()
    ids = [str(cid).strip() for cid in (change_ids or []) if str(cid).strip()]
    if not ids:
        return "Provide at least one Guard change id."
    if len(ids) > 20:
        return "At most 20 Guard changes can be restored in one request."
    cred = current_credential()
    if cred is None:
        actor_kind, actor_id, client_id = "mcp", None, None
    else:
        actor_kind, actor_id, client_id = (
            cred.kind or "mcp",
            cred.credential_id,
            cred.client_id,
        )
    async with session() as db:
        if allowed_channel_ids() is not None:
            from ...guard.models import GuardChange

            rows = (
                await db.execute(
                    select(GuardChange).where(
                        GuardChange.tenant_id == tenant,
                        GuardChange.id.in_(ids),
                    )
                )
            ).scalars().all()
            if any(not is_channel_allowed(row.channel_id) for row in rows):
                return (
                    "Some selected Guard changes are outside this MCP "
                    "connection's location scope."
                )
        try:
            row, created = await guard_service.create_restore_request(
                db,
                tenant_id=tenant,
                change_ids=ids,
                actor_kind=actor_kind,
                actor_id=actor_id,
                actor_client_id=client_id,
                idempotency_key=idempotency_key,
            )
        except ValueError as exc:
            return f"Guard restore request not created: {exc}"
        if (
            created
            and row.execution_kind is not None
            and await autopilot.auto_approve_enabled(db, tenant, "guard_restore")
        ):
            queued_row = await autopilot.auto_approve_and_execute(
                db, tenant_id=tenant, request_id=row.id
            )
            if queued_row is not None:
                row = queued_row
        payload = decode_payload(row.payload_encrypted)

    lines = [
        f"# Guard restore request — {KIND_LABELS.get(row.kind, row.kind)}",
        as_of_line(),
        f"- Request id: {row.id} · Status: {row.status} · Approval link: /dashboard/approvals/{row.id}",
    ]
    if not created:
        lines.append("- Existing request returned (idempotent replay).")
    if payload.get("title"):
        lines.append(f"- Title: {short(payload['title'], 160)}")
    sections = payload.get("sections") or []
    if sections:
        lines.extend(["", "## Fields to restore"])
        for section in sections[:20]:
            if isinstance(section, dict):
                lines.append(
                    f"- {section.get('title') or 'Field'}: {short(section.get('text') or '', 300)}"
                )
    warnings = payload.get("warnings") or []
    if warnings:
        lines.extend(["", "## Important"])
        lines.extend(f"- {short(item, 240)}" for item in warnings)
    if row.status == "executed":
        result = row.result_ref if isinstance(row.result_ref, dict) else {}
        lines.extend(["", "## Result", "- Executed via workspace MCP Auto Pilot."])
        if result.get("summary"):
            lines.append(f"- {short(result['summary'], 500)}")
    elif row.status == "failed":
        lines.extend(
            [
                "",
                "## Result",
                f"- Execution failed: {short(row.error or 'unknown error', 500)}",
            ]
        )
    elif row.status in ("queued", "executing"):
        auto = "Auto Pilot" in str(row.decision_note or "")
        lines.extend(
            [
                "",
                "## Result",
                (
                    "- Approved via workspace MCP Auto Pilot and queued for background execution."
                    if auto
                    else "- Approved and queued for background execution."
                ),
                f"- The unified jobs worker runs it with the same policy checks; track status at /dashboard/approvals/{row.id}.",
            ]
        )
    else:
        lines.extend(
            [
                "",
                (
                    "- Nothing has been changed on Google yet. Approving this request "
                    "in Sayvors restores the selected fields through the Locations pipeline."
                ),
            ]
        )
    return "\n".join(lines)
