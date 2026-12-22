"""MCP read tools: integrations, locations, health, daily brief, alerts, team."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from ..auth import current_tenant
from ..links import dashboard_url
from ..scope import allowed_channel_ids, apply_channel_scope, filter_facts_for_scope
from ..tooling import register_read_tool
from ..widgets import widget_text
from .common import (
    as_of_line,
    as_utc,
    clamp_int,
    location_label,
    mask_contact,
    metadata,
    no_location_message,
    now_utc,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)

_PLATFORM_CAPABILITIES = {
    "google_reviews": "profile, reviews, replies, posts, performance",
    "whatsapp": "inbox, AI replies, templates, QR",
    "instagram": "inbox, comments, posts",
    "facebook": "inbox, comments, posts",
    "x": "inbox, mentions",
    "linkedin": "channel",
    "telegram": "channel",
}


async def _tenant_user_ids(db, tenant: str) -> list[str]:
    from ...users.models import User

    rows = (
        await db.execute(select(User.id).where(User.tenant_id == tenant))
    ).scalars().all()
    return sorted({tenant, *[str(r) for r in rows]})


@register_read_tool
async def sayvors_list_integrations(
    platform: str | None = None, limit: int = 25
) -> str:
    """Every connected integration in this workspace: channels, Meta, Foodics.

    Args:
        platform: optional filter - google, google_reviews, whatsapp,
            instagram, facebook, x, foodics, linkedin, telegram.
        limit: maximum channel rows (1-100).

    Returns:
        Markdown sections: connected channels with ids/status/capabilities,
        Meta connections with assets and token expiry, Foodics connection.
    """
    from ...channels.meta.models import MetaAsset, MetaConnection
    from ...channels.models import Channel
    from ...integrations.foodics.models import PosBranchLink, PosConnection

    tenant = current_tenant()
    limit = clamp_int(limit, 25, 1, 100)
    wanted = (platform or "").strip().lower()
    if wanted in ("google", "gbp", "google_business", "google_business_profile"):
        wanted = "google_reviews"

    async with session() as db:
        stmt = apply_channel_scope(
            select(Channel).where(Channel.user_id == tenant), Channel.id
        )
        if wanted and wanted != "foodics":
            stmt = stmt.where(Channel.platform == wanted)
        channels = list(
            (
                await db.execute(
                    stmt.order_by(Channel.platform, Channel.created_at).limit(limit + 1)
                )
            ).scalars().all()
        )
        connections = (
            await db.execute(
                select(MetaConnection)
                .where(MetaConnection.tenant_id == tenant)
                .order_by(MetaConnection.provider)
            )
        ).scalars().all()
        assets = (
            await db.execute(
                select(MetaAsset)
                .where(MetaAsset.tenant_id == tenant)
                .order_by(MetaAsset.provider, MetaAsset.asset_type)
            )
        ).scalars().all()
        pos_conn = (
            await db.execute(
                select(PosConnection).where(
                    PosConnection.tenant_id == tenant,
                    PosConnection.provider == "foodics",
                )
            )
        ).scalar_one_or_none()
        pos_links: list = []
        if pos_conn is not None:
            pos_links = list(
                (
                    await db.execute(
                        select(PosBranchLink).where(
                            PosBranchLink.connection_id == pos_conn.id
                        )
                    )
                ).scalars().all()
            )

    lines = ["# Integrations", as_of_line(), "", "## Channels"]
    if not channels:
        lines.append("- none")
    else:
        rows = []
        for ch in channels[:limit]:
            meta = metadata(ch)
            mapping = (
                str(meta.get("location_id") or ch.listing_key or "-")
                if ch.platform == "google_reviews"
                else short(meta.get("name") or meta.get("username") or "-", 40)
            )
            rows.append(
                [
                    ch.platform,
                    location_label(ch),
                    ch.id,
                    ch.status,
                    ch.platform_user_id or "-",
                    mapping,
                    _PLATFORM_CAPABILITIES.get(ch.platform, "connected"),
                ]
            )
        lines.extend(
            table(
                ["Platform", "Name", "Channel id", "Status", "External id", "Mapping", "Capabilities"],
                rows,
            )
        )
        if len(channels) > limit:
            lines.append(f"- showing {limit} channels; narrow with platform")

    scoped = allowed_channel_ids() is not None
    lines.extend(["", "## Meta connections"])
    if scoped:
        lines.append("- hidden for a location-scoped MCP connection")
    elif wanted in ("", "whatsapp", "facebook", "instagram"):
        by_connection: dict[str, list] = {}
        for asset in assets:
            by_connection.setdefault(asset.connection_id, []).append(asset)
        visible = [
            conn for conn in connections
            if (not wanted or conn.provider == wanted)
        ]
        if not visible:
            lines.append("- none")
        else:
            now = now_utc()
            rows = []
            for conn in visible[:20]:
                conn_assets = by_connection.get(conn.id, [])
                asset_text = ", ".join(
                    f"{a.asset_type}:{a.name or a.username or a.phone or a.external_asset_id}"
                    for a in conn_assets[:6]
                ) or "no assets"
                expiry = "-"
                if conn.token_expires_at is not None:
                    deadline = as_utc(conn.token_expires_at)
                    expiry = when(deadline)
                    if deadline is not None and deadline <= now + timedelta(days=7):
                        expiry += " (expiring soon)"
                rows.append(
                    [
                        conn.provider,
                        conn.status,
                        conn.meta_business_id or "-",
                        asset_text,
                        expiry,
                        when(conn.last_validated_at),
                    ]
                )
            lines.extend(
                table(
                    ["Provider", "Status", "Business", "Assets", "Token expiry", "Last validated"],
                    rows,
                )
            )

    if wanted in ("", "foodics"):
        lines.extend(["", "## Foodics POS"])
        if scoped:
            lines.append("- hidden for a location-scoped MCP connection")
        elif pos_conn is None:
            lines.append("- not connected")
        else:
            mapped = sum(1 for link in pos_links if link.channel_id)
            lines.append(
                f"- Status: {pos_conn.status} · Business: {pos_conn.business_name or '-'}"
            )
            lines.append(
                f"- Branches: {len(pos_links)} synced, {mapped} mapped to Sayvors locations"
            )
            lines.append(f"- Last sync: {when(pos_conn.last_sync_at)}")
            if pos_conn.last_error:
                lines.append(f"- Last error: {short(pos_conn.last_error, 160)}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_get_location_context(location_id: str) -> str:
    """One branch's full context: facts, verification, channels, Foodics, topics.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations.

    Returns:
        Markdown sections with business facts, verification state, the public
        Sayvors review link, connected channels, Foodics mapping, services,
        reply automation and recent review themes.
    """
    from ...analytics.models import ReviewInsight
    from ...analytics.review_requests import review_share_link_for_channel
    from ...channels.models import (
        AutoReplyConfig,
        BusinessService,
        Channel,
        VerificationRecord,
        ReviewReply,
    )
    from ...integrations.foodics.models import PosBranchLink, PosConnection
    from ...profile.facts_store import get_facts, render_core
    from ...profile.facts_tool import render_topic
    from ...tickets.models import Ticket

    tenant = current_tenant()
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        facts = await filter_facts_for_scope(
            db, tenant, await get_facts(db, tenant)
        )
        verification = (
            await db.execute(
                select(VerificationRecord).where(
                    VerificationRecord.channel_id == channel.id
                )
            )
        ).scalar_one_or_none()
        all_channels = (
            await db.execute(
                apply_channel_scope(
                    select(Channel).where(Channel.user_id == tenant), Channel.id
                )
            )
        ).scalars().all()
        services = (
            await db.execute(
                select(BusinessService)
                .where(
                    BusinessService.channel_id == channel.id,
                    BusinessService.declared.is_(True),
                )
                .order_by(BusinessService.name)
                .limit(50)
            )
        ).scalars().all()
        automation = (
            await db.execute(
                select(AutoReplyConfig).where(
                    AutoReplyConfig.channel_id == channel.id
                )
            )
        ).scalar_one_or_none()
        pos_conn = (
            await db.execute(
                select(PosConnection).where(
                    PosConnection.tenant_id == tenant,
                    PosConnection.provider == "foodics",
                )
            )
        ).scalar_one_or_none()
        pos_links = []
        if pos_conn is not None:
            pos_links = list(
                (
                    await db.execute(
                        select(PosBranchLink).where(
                            PosBranchLink.connection_id == pos_conn.id
                        )
                    )
                ).scalars().all()
            )
        since = now_utc() - timedelta(days=90)
        reviews = list(
            (
                await db.execute(
                    select(ReviewInsight).where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.removed_at.is_(None),
                        ReviewInsight.created_at >= since,
                    )
                )
            ).scalars().all()
        )
        pending_replies = (
            await db.execute(
                select(func.count(ReviewReply.id)).where(
                    ReviewReply.channel_id == channel.id,
                    ReviewReply.status == "pending_approval",
                )
            )
        ).scalar_one()
        open_tickets = (
            await db.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.tenant_id == tenant,
                    Ticket.channel_id == channel.id,
                    Ticket.status.in_(("open", "acknowledged")),
                )
            )
        ).scalar_one()

    loc_id = metadata(channel).get("location_id") or channel.listing_key or "-"
    public_review_link = review_share_link_for_channel(channel) or "-"
    lines = [
        f"# Location context — {location_label(channel)}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {loc_id}",
        f"- Status: {channel.status} · Pending reply approvals: {int(pending_replies or 0)} · Open tickets: {int(open_tickets or 0)}",
        f"- Public review link (shareable, no login): {public_review_link}",
        "",
        "## Business facts",
    ]
    if facts:
        parts = []
        for topic in ("contact", "hours", "locations"):
            try:
                slice_text = render_topic(facts, topic)
            except Exception:  # noqa: BLE001 - a facts slice must not break context
                slice_text = ""
            if slice_text:
                parts.append(slice_text)
        text = "\n".join(parts) or render_core(facts)
        lines.append(text[:1200] + ("…" if len(text) > 1200 else ""))
    else:
        lines.append("- no business facts stored yet")

    lines.extend(["", "## Verification"])
    if verification is None:
        lines.append("- no verification record (check Google verification state)")
    else:
        lines.append(
            f"- Status: {verification.status} · Method: {verification.method or '-'} · Attempts: {verification.attempts}"
        )
        lines.append(
            f"- Requested: {when(verification.requested_at)} · Verified: {when(verification.verified_at)}"
        )

    lines.extend(["", "## Connected channels"])
    by_platform: dict[str, list[str]] = {}
    for row in all_channels:
        by_platform.setdefault(row.platform, []).append(row.status)
    if by_platform:
        lines.append(
            "- "
            + " · ".join(
                f"{plat}: {len(statuses)} ({sum(1 for s in statuses if s == 'active')} active)"
                for plat, statuses in sorted(by_platform.items())
            )
        )
    else:
        lines.append("- none")

    lines.extend(["", "## Foodics"])
    if pos_conn is None:
        lines.append("- Foodics not connected")
    else:
        mapped = [link for link in pos_links if link.channel_id == channel.id]
        lines.append(f"- Connection: {pos_conn.status} · {pos_conn.business_name or '-'}")
        if mapped:
            for link in mapped:
                lines.append(
                    f"- Branch: {link.foodics_branch_name or '-'} ({link.foodics_branch_id})"
                )
        else:
            lines.append("- This location is not mapped to a Foodics branch")

    lines.extend(["", "## Services"])
    offered = [s.name for s in services if s.is_offered]
    not_offered = [s.name for s in services if not s.is_offered]
    lines.append(
        "- Offered: " + (", ".join(offered[:20]) if offered else "none recorded")
    )
    if not_offered:
        lines.append("- Not offered: " + ", ".join(not_offered[:10]))
    if not offered and not not_offered:
        lines.append(
            "- Declare services with sayvors_request_services_update (see sayvors_list_services)."
        )

    lines.extend(["", "## Review automation"])
    if automation is None:
        lines.append("- no auto-reply config")
    else:
        lines.append(
            f"- Enabled: {'yes' if automation.enabled else 'no'} · Approval mode: {automation.approval_mode} · "
            f"Auto-post at: {automation.min_rating_auto}★+ · Language: {automation.reply_language} · Dialect: {automation.dialect}"
        )
        lines.append(
            f"- Handoff link: {'on' if automation.handoff_link_enabled else 'off'} · Last polled: {when(automation.last_polled_at)}"
        )

    lines.extend(["", "## Recent review themes (90 days)"])
    if not reviews:
        lines.append("- no reviews in the last 90 days")
    else:
        avg = sum(r.rating for r in reviews) / len(reviews)
        topics: dict[str, int] = {}
        for review in reviews:
            for item in review.topics or []:
                name = str((item or {}).get("name") or "").strip()
                if name:
                    topics[name] = topics.get(name, 0) + 1
        top = ", ".join(
            f"{name} ({count})"
            for name, count in sorted(topics.items(), key=lambda p: (-p[1], p[0]))[:6]
        )
        lines.append(
            f"- {len(reviews)} reviews · average {avg:.2f}/5 · top topics: {top or 'none tagged'}"
        )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_services(
    location_id: str, include_suggested: bool = False
) -> str:
    """List a Google location's declared services and optional Google suggestions.

    Args:
        location_id: Google location id, channel id or listing key from
            sayvors_list_locations.
        include_suggested: include undeclared Google catalogue service types
            (they are not published until declared).

    Returns:
        Markdown table of declared services (service id, name, category,
        offered, source, description) plus optional suggested catalogue rows.
        Use sayvors_request_services_update to request a replacement list.
    """
    from ...channels.models import BusinessService

    tenant = current_tenant()
    async with session() as db:
        channel = await resolve_google_channel(db, tenant, location_id)
        if channel is None:
            return no_location_message(location_id)
        rows = list(
            (
                await db.execute(
                    select(BusinessService)
                    .where(BusinessService.channel_id == channel.id)
                    .order_by(BusinessService.declared.desc(), BusinessService.name)
                    .limit(200)
                )
            ).scalars().all()
        )
    declared = [row for row in rows if bool(row.declared)]
    suggested = [row for row in rows if not bool(row.declared)]
    loc_id = metadata(channel).get("location_id") or channel.listing_key or channel.id
    lines = [
        f"# Services — {location_label(channel)}",
        as_of_line(),
        f"- Channel id: {channel.id} · Google location id: {loc_id} · Declared: {len(declared)}",
        "",
        "## Declared services",
    ]
    if not declared:
        lines.append("- none declared")
    else:
        lines.extend(
            table(
                ["Service id", "Name", "Category", "Offered", "Source", "Description"],
                [
                    [
                        row.id,
                        short(row.name, 80),
                        short(row.category or "-", 40),
                        "yes" if row.is_offered else "no",
                        row.source or "custom",
                        short(row.description or "-", 100),
                    ]
                    for row in declared[:100]
                ],
            )
        )
        if len(declared) > 100:
            lines.append(f"- {len(declared) - 100} more declared services not shown")
    if include_suggested:
        lines.extend(
            [
                "",
                "## Suggested Google catalogue services (not published until declared)",
            ]
        )
        if not suggested:
            lines.append("- none")
        else:
            lines.extend(
                table(
                    ["Name", "Category", "Source"],
                    [
                        [
                            short(row.name, 80),
                            short(row.category or "-", 40),
                            row.source or "google",
                        ]
                        for row in suggested[:50]
                    ],
                )
            )
            if len(suggested) > 50:
                lines.append(f"- {len(suggested) - 50} more suggestions not shown")
    return "\n".join(lines)


@register_read_tool
async def sayvors_location_health(location_id: str | None = None) -> str:
    """Per-branch sync, verification, metrics freshness and post health.

    Args:
        location_id: optional Google location id to inspect one branch; omit
            for every connected Google location (latest 25).

    Returns:
        Markdown table of branch health plus a short notes section.
    """
    from ...analytics.models import LocationDailyMetric, ReviewInsight
    from ...channels.models import AutoReplyConfig, Channel, VerificationRecord
    from ...posts.models import LocationPost

    tenant = current_tenant()
    async with session() as db:
        if location_id:
            one = await resolve_google_channel(db, tenant, location_id)
            if one is None:
                return no_location_message(location_id)
            channels = [one]
        else:
            channels = list(
                (
                    await db.execute(
                        apply_channel_scope(
                            select(Channel)
                            .where(
                                Channel.user_id == tenant,
                                Channel.platform == "google_reviews",
                            )
                            .order_by(Channel.created_at)
                            .limit(25),
                            Channel.id,
                        )
                    )
                ).scalars().all()
            )
        if not channels:
            return "No Google locations are connected in this workspace."
        rows = []
        notes: list[str] = []
        for channel in channels:
            verification = (
                await db.execute(
                    select(VerificationRecord).where(
                        VerificationRecord.channel_id == channel.id
                    )
                )
            ).scalar_one_or_none()
            automation = (
                await db.execute(
                    select(AutoReplyConfig).where(
                        AutoReplyConfig.channel_id == channel.id
                    )
                )
            ).scalar_one_or_none()
            latest_review = (
                await db.execute(
                    select(func.max(ReviewInsight.created_at)).where(
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.removed_at.is_(None),
                    )
                )
            ).scalar_one()
            latest_metric = (
                await db.execute(
                    select(func.max(LocationDailyMetric.date)).where(
                        LocationDailyMetric.channel_id == channel.id
                    )
                )
            ).scalar_one()
            listing_ids = [
                value
                for value in (
                    metadata(channel).get("location_id"),
                    channel.listing_key,
                )
                if value
            ]
            failed_posts = 0
            last_post_error = None
            if listing_ids:
                failed_posts = (
                    await db.execute(
                        select(func.count(LocationPost.id)).where(
                            LocationPost.listing_id.in_(listing_ids),
                            LocationPost.status == "failed",
                        )
                    )
                ).scalar_one()
                last_post_error = (
                    await db.execute(
                        select(LocationPost.error)
                        .where(
                            LocationPost.listing_id.in_(listing_ids),
                            LocationPost.status == "failed",
                            LocationPost.error.isnot(None),
                        )
                        .order_by(LocationPost.updated_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
            ver_state = (
                (
                    f"{verification.status}"
                    + (
                        f" (verified {when(verification.verified_at)})"
                        if verification.verified_at
                        else ""
                    )
                )
                if verification is not None
                else "no record"
            )
            rows.append(
                [
                    location_label(channel),
                    channel.id,
                    channel.status,
                    ver_state,
                    when(automation.last_polled_at) if automation else "no config",
                    when(latest_review),
                    latest_metric.isoformat() if latest_metric else "none",
                    int(failed_posts or 0),
                ]
            )
            if channel.status != "active":
                notes.append(
                    f"- {location_label(channel)}: channel status is {channel.status}"
                )
            if verification is not None and verification.status not in (
                "verified",
                "completed",
                "approved",
            ):
                notes.append(
                    f"- {location_label(channel)}: verification state is '{verification.status}'"
                )
            if last_post_error:
                notes.append(
                    f"- {location_label(channel)}: latest failed post: {short(last_post_error, 120)}"
                )
            try:
                from ...locations.google_status import cached_sections

                cached_edits = await cached_sections(
                    channel,
                    metadata(channel).get("location_id")
                    or channel.listing_key
                    or channel.id,
                )
            except Exception as exc:  # noqa: BLE001 - cached status is optional
                import logging

                logging.getLogger(__name__).debug(
                    "Cached Google edit status unavailable for %s: %s",
                    channel.id,
                    exc,
                )
                cached_edits = {}
            pending_sections = sorted(
                name
                for name, entry in cached_edits.items()
                if isinstance(entry, dict)
                and entry.get("stage") in ("pending", "draft")
            )
            rejected_sections = sorted(
                name
                for name, entry in cached_edits.items()
                if isinstance(entry, dict) and entry.get("stage") == "rejected"
            )
            if pending_sections:
                notes.append(
                    f"- {location_label(channel)}: pending on Google review: "
                    + ", ".join(pending_sections[:10])
                )
            if rejected_sections:
                notes.append(
                    f"- {location_label(channel)}: rejected by Google: "
                    + ", ".join(rejected_sections[:10])
                )
    lines = [
        "# Location health",
        as_of_line(),
        "",
        *table(
            [
                "Branch",
                "Channel id",
                "Status",
                "Verification",
                "Last polled",
                "Latest review",
                "Metrics date",
                "Failed posts",
            ],
            rows,
        ),
    ]
    if notes:
        lines.extend(["", "## Notes", *notes[:15]])
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_alerts(unread_only: bool = False, limit: int = 20) -> str:
    """Recent workspace notifications/alerts.

    Args:
        unread_only: only unread notifications.
        limit: maximum rows (1-100).

    Returns:
        Markdown rows: when, type, title, detail, read state, link.
    """
    from ...notifications.models import Notification

    tenant = current_tenant()
    limit = clamp_int(limit, 20, 1, 100)
    async with session() as db:
        user_ids = await _tenant_user_ids(db, tenant)
        stmt = select(Notification).where(Notification.user_id.in_(user_ids))
        if unread_only:
            stmt = stmt.where(Notification.read_at.is_(None))
        rows = list(
            (
                await db.execute(
                    stmt.order_by(Notification.created_at.desc()).limit(limit)
                )
            ).scalars().all()
        )
    lines = ["# Alerts", as_of_line(), ""]
    if not rows:
        return "\n".join(
            lines + [f"No {'unread ' if unread_only else ''}notifications."]
        )
    lines.extend(
        table(
            ["When", "Type", "Title", "Detail", "Read", "Link"],
            [
                [
                    when(row.created_at),
                    row.type,
                    short(row.title, 80),
                    short(row.body, 120),
                    "yes" if row.read_at else "no",
                    row.href or "-",
                ]
                for row in rows
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_team(limit: int = 25) -> str:
    """Workspace team members, roles and branch access.

    Args:
        limit: maximum member rows (1-100).

    Returns:
        Markdown table: masked name/email, role, status, assignee user id
        (for sayvors_assign_ticket), branch overrides, joined date.
    """
    from ...team.models import TeamMember, TeamMemberChannel, TeamRole
    from ...users.models import User

    tenant = current_tenant()
    limit = clamp_int(limit, 25, 1, 100)
    async with session() as db:
        owner = (
            await db.execute(select(User).where(User.id == tenant))
        ).scalar_one_or_none()
        members = list(
            (
                await db.execute(
                    select(TeamMember)
                    .where(TeamMember.tenant_id == tenant)
                    .order_by(TeamMember.invited_at)
                    .limit(limit)
                )
            ).scalars().all()
        )
        role_ids = {m.role_id for m in members if m.role_id}
        roles = {}
        if role_ids:
            roles = {
                r.id: r
                for r in (
                    await db.execute(
                        select(TeamRole).where(TeamRole.id.in_(role_ids))
                    )
                ).scalars().all()
            }
        member_ids = [m.id for m in members]
        overrides: dict[str, int] = {}
        if member_ids:
            for member_id, count in (
                await db.execute(
                    select(
                        TeamMemberChannel.member_id,
                        func.count(TeamMemberChannel.id),
                    )
                    .where(TeamMemberChannel.member_id.in_(member_ids))
                    .group_by(TeamMemberChannel.member_id)
                )
            ).all():
                overrides[member_id] = int(count or 0)
    owner_name = (
        f"{getattr(owner, 'first_name', '') or ''} {getattr(owner, 'last_name', '') or ''}".strip()
        or getattr(owner, "email", "")
        or tenant
    )
    lines = [
        "# Team",
        as_of_line(),
        f"- Owner: {short(owner_name, 80)} ({mask_contact(getattr(owner, 'email', None))}) · assignee_id: {tenant}",
        "",
    ]
    if not members:
        return "\n".join(lines + ["- no additional team members"])
    lines.extend(
        table(
            ["Name/email", "Role", "Status", "Assignee id", "Branch overrides", "Joined"],
            [
                [
                    mask_contact(m.email),
                    (roles.get(m.role_id).name if roles.get(m.role_id) else "-"),
                    m.status,
                    m.user_id or "-",
                    overrides.get(m.id, 0),
                    when(m.accepted_at or m.invited_at),
                ]
                for m in members
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_list_automations(location_id: str | None = None) -> str:
    """Read-only view of per-channel automation/auto-reply settings.

    Args:
        location_id: optional Google location id to narrow to one branch.

    Returns:
        Markdown rows: channel, platform, enabled, details (approval mode,
        rating gate, dry-run, caps, confidence, language).
    """
    from ...channels.models import (
        AutoReplyConfig,
        Channel,
        FacebookAutomationSettings,
        InstagramAutomationSettings,
        XAutomationSettings,
    )

    tenant = current_tenant()
    async with session() as db:
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
            channels = [channel]
        else:
            channels = list(
                (
                    await db.execute(
                        select(Channel)
                        .where(Channel.user_id == tenant)
                        .order_by(Channel.platform, Channel.created_at)
                    )
                ).scalars().all()
            )
        channel_ids = [c.id for c in channels]

        def _map(rows):
            return {row.channel_id: row for row in rows}

        google_cfg = (
            _map(
                (
                    await db.execute(
                        select(AutoReplyConfig).where(
                            AutoReplyConfig.channel_id.in_(channel_ids)
                        )
                    )
                ).scalars().all()
            )
            if channel_ids
            else {}
        )
        ig_cfg = (
            _map(
                (
                    await db.execute(
                        select(InstagramAutomationSettings).where(
                            InstagramAutomationSettings.channel_id.in_(channel_ids)
                        )
                    )
                ).scalars().all()
            )
            if channel_ids
            else {}
        )
        fb_cfg = (
            _map(
                (
                    await db.execute(
                        select(FacebookAutomationSettings).where(
                            FacebookAutomationSettings.channel_id.in_(channel_ids)
                        )
                    )
                ).scalars().all()
            )
            if channel_ids
            else {}
        )
        x_cfg = (
            _map(
                (
                    await db.execute(
                        select(XAutomationSettings).where(
                            XAutomationSettings.channel_id.in_(channel_ids)
                        )
                    )
                ).scalars().all()
            )
            if channel_ids
            else {}
        )

    rows = []
    for ch in channels:
        if ch.platform == "google_reviews":
            cfg = google_cfg.get(ch.id)
            if cfg:
                details = (
                    f"approval={cfg.approval_mode}, auto-post={cfg.min_rating_auto}★+, "
                    f"language={cfg.reply_language}, dialect={cfg.dialect}, "
                    f"handoff={'on' if cfg.handoff_link_enabled else 'off'}"
                )
                rows.append(
                    [location_label(ch), ch.platform, "yes" if cfg.enabled else "no", details]
                )
        elif ch.platform == "instagram":
            cfg = ig_cfg.get(ch.id)
            if cfg:
                rows.append(
                    [
                        location_label(ch),
                        ch.platform,
                        "yes" if cfg.enabled else "no",
                        f"reply={'on' if cfg.auto_reply else 'off'}, hide={'on' if cfg.auto_hide else 'off'}, "
                        f"dry_run={'yes' if cfg.dry_run else 'no'}, min_conf={cfg.min_confidence}, cap/day={cfg.daily_action_cap}",
                    ]
                )
        elif ch.platform == "facebook":
            cfg = fb_cfg.get(ch.id)
            if cfg:
                rows.append(
                    [
                        location_label(ch),
                        ch.platform,
                        "yes" if cfg.enabled else "no",
                        f"reply={'on' if cfg.auto_reply else 'off'}, hide={'on' if cfg.auto_hide else 'off'}, "
                        f"dry_run={'yes' if cfg.dry_run else 'no'}, min_conf={cfg.min_confidence}, cap/day={cfg.daily_action_cap}",
                    ]
                )
        elif ch.platform == "x":
            cfg = x_cfg.get(ch.id)
            if cfg:
                rows.append(
                    [
                        location_label(ch),
                        ch.platform,
                        "yes" if cfg.enabled else "no",
                        f"reply={'on' if cfg.auto_reply else 'off'}, like={'on' if cfg.auto_like else 'off'}, "
                        f"dry_run={'yes' if cfg.dry_run else 'no'}, min_conf={cfg.min_confidence}, cap/day={cfg.daily_action_cap}",
                    ]
                )
    lines = ["# Automations", as_of_line(), ""]
    if not rows:
        return "\n".join(lines + ["No automation settings configured."])
    lines.extend(table(["Channel", "Platform", "Enabled", "Details"], rows))
    return "\n".join(lines)


@register_read_tool
async def sayvors_today_brief(since_hours: int = 24) -> str:
    """What needs attention today: reviews, approvals, tickets, inbox, failed sends.

    Args:
        since_hours: lookback window for new activity (1-168 hours).

    Returns:
        Markdown sections with counts and the most urgent items plus links.
    """
    from ...analytics.models import ReviewInsight, ReviewRequest
    from ...channels.models import (
        Channel,
        ChannelMessage,
        ChannelThread,
        ReviewIssue,
        ReviewReply,
    )
    from ...integrations.foodics.models import PosConnection
    from ...notifications.models import Notification
    from ...tickets.models import Ticket

    tenant = current_tenant()
    hours = clamp_int(since_hours, 24, 1, 168)
    since = now_utc() - timedelta(hours=hours)
    now = now_utc()
    allowed = allowed_channel_ids()
    async with session() as db:
        new_reviews, new_avg = (
            await db.execute(
                apply_channel_scope(
                    select(
                        func.count(ReviewInsight.id),
                        func.coalesce(func.avg(ReviewInsight.rating), 0.0),
                    ).where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.removed_at.is_(None),
                        ReviewInsight.created_at >= since,
                    ),
                    ReviewInsight.channel_id,
                )
            )
        ).one()
        low_unreplied_total = (
            await db.execute(
                apply_channel_scope(
                    select(func.count(ReviewInsight.id)).where(
                        ReviewInsight.user_id == tenant,
                        ReviewInsight.removed_at.is_(None),
                        ReviewInsight.replied.is_(False),
                        ReviewInsight.rating <= 3,
                    ),
                    ReviewInsight.channel_id,
                )
            )
        ).scalar_one()
        low_unreplied = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(ReviewInsight)
                        .where(
                            ReviewInsight.user_id == tenant,
                            ReviewInsight.removed_at.is_(None),
                            ReviewInsight.replied.is_(False),
                            ReviewInsight.rating <= 3,
                        )
                        .order_by(ReviewInsight.created_at.desc())
                        .limit(5),
                        ReviewInsight.channel_id,
                    )
                )
            ).scalars().all()
        )
        reply_rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(ReviewReply, Channel)
                        .join(Channel, Channel.id == ReviewReply.channel_id)
                        .where(
                            Channel.user_id == tenant,
                            ReviewReply.status.in_(("pending_approval", "failed")),
                        )
                        .order_by(ReviewReply.created_at.desc())
                        .limit(10),
                        Channel.id,
                    )
                )
            ).all()
        )
        open_tickets = int(
            (
                await db.execute(
                    apply_channel_scope(
                        select(func.count(Ticket.id)).where(
                            Ticket.tenant_id == tenant,
                            Ticket.status.in_(("open", "acknowledged")),
                        ),
                        Ticket.channel_id,
                    )
                )
            ).scalar_one()
            or 0
        )
        overdue_tickets = int(
            (
                await db.execute(
                    apply_channel_scope(
                        select(func.count(Ticket.id)).where(
                            Ticket.tenant_id == tenant,
                            Ticket.status.in_(("open", "acknowledged")),
                            Ticket.sla_due_at < now,
                        ),
                        Ticket.channel_id,
                    )
                )
            ).scalar_one()
            or 0
        )
        ticket_rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(Ticket)
                        .where(
                            Ticket.tenant_id == tenant,
                            Ticket.status.in_(("open", "acknowledged")),
                        )
                        .order_by(Ticket.sla_due_at.asc())
                        .limit(5),
                        Ticket.channel_id,
                    )
                )
            ).scalars().all()
        )
        review_issue_count = int(
            (
                await db.execute(
                    apply_channel_scope(
                        select(func.count(ReviewIssue.id)).where(
                            ReviewIssue.tenant_id == tenant,
                            ReviewIssue.status.in_(("new", "open", "in_progress")),
                            ReviewIssue.needs_attention.is_(True),
                        ),
                        ReviewIssue.channel_id,
                    )
                )
            ).scalar_one()
            or 0
        )
        review_issue_rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(ReviewIssue)
                        .where(
                            ReviewIssue.tenant_id == tenant,
                            ReviewIssue.status.in_(("new", "open", "in_progress")),
                            ReviewIssue.needs_attention.is_(True),
                        )
                        .order_by(ReviewIssue.created_at.desc())
                        .limit(5),
                        ReviewIssue.channel_id,
                    )
                )
            ).scalars().all()
        )
        unanswered_count = int(
            (
                await db.execute(
                    apply_channel_scope(
                        select(func.count(ChannelThread.id))
                        .join(Channel, Channel.id == ChannelThread.channel_id)
                        .where(
                            Channel.user_id == tenant,
                            ChannelThread.archived_at.is_(None),
                            ChannelThread.unread_count > 0,
                            ChannelThread.last_direction == "inbound",
                        ),
                        Channel.id,
                    )
                )
            ).scalar_one()
            or 0
        )
        thread_rows = list(
            (
                await db.execute(
                    apply_channel_scope(
                        select(ChannelThread, Channel)
                        .join(Channel, Channel.id == ChannelThread.channel_id)
                        .where(
                            Channel.user_id == tenant,
                            ChannelThread.archived_at.is_(None),
                            ChannelThread.unread_count > 0,
                            ChannelThread.last_direction == "inbound",
                        )
                        .order_by(ChannelThread.last_message_at.desc())
                        .limit(5),
                        Channel.id,
                    )
                )
            ).all()
        )
        failed_sends = int(
            (
                await db.execute(
                    apply_channel_scope(
                        select(func.count(ChannelMessage.id))
                        .join(Channel, Channel.id == ChannelMessage.channel_id)
                        .where(
                            Channel.user_id == tenant,
                            ChannelMessage.direction == "outbound",
                            ChannelMessage.status == "failed",
                            ChannelMessage.created_at >= since,
                        ),
                        Channel.id,
                    )
                )
            ).scalar_one()
            or 0
        )
        unread_alerts = 0
        if allowed is None:
            user_ids = await _tenant_user_ids(db, tenant)
            unread_alerts = int(
                (
                    await db.execute(
                        select(func.count(Notification.id)).where(
                            Notification.user_id.in_(user_ids),
                            Notification.read_at.is_(None),
                        )
                    )
                ).scalar_one()
                or 0
            )
        failed_requests = int(
            (
                await db.execute(
                    apply_channel_scope(
                        select(func.count(ReviewRequest.id)).where(
                            ReviewRequest.user_id == tenant,
                            ReviewRequest.status == "failed",
                            ReviewRequest.created_at >= since,
                        ),
                        ReviewRequest.channel_id,
                    )
                )
            ).scalar_one()
            or 0
        )
        pos_needs_reauth = int(
            (
                await db.execute(
                    select(func.count(PosConnection.id)).where(
                        PosConnection.tenant_id == tenant,
                        PosConnection.status == "needs_reauth",
                    )
                )
            ).scalar_one()
            or 0
        )

    pending_reply_count = sum(
        1 for reply, _ in reply_rows if reply.status == "pending_approval"
    )
    failed_reply_count = sum(
        1 for reply, _ in reply_rows if reply.status == "failed"
    )
    lines = [
        "# Today brief",
        as_of_line(),
        f"_Window: last {hours} hours_",
        "",
        "## Reviews",
        f"- New reviews: {int(new_reviews or 0)} · average rating: {float(new_avg or 0):.2f}/5",
        f"- Low-rating (≤3★) reviews still unanswered: {int(low_unreplied_total or 0)} · link: /dashboard/reviews",
    ]
    for review in low_unreplied:
        lines.append(
            f"  - {when(review.created_at)} · {review.rating}★ · {short(review.reviewer_name or 'Guest', 40)}: {short(review.review_text or '(no text)', 100)}"
        )
    lines.append(
        f"- Review replies needing attention: {pending_reply_count} pending approval, {failed_reply_count} failed · link: /dashboard/outbox"
    )
    for reply, channel in reply_rows[:5]:
        lines.append(
            f"  - {reply.status} · {reply.rating}★ · {short(reply.reviewer_name or 'Guest', 40)} · {location_label(channel)}: {short(reply.review_text or '', 80)}"
        )
    lines.extend(
        [
            "",
            "## Tickets & complaints",
            f"- Open tickets: {open_tickets} ({overdue_tickets} overdue) · link: /dashboard/tickets",
            f"- Review complaints needing attention: {review_issue_count} · link: /dashboard/reviews/issues",
        ]
    )
    for ticket in ticket_rows:
        lines.append(
            f"  - {ticket.severity} · {ticket.status} · {short(ticket.subject or '(no subject)', 80)} · due {when(ticket.sla_due_at)}"
        )
    for issue in review_issue_rows[:3]:
        lines.append(
            f"  - Review issue · {issue.primary_category}/{issue.subcategory} · {issue.priority} · {issue.status} · {short(issue.summary or issue.review_text or '', 80)}"
        )
    lines.extend(
        [
            "",
            "## Inbox",
            f"- Conversations waiting for a reply: {unanswered_count} · link: /dashboard/inbox",
            f"- Failed outbound messages in window: {failed_sends}",
        ]
    )
    for thread, channel in thread_rows:
        lines.append(
            f"  - {channel.platform} · {short(thread.contact_name or mask_contact(thread.contact_phone), 40)} · unread {thread.unread_count}: {short(thread.last_message_preview or '', 80)}"
        )
    lines.extend(
        [
            "",
            "## Other",
            f"- Unread alerts: {unread_alerts} · link: /dashboard/notifications",
            f"- Failed review requests in window: {failed_requests}",
            f"- Foodics connections needing reauth: {pos_needs_reauth}",
        ]
    )
    structured = {
        "generated_at": now.isoformat(),
        "window_hours": hours,
        "reviews": {
            "new": int(new_reviews or 0),
            "avg_rating": round(float(new_avg or 0), 2),
            "low_unreplied": int(low_unreplied_total or 0),
            "pending_replies": pending_reply_count,
            "failed_replies": failed_reply_count,
            "low_unreplied_items": [
                {
                    "reviewer": short(review.reviewer_name or "Guest", 60),
                    "rating": review.rating,
                    "excerpt": short(review.review_text or "", 100),
                    "when": when(review.created_at),
                }
                for review in low_unreplied[:3]
            ],
        },
        "tickets": {
            "open": open_tickets,
            "overdue": overdue_tickets,
            "review_issues": review_issue_count,
            "items": [
                {
                    "severity": ticket.severity,
                    "status": ticket.status,
                    "subject": short(ticket.subject or "(no subject)", 80),
                    "due": when(ticket.sla_due_at),
                }
                for ticket in ticket_rows[:3]
            ],
        },
        "inbox": {
            "unanswered": unanswered_count,
            "failed_sends": failed_sends,
        },
        "other": {
            "unread_alerts": unread_alerts,
            "failed_requests": failed_requests,
            "pos_needs_reauth": pos_needs_reauth,
        },
        "links": {
            "reviews": dashboard_url("/dashboard/reviews"),
            "outbox": dashboard_url("/dashboard/outbox"),
            "tickets": dashboard_url("/dashboard/tickets"),
            "issues": dashboard_url("/dashboard/reviews/issues"),
            "inbox": dashboard_url("/dashboard/inbox"),
            "approvals": dashboard_url("/dashboard/approvals"),
            "notifications": dashboard_url("/dashboard/notifications"),
            "home": dashboard_url("/dashboard"),
        },
    }
    return widget_text("\n".join(lines), structured)
