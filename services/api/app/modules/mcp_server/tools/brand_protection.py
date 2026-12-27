"""MCP tools for Sayvors Guard Brand Protection.

Covers Brand Protection status, alerts, scan history/detail, the Google report
guide, manual scans, alert status updates and whitelisting. All reads and
writes are tenant-scoped from the MCP credential. Brand Protection is a
workspace-wide surface, so location-restricted MCP credentials are denied by
the standard fail-closed tooling wrapper.
"""
from __future__ import annotations

from sqlalchemy import func, select

from ..auth import current_credential, current_tenant
from ..links import dashboard_url
from ..tooling import register_read_tool, register_write_tool
from .common import as_of_line, clamp_int, escape_cell, session, short, table, when


def _when(value):
    return when(value) if value else "-"


def _source_label(value) -> str:
    return {
        "manual": "manual (UI)",
        "mcp": "MCP",
        "scheduled": "scheduled",
    }.get(str(value or "").lower(), str(value or "-"))


_TAMPER_ORIGIN_LABELS = {
    "merchant_edit": "merchant profile changed between checks",
    "consumer_view": "Google Maps shows a different value from the profile",
    "pending_edit": "pending edit reported by Google",
    "diff_mask": "Google flagged a difference on Google Maps",
    "listing_changed": "official branch listing differs from the saved branch",
}


def _code_block(value: str) -> str:
    text = str(value or "")
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text}\n{fence}"


_WEBSITE_TYPES = {
    "LOOKALIKE_DOMAIN",
    "WEBSITE_IMPERSONATION",
    "UNAUTHORIZED_AGENT_SITE",
    "UNEXPECTED_SUBDOMAIN",
}


def _target(row) -> str:
    detected = row.detected_value or {}
    if row.alert_type == "SUSPICIOUS_MEDIA":
        source = "review" if str(detected.get("media_source") or "") == "review" else "gallery"
        branch = row.listing_name or detected.get("branch_name") or row.place_id or "-"
        return f"{branch} ({source} photo)"
    if row.alert_type in _WEBSITE_TYPES:
        return str(detected.get("domain") or row.address or row.place_id or "-")
    return str(row.listing_name or detected.get("name") or row.place_id or "-")


def _reference(row) -> str:
    detected = row.detected_value or {}
    if row.alert_type == "SUSPICIOUS_MEDIA":
        return str(detected.get("branch_place_id") or row.place_id or "-")
    if row.alert_type in _WEBSITE_TYPES:
        return str(detected.get("url") or row.place_id or "-")
    return str(row.place_id or "-")


def _evidence(row) -> str:
    detected = row.detected_value or {}
    if row.alert_type == "SUSPICIOUS_MEDIA":
        labels = [
            str(item)
            for item in (
                detected.get("category_labels") or detected.get("categories") or []
            )
            if str(item).strip()
        ]
        summary = str(detected.get("summary") or "").strip()
        bits = []
        if labels:
            bits.append(", ".join(labels[:4]))
        if summary:
            bits.append(summary)
        return "; ".join(bits) or "-"
    if row.alert_type == "DATA_TAMPERED":
        from ...guard import fields as guard_fields

        changes = detected.get("changes")
        if isinstance(changes, list):
            default_origin = str(detected.get("origin") or "listing_changed")
            labels: list[str] = []
            for item in changes:
                if not isinstance(item, dict):
                    continue
                label = str(item.get("label") or item.get("field") or "")
                if not label:
                    continue
                origin = str(item.get("origin") or default_origin)
                if origin in {"pending_edit", "diff_mask"} and guard_fields.values_equal(
                    item.get("old"), item.get("new")
                ):
                    tag = "pending edit" if origin == "pending_edit" else "Maps difference"
                    label = f"{label} ({tag})"
                labels.append(label)
            return ", ".join(labels) or "-"
        return "-"
    if row.alert_type in _WEBSITE_TYPES:
        signals = detected.get("signals")
        if isinstance(signals, list):
            return ", ".join(str(item) for item in signals) or "-"
        return "-"
    reasons = detected.get("reasons")
    if isinstance(reasons, list):
        return ", ".join(str(item) for item in reasons) or "-"
    return "-"


def _format_domain_list(values: list[str] | None) -> str:
    items = [str(item).strip() for item in (values or []) if str(item).strip()]
    return ", ".join(items) if items else "-"


def _normalize_country_codes(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    codes: list[str] = []
    for raw in values:
        code = str(raw or "").strip().upper()
        if not code:
            continue
        if code in {"WORLDWIDE", "WORLD", "GLOBAL", "ALL"}:
            return []
        codes.append(code)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for code in codes:
        if code in seen:
            continue
        seen.add(code)
        out.append(code)
    return out


@register_read_tool
async def sayvors_guard_brand_profile() -> str:
    """Brand Protection profile settings for this workspace.

    Returns:
        Markdown with the editable brand profile: name, alert email, scan
        schedule, website-scan toggle, countries (empty means worldwide),
        official domains, approved partner domains, extra keywords, and the
        current official branch whitelist summary.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    async with session() as db:
        overview = await bp.brand_overview(db, tenant)
    brand = overview["brand"]
    keywords = overview.get("keywords") or []
    whitelist = overview.get("whitelist") or []
    countries = [str(code).upper() for code in (brand.get("region_codes") or []) if code]
    lines = [
        f"# Sayvors Guard Brand Protection profile - {escape_cell(brand.get('name') or 'Brand')}",
        as_of_line(),
        f"- Brand name: {escape_cell(brand.get('name') or '-')}",
        f"- Alert email: {escape_cell(brand.get('alert_email') or '-')}",
        f"- Scheduled scanning: {'ON' if brand.get('scan_enabled') else 'OFF'} every {int(brand.get('scan_interval_hours') or 12)}h",
        f"- Website protection: {'ON' if brand.get('website_scan_enabled') else 'OFF'}",
        f"- Search countries: {', '.join(countries) if countries else 'Worldwide'}",
        f"- Official domains: {_format_domain_list(brand.get('official_domains'))}",
        f"- Approved partner domains: {_format_domain_list(brand.get('approved_domains'))}",
        f"- Extra search names: "
        + (
            ", ".join(
                f"{row.get('keyword')} ({row.get('id')})" for row in keywords
            )
            if keywords
            else "none (brand name is always searched)"
        ),
        f"- Official branches: {len(whitelist)}",
    ]
    if whitelist:
        lines.extend(["", "## Official branches"])
        lines.extend(
            table(
                ["name", "place id", "source", "website"],
                [
                    [
                        short(row.get("official_name") or "-", 40),
                        short(row.get("place_id") or "-", 40),
                        row.get("source") or "-",
                        short(row.get("official_website") or "-", 50),
                    ]
                    for row in whitelist[:20]
                ],
            )
        )
    lines.append("")
    lines.append(f"Dashboard: {dashboard_url('/dashboard/guard#brand-protection')}")
    return "\n".join(lines)


@register_write_tool
async def sayvors_update_guard_brand_profile(
    name: str | None = None,
    alert_email: str | None = None,
    official_domains: list[str] | None = None,
    approved_domains: list[str] | None = None,
    region_codes: list[str] | None = None,
    scan_enabled: bool | None = None,
    website_scan_enabled: bool | None = None,
    scan_interval_hours: int | None = None,
) -> str:
    """Update Brand Protection profile settings for this workspace.

    Args:
        name: brand/business name. The brand name is always searched.
        alert_email: email address for Guard alert summaries (empty string clears).
        official_domains: domains treated as official (e.g. ["example.com"]).
        approved_domains: partner/agency domains that are allowed to use the brand.
        region_codes: ISO 2-letter country codes to scan (e.g. ["SA","AE"]).
            Pass ["WORLDWIDE"] or [] to scan worldwide. Omit to leave unchanged.
        scan_enabled: enable/disable scheduled scanning.
        website_scan_enabled: enable/disable website protection scans.
        scan_interval_hours: scan interval (1-168 hours).

    Returns:
        Confirmation with the saved profile values.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    data: dict[str, object] = {}
    if name is not None:
        data["name"] = name
    if alert_email is not None:
        data["alert_email"] = alert_email
    if official_domains is not None:
        data["official_domains"] = [str(item) for item in official_domains]
    if approved_domains is not None:
        data["approved_domains"] = [str(item) for item in approved_domains]
    normalized_countries = _normalize_country_codes(region_codes)
    if region_codes is not None:
        data["region_codes"] = normalized_countries or []
    if scan_enabled is not None:
        data["scan_enabled"] = bool(scan_enabled)
    if website_scan_enabled is not None:
        data["website_scan_enabled"] = bool(website_scan_enabled)
    if scan_interval_hours is not None:
        data["scan_interval_hours"] = int(scan_interval_hours)
    if not data:
        return "No brand profile fields were provided to update."

    async with session() as db:
        try:
            brand = await bp.update_brand(db, tenant, data)
            await db.refresh(brand)
        except ValueError as exc:
            return str(exc)

    countries = [str(code).upper() for code in (brand.region_codes or []) if code]
    return "\n".join([
        f"# Brand Protection profile updated - {escape_cell(brand.name)}",
        as_of_line(),
        f"- Alert email: {escape_cell(brand.alert_email or '-')}",
        f"- Scheduled scanning: {'ON' if brand.scan_enabled else 'OFF'} every {int(brand.scan_interval_hours or 12)}h",
        f"- Website protection: {'ON' if getattr(brand, 'website_scan_enabled', True) else 'OFF'}",
        f"- Search countries: {', '.join(countries) if countries else 'Worldwide'}",
        f"- Official domains: {_format_domain_list(brand.official_domains)}",
        f"- Approved partner domains: {_format_domain_list(getattr(brand, 'approved_domains', None) or [])}",
        f"- Dashboard: {dashboard_url('/dashboard/guard#brand-protection')}",
    ])


@register_write_tool
async def sayvors_add_guard_brand_keyword(
    keyword: str,
    language: str | None = None,
) -> str:
    """Add an extra Brand Protection search name/alias.

    The brand name is always searched automatically. Add only other names
    people may use (Arabic/English spelling, abbreviation, common misspelling).

    Args:
        keyword: the extra name/alias to search for.
        language: optional language hint (e.g. "ar" or "en").

    Returns:
        Confirmation with the saved keyword, or a clear validation message.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    text = str(keyword or "").strip()
    if not text:
        return "A keyword is required."
    async with session() as db:
        try:
            row = await bp.add_keyword(db, tenant, text, language)
        except ValueError as exc:
            return str(exc)
    return f"Added Brand Protection keyword '{row.keyword}' ({row.id})."


@register_write_tool
async def sayvors_remove_guard_brand_keyword(keyword_id: str) -> str:
    """Remove an extra Brand Protection search name/alias.

    Args:
        keyword_id: keyword id from sayvors_guard_brand_profile.

    Returns:
        Confirmation, or a not-found message.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    ident = str(keyword_id or "").strip()
    if not ident:
        return "A keyword_id is required."
    async with session() as db:
        try:
            removed = await bp.remove_keyword(db, tenant, ident)
        except ValueError as exc:
            return str(exc)
    if not removed:
        return f"Keyword '{ident}' not found. Use sayvors_guard_brand_profile."
    return f"Removed Brand Protection keyword {ident}."


@register_read_tool
async def sayvors_guard_brand_status() -> str:
    """Brand Protection status: brand profile, domains, alerts and last scan.

    Returns:
        Markdown summary of the workspace brand profile, countries, official
        and approved domains, official branch count, open alerts by category,
        last scan result/error and next scheduled scan.
    """
    from ...guard import brand_protection as bp
    from ...guard.models import (
        GuardAlert,
        GuardBrand,
        GuardBrandKeyword,
        GuardBrandScan,
        GuardWhitelistLocation,
    )

    tenant = current_tenant()
    async with session() as db:
        brand = (
            await db.execute(
                select(GuardBrand).where(GuardBrand.tenant_id == tenant)
            )
        ).scalar_one_or_none()
        if brand is None:
            return "\n".join([
                "# Sayvors Guard Brand protection",
                as_of_line(),
                "- Brand profile: not configured yet.",
                f"- Configure it in Sayvors: {dashboard_url('/dashboard/guard#brand-protection')}",
            ])
        keywords = list(
            (
                await db.execute(
                    select(GuardBrandKeyword)
                    .where(
                        GuardBrandKeyword.brand_id == brand.id,
                        GuardBrandKeyword.enabled.is_(True),
                    )
                    .order_by(GuardBrandKeyword.created_at, GuardBrandKeyword.id)
                    .limit(20)
                )
            ).scalars().all()
        )
        whitelist = list(
            (
                await db.execute(
                    select(GuardWhitelistLocation)
                    .where(
                        GuardWhitelistLocation.brand_id == brand.id,
                        GuardWhitelistLocation.is_active.is_(True),
                    )
                    .order_by(GuardWhitelistLocation.official_name, GuardWhitelistLocation.id)
                    .limit(20)
                )
            ).scalars().all()
        )
        counts = list(
            (
                await db.execute(
                    select(
                        GuardAlert.alert_type,
                        GuardAlert.status,
                        func.count(GuardAlert.id),
                    )
                    .where(GuardAlert.brand_id == brand.id)
                    .group_by(GuardAlert.alert_type, GuardAlert.status)
                )
            ).all()
        )
        last_scan = (
            await db.execute(
                select(GuardBrandScan)
                .where(GuardBrandScan.brand_id == brand.id)
                .order_by(GuardBrandScan.created_at.desc(), GuardBrandScan.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    open_by_type: dict[str, int] = {}
    total_alerts = 0
    open_total = 0
    for alert_type, status, count in counts:
        value = int(count or 0)
        total_alerts += value
        if status == bp.STATUS_OPEN:
            open_total += value
            open_by_type[alert_type] = open_by_type.get(alert_type, 0) + value
    website_types = {
        bp.ALERT_TYPE_LOOKALIKE,
        bp.ALERT_TYPE_IMPERSONATION,
        bp.ALERT_TYPE_AGENT,
    }
    open_website = sum(open_by_type.get(item, 0) for item in website_types)
    open_fake = open_by_type.get(bp.ALERT_TYPE_FAKE, 0)
    open_tampered = open_by_type.get(bp.ALERT_TYPE_TAMPER, 0)
    open_media = open_by_type.get(bp.ALERT_TYPE_MEDIA, 0)
    media_enabled = bool(bp.media_protection.media_scan_enabled())
    countries = [
        str(code).upper()
        for code in (brand.region_codes or [])
        if str(code or "").strip()
    ]
    official_domains = [str(item) for item in (brand.official_domains or []) if item]
    approved_domains = [str(item) for item in (getattr(brand, "approved_domains", None) or []) if item]
    branch_names = [row.official_name or row.place_id for row in whitelist]

    lines = [
        f"# Sayvors Guard Brand protection - {escape_cell(brand.name)}",
        as_of_line(),
        f"- Visibility: Google Places configured: {'yes' if bp.places_configured() else 'no'}"
        f"; free Maps fallback: {'on' if bp.free_maps_fallback_enabled() else 'off'}"
        f"; website protection: "
        f"{'on' if getattr(brand, 'website_scan_enabled', True) and bp.web_protection.website_scan_enabled() else 'off'}"
        f"; media protection: {'on' if media_enabled else 'off'}",
        f"- Countries: {', '.join(countries) if countries else 'Worldwide'}",
        f"- Official domains: {', '.join(official_domains) if official_domains else '-'}",
        f"- Approved partner domains: {', '.join(approved_domains) if approved_domains else '-'}",
        f"- Extra search names: "
        f"{', '.join(row.keyword for row in keywords) if keywords else 'none (brand name is always searched)'}",
        f"- Official branches: {len(whitelist)}"
        + (f" ({', '.join(branch_names[:5])}{'...' if len(branch_names) > 5 else ''})" if branch_names else ""),
        f"- Alerts: {open_total} open of {total_alerts} total "
        f"(fake listings: {open_fake}; unauthorized edits: {open_tampered}; "
        f"website risks: {open_website}; suspicious media: {open_media})",
        f"- Scheduled scanning: {'ON' if brand.scan_enabled else 'OFF'} every {int(brand.scan_interval_hours or 12)}h",
        f"- Last scan: {_when(brand.last_scan_at)}",
        f"- Next scan: {_when(brand.next_scan_at)}",
    ]
    if brand.last_scan_error:
        lines.append(f"- Last scan error: {short(brand.last_scan_error, 300)}")
    if last_scan is not None:
        lines.append(
            f"- Latest scan result: {last_scan.status} at {_when(last_scan.created_at)}"
            f"; {int(last_scan.queries or 0)} queries"
            f"; {int(last_scan.candidates or 0)} candidates"
            f"; {int(last_scan.alerts_created or 0)} new alerts"
            f"; media checked {int(getattr(last_scan, 'media_checked', 0) or 0)}"
            f" (baselined {int(getattr(last_scan, 'media_baselined', 0) or 0)},"
            f" flagged {int(getattr(last_scan, 'media_flagged', 0) or 0)})"
        )
        if last_scan.website_error:
            lines.append(f"- Website note: {short(last_scan.website_error, 240)}")
        if getattr(last_scan, "media_error", None):
            lines.append(f"- Media note: {short(last_scan.media_error, 240)}")
    lines.append(f"- Dashboard: {dashboard_url('/dashboard/guard#brand-protection')}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_guard_brand_alerts(
    alert_type: str | None = None,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> str:
    """List Sayvors Guard Brand Protection alerts.

    Args:
        alert_type: optional exact type: FAKE_LISTING, DATA_TAMPERED,
            DUPLICATE_LISTING, REVIEW_ANOMALY, SUSPICIOUS_MEDIA,
            LOOKALIKE_DOMAIN, WEBSITE_IMPERSONATION, UNAUTHORIZED_AGENT_SITE
            or UNEXPECTED_SUBDOMAIN.
        status: optional OPEN, REPORTED, RESOLVED or IGNORED.
        limit: maximum rows (1-100, default 20).
        offset: pagination offset (0-100000).

    Returns:
        Markdown table with alert ids, types, status, severity, target,
        evidence, detected-by source (scheduled, manual UI or MCP),
        Google Maps/website reference, last seen time and scan id.
        Use sayvors_guard_alert_report_guide for a Google complaint guide.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    wanted_type = str(alert_type or "").strip().upper()
    if wanted_type and wanted_type not in bp.ALERT_TYPES:
        return (
            "Unknown alert_type. Allowed: "
            + ", ".join(bp.ALERT_TYPES)
            + "."
        )
    wanted_status = str(status or "").strip().upper()
    if wanted_status and wanted_status not in bp.ALERT_STATUSES:
        return (
            "Unknown status. Allowed: "
            + ", ".join(bp.ALERT_STATUSES)
            + "."
        )
    limit = clamp_int(limit, 20, 1, 100)
    offset = clamp_int(offset, 0, 0, 100000)
    async with session() as db:
        rows, total = await bp.list_alerts(
            db,
            tenant,
            alert_type=wanted_type or None,
            status=wanted_status or None,
            limit=limit,
            offset=offset,
        )
    if not rows:
        filters = []
        if wanted_type:
            filters.append(f"type={wanted_type}")
        if wanted_status:
            filters.append(f"status={wanted_status}")
        return "No Brand Protection alerts found" + (
            f" ({', '.join(filters)})." if filters else "."
        )
    lines = [
        "# Sayvors Guard Brand Protection alerts",
        as_of_line(),
        f"- Showing {len(rows)} of {total} alerts"
        + (f" (offset {offset})" if offset else ""),
        "",
    ]
    lines.extend(
        table(
            [
                "id",
                "type",
                "status",
                "severity",
                "target",
                "evidence",
                "detected by",
                "reference",
                "last seen",
                "scan id",
            ],
            [
                [
                    row.id,
                    row.alert_type,
                    row.status,
                    row.severity,
                    short(_target(row), 45),
                    short(_evidence(row), 70),
                    _source_label(row.source),
                    short(_reference(row), 80),
                    _when(row.last_seen_at),
                    row.scan_id or "-",
                ]
                for row in rows
            ],
        )
    )
    lines.append("")
    lines.append(
        f"Dashboard: {dashboard_url('/dashboard/guard#brand-protection')}"
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_guard_brand_scans(limit: int = 10) -> str:
    """List recent Sayvors Guard Brand Protection scans.

    Args:
        limit: maximum scans (1-50, default 10), newest first.

    Returns:
        Markdown rows: scan id, when, source, status, query/candidate counts,
        website counts, new alerts, result and errors. Use
        sayvors_guard_brand_scan(scan_id) for full alert details.
    """
    from ...guard.models import GuardBrandScan

    tenant = current_tenant()
    limit = clamp_int(limit, 10, 1, 50)
    async with session() as db:
        rows = list(
            (
                await db.execute(
                    select(GuardBrandScan)
                    .where(GuardBrandScan.tenant_id == tenant)
                    .order_by(
                        GuardBrandScan.created_at.desc(),
                        GuardBrandScan.id.desc(),
                    )
                    .limit(limit)
                )
            ).scalars().all()
        )
    if not rows:
        return "No Brand Protection scans yet."
    lines = [
        "# Sayvors Guard Brand Protection scans",
        as_of_line(),
        "",
    ]
    lines.extend(
        table(
            [
                "id",
                "when",
                "source",
                "status",
                "queries",
                "candidates",
                "website queries",
                "website candidates",
                "media checked",
                "media flagged",
                "new alerts",
                "result",
            ],
            [
                [
                    row.id,
                    _when(row.created_at),
                    row.source,
                    row.status,
                    int(row.queries or 0),
                    int(row.candidates or 0),
                    int(getattr(row, "website_queries", 0) or 0),
                    int(getattr(row, "website_candidates", 0) or 0),
                    int(getattr(row, "media_checked", 0) or 0),
                    int(getattr(row, "media_flagged", 0) or 0),
                    int(row.alerts_created or 0),
                    short(
                        row.error
                        or getattr(row, "website_error", None)
                        or getattr(row, "media_error", None)
                        or "ok",
                        90,
                    ),
                ]
                for row in rows
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_guard_brand_scan(scan_id: str) -> str:
    """One Brand Protection scan with its full alert evidence.

    Args:
        scan_id: scan id from sayvors_guard_brand_scans.

    Returns:
        Markdown scan metadata plus every alert created by the scan (type,
        status, severity, place/website reference, evidence and changes).
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    ident = str(scan_id or "").strip()
    if not ident:
        return "A scan_id is required. Use sayvors_guard_brand_scans."
    async with session() as db:
        detail = await bp.get_scan_detail(db, tenant, ident)
    if detail is None:
        return f"Scan '{ident}' not found in this workspace. Use sayvors_guard_brand_scans."
    alerts = detail.get("alerts") or []
    lines = [
        f"# Sayvors Guard Brand Protection scan - {escape_cell(detail['brand_name'])}",
        as_of_line(),
        f"- Scan id: {detail['id']}",
        f"- When: {_when(detail.get('created_at'))}",
        f"- Source: {detail.get('source')} | Status: {detail.get('status')}",
        f"- Queries run: {int(detail.get('queries') or 0)} "
        f"(website: {int(detail.get('website_queries') or 0)})",
        f"- Candidates checked: {int(detail.get('candidates') or 0)} "
        f"(website: {int(detail.get('website_candidates') or 0)})",
        f"- New alerts: {int(detail.get('alerts_created') or 0)}",
        f"- Media checked: {int(detail.get('media_checked') or 0)}"
        f" (baselined on first sync: {int(detail.get('media_baselined') or 0)},"
        f" flagged: {int(detail.get('media_flagged') or 0)})",
    ]
    if detail.get("error"):
        lines.append(f"- Error: {short(detail['error'], 300)}")
    if detail.get("website_error"):
        lines.append(f"- Website warning: {short(detail['website_error'], 300)}")
    if detail.get("media_error"):
        lines.append(f"- Media warning: {short(detail['media_error'], 300)}")
    review = detail.get("website_review") or []
    if review:
        lines.append(
            f"- Website candidates not alerted: {len(review)} "
            "(suppressed by review pass or recorded in shadow mode)"
        )
    log = detail.get("candidate_log") or {}
    locations = [row for row in (log.get("locations") or []) if isinstance(row, dict)]
    websites = [row for row in (log.get("websites") or []) if isinstance(row, dict)]
    media_entries = [row for row in (log.get("media") or []) if isinstance(row, dict)]
    if locations or websites or media_entries:
        lines.append("")
        lines.append("## Candidate log (checked, with verdicts)")
        for entry in locations[:15]:
            label = entry.get("name") or entry.get("place_id") or "-"
            detail_text = entry.get("alert_type") or entry.get("reason") or ""
            lines.append(
                f"- Location [{entry.get('verdict')}] {escape_cell(str(label))}"
                + (f" - {detail_text}" if detail_text else "")
            )
        for entry in websites[:15]:
            label = entry.get("host") or entry.get("domain") or "-"
            detail_text = entry.get("reason") or entry.get("alert_type") or ""
            lines.append(
                f"- Website [{entry.get('verdict')}] {escape_cell(str(label))}"
                + (f" - {detail_text}" if detail_text else "")
            )
        for entry in media_entries[:15]:
            label = entry.get("branch") or entry.get("place_id") or "-"
            source_label = entry.get("source") or "gallery"
            detail_bits = [
                str(part)
                for part in (
                    entry.get("reason"),
                    ", ".join(str(c) for c in (entry.get("categories") or [])),
                    f"x{entry.get('count')}" if entry.get("count") else None,
                    entry.get("error"),
                )
                if part
            ]
            lines.append(
                f"- Media [{entry.get('verdict')}] {escape_cell(str(label))}"
                f" ({source_label})"
                + (f" - {'; '.join(detail_bits)}" if detail_bits else "")
            )
        truncated = log.get("truncated") or {}
        if (
            truncated.get("locations")
            or truncated.get("websites")
            or truncated.get("media")
        ):
            lines.append("- Log truncated at the per-scan cap; counts are in the dashboard.")
    scan_path = "/dashboard/guard/scans/" + str(detail["id"])
    lines.append(f"- Dashboard: {dashboard_url(scan_path)}")
    if not alerts:
        lines.extend(["", "No alerts were created by this scan."])
        return "\n".join(lines)
    lines.extend(["", "## Alerts"])
    for index, alert in enumerate(alerts[:25], start=1):
        label = alert.get("listing_name") or alert.get("place_id") or "Alert"
        lines.extend([
            "",
            f"### {index}. [{alert.get('alert_type')}] {escape_cell(label)}",
            f"- Alert id: {alert.get('id')}",
            f"- Status: {alert.get('status')} | Severity: {alert.get('severity')}",
            f"- Detected by: {_source_label(alert.get('source'))}",
            f"- Place/domain reference: "
            f"{alert.get('website_url') or alert.get('google_maps_uri') or alert.get('place_id')}",
            f"- Last seen: {_when(alert.get('last_seen_at'))}",
        ])
        detected = alert.get("detected_value") or {}
        expected = alert.get("expected_value") or {}
        if alert.get("alert_type") == "DATA_TAMPERED":
            from ...guard import fields as guard_fields

            origin = str(detected.get("origin") or "listing_changed")
            lines.append(
                "- Where it came from: "
                + _TAMPER_ORIGIN_LABELS.get(origin, origin)
            )
            lines.append(
                "- Attribution note: Google does not say who made the edit "
                "(Business Profile UI, API/partner or another source); this is "
                "the detection basis only."
            )
            changes = detected.get("changes")
            if isinstance(changes, list) and changes:
                lines.append("- Changes:")
                for change in changes[:10]:
                    if not isinstance(change, dict):
                        continue
                    change_origin = str(change.get("origin") or origin)
                    name = change.get("label") or change.get("field")
                    if (
                        change_origin in {"pending_edit", "diff_mask"}
                        and guard_fields.values_equal(
                            change.get("old"), change.get("new")
                        )
                    ):
                        tag = (
                            "pending edit"
                            if change_origin == "pending_edit"
                            else "Google Maps difference"
                        )
                        lines.append(f"  - {name}: {tag} (value not published yet)")
                    else:
                        lines.append(
                            f"  - {name}: "
                            f"{guard_fields.value_preview(change.get('old'), limit=80)}"
                            f" -> "
                            f"{guard_fields.value_preview(change.get('new'), limit=80)}"
                        )
        elif alert.get("alert_type") == "SUSPICIOUS_MEDIA":
            source_label = (
                "Google review photo"
                if str(detected.get("media_source") or "") == "review"
                else "Google gallery/profile photo"
            )
            lines.append(f"- Media: {source_label}")
            if detected.get("branch_name") or detected.get("branch_place_id"):
                lines.append(
                    "- Branch: "
                    + escape_cell(
                        str(detected.get("branch_name") or "-")
                    )
                    + f" ({detected.get('branch_place_id') or '-'})"
                )
            labels = detected.get("category_labels") or detected.get("categories")
            if isinstance(labels, list) and labels:
                lines.append("- Categories: " + ", ".join(str(x) for x in labels[:5]))
            if detected.get("summary"):
                lines.append(f"- Summary: {short(detected['summary'], 300)}")
            reasons = detected.get("reasons")
            if isinstance(reasons, list) and reasons:
                lines.append("- Reasons: " + "; ".join(str(x) for x in reasons[:4]))
            if detected.get("content_sha256"):
                lines.append(f"- SHA-256: {detected['content_sha256']}")
            if detected.get("media_url"):
                lines.append(f"- Stored preview: {detected['media_url']}")
        elif alert.get("website_url") or str(alert.get("alert_type", "")).endswith(
            ("_DOMAIN", "_IMPERSONATION", "_SITE")
        ):
            signals = detected.get("signals")
            if isinstance(signals, list) and signals:
                lines.append("- Signals: " + ", ".join(str(item) for item in signals))
            if detected.get("description"):
                lines.append(f"- Description: {short(detected['description'], 300)}")
        else:
            bits = []
            for key in ("phone", "website", "address"):
                if detected.get(key):
                    bits.append(f"{key}: {detected[key]}")
            reasons = detected.get("reasons")
            if isinstance(reasons, list) and reasons:
                bits.append("reasons: " + ", ".join(str(item) for item in reasons))
            if bits:
                lines.append("- Evidence: " + short("; ".join(bits), 500))
            official_websites = expected.get("official_websites")
            if isinstance(official_websites, list) and official_websites:
                lines.append(
                    "- Official websites: "
                    + ", ".join(str(item) for item in official_websites[:5])
                )
    if len(alerts) > 25:
        lines.extend(["", f"- {len(alerts) - 25} more alert(s) omitted; filter alerts with sayvors_guard_brand_alerts."])
    return "\n".join(lines)


@register_read_tool
async def sayvors_guard_alert_report_guide(alert_id: str) -> str:
    """Copy-ready Google Business Redressal complaint guide for one alert.

    Args:
        alert_id: listing, unauthorized-edit or website alert id from
            sayvors_guard_brand_alerts.

    Returns:
        Markdown with the recommended "Select one" category, exact Google
        Maps URL, every form field, the factual complaint explanation and a
        before-you-submit checklist. Website alerts return Safe Browsing and
        registrar/host abuse links plus English/Arabic abuse messages.
    """
    from ...guard import report_guide
    from ...users.models import User

    tenant = current_tenant()
    ident = str(alert_id or "").strip()
    if not ident:
        return "An alert_id is required. Use sayvors_guard_brand_alerts."
    async with session() as db:
        user = await db.get(User, tenant)
        try:
            guide = await report_guide.build_report_guide(
                db, tenant, ident, user=user
            )
        except ValueError as exc:
            return str(exc)
    if guide is None:
        return (
            f"Alert '{ident}' not found in this workspace. "
            "Use sayvors_guard_brand_alerts."
        )
    lines = [
        f"# Google report guide - {escape_cell(guide.get('listing_name') or guide.get('brand_name'))}",
        as_of_line(),
        f"- Alert id: {guide['alert_id']}",
        f"- Brand: {escape_cell(guide['brand_name'])}",
        f"- Select this in Google's form: {guide['category']}",
        f"- Why: {guide['category_reason']}",
        f"- Google form: {guide['form_url']}",
    ]
    if guide.get("maps_url"):
        lines.append(f"- Google Maps listing: {guide['maps_url']}")
    lines.extend(["", "## What to put in each field"])
    for field in guide.get("fields") or []:
        lines.extend([
            "",
            f"### {field.get('label')}",
        ])
        if field.get("hint"):
            lines.append(str(field["hint"]))
        value = str(field.get("value") or "")
        lines.append(_code_block(value) if value else "(Add this yourself in the form)")
    lines.extend(["", "## Before you submit"])
    for index, item in enumerate(guide.get("checklist") or [], start=1):
        lines.append(f"{index}. {item}")
    lines.extend(["", "## Good to know"])
    for item in guide.get("notes") or []:
        lines.append(f"- {item}")
    return "\n".join(lines)


@register_read_tool
async def sayvors_guard_alert_evidence_packet(alert_id: str) -> str:
    """Evidence packet export for one Guard alert.

    Args:
        alert_id: alert id from sayvors_guard_brand_alerts.

    Returns:
        Markdown with the ready complaint text, a CSV of Google Maps URLs,
        the technical evidence manifest (registrar/DNS/TLS/page hashes),
        the submission log and 2/4/6-week re-check reminders. Nothing is
        submitted automatically.
    """
    from ...guard import evidence_packet

    tenant = current_tenant()
    ident = str(alert_id or "").strip()
    if not ident:
        return "An alert_id is required. Use sayvors_guard_brand_alerts."
    async with session() as db:
        try:
            packet = await evidence_packet.build_evidence_packet(db, tenant, ident)
        except ValueError as exc:
            return str(exc)
    if packet is None:
        return (
            f"Alert '{ident}' not found in this workspace. "
            "Use sayvors_guard_brand_alerts."
        )
    lines = [
        f"# Guard evidence packet - {escape_cell(packet.get('brand_name') or packet['alert_id'])}",
        as_of_line(),
        f"- Alert id: {packet['alert_id']}",
        f"- Alert type: {packet['alert_type']}",
        f"- Generated: {packet['generated_at']}",
        f"- Form / report URL: {packet['form_url']}",
        "",
        "## Complaint text",
        _code_block(str(packet.get("complaint_text") or "")),
        "",
        "## Google Maps URLs CSV",
        _code_block(str(packet.get("maps_urls_csv") or "")),
        "",
        "## Evidence manifest",
    ]
    manifest = packet.get("manifest") or {}
    domain = manifest.get("domain") or {}
    rdap = manifest.get("rdap") or {}
    tls = manifest.get("tls") or {}
    http = manifest.get("http") or {}
    fingerprints = manifest.get("fingerprints") or {}
    for label, value in (
        ("Domain", domain.get("domain")),
        ("Registrar", rdap.get("registrar")),
        ("Registrar abuse email", rdap.get("abuse_email")),
        ("Domain created", rdap.get("created_at")),
        ("RDAP SHA-256", rdap.get("raw_sha256")),
        ("TLS SHA-256", tls.get("sha256")),
        ("HTTP status", http.get("status")),
        ("Page content SHA-256", http.get("content_sha256")),
        ("Detected value SHA-256", fingerprints.get("detected_value_sha256")),
    ):
        if value not in (None, "", [], {}):
            lines.append(f"- {label}: {value}")
    lines.extend(["", "## Submission log"])
    log = packet.get("submission_log") or {}
    entries = [
        f"- {key}: {value}"
        for key, value in log.items()
        if value not in (None, "", [], {})
    ]
    lines.extend(entries or ["- Nothing submitted yet."])
    lines.extend(["", "## Re-check reminders"])
    for item in packet.get("recheck_reminders") or []:
        lines.append(f"- {item.get('label')}: {item.get('due_at')}")
    return "\n".join(lines)


@register_write_tool
async def sayvors_run_guard_brand_scan() -> str:
    """Run one manual Sayvors Guard Brand Protection scan now.

    Scans Google Places and the web (lookalike/impersonation websites) using
    the workspace brand profile, records any new alerts and applies the normal
    batched notification/email. Limited to 10 scans per workspace per hour.
    Sayvors never auto-reports anything to Google.

    Returns:
        Markdown with scan id, queries, candidates, website checks, new alerts
        and links to the scan detail and Brand Protection dashboard.
    """
    from ...auth.rate_limit import rate_limit
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    if not bp.scan_available():
        return (
            "Brand Protection scanning is not configured on this deployment "
            "(no Google search provider and website protection is off)."
        )
    if not await rate_limit(
        f"guard:brand-scan:{tenant}", 10, 3600, fail_closed=True
    ):
        return (
            "Brand Protection manual scan limit reached (10 scans per hour "
            "for this workspace). Try again later."
        )
    async with session() as db:
        brand = await bp.ensure_brand(db, tenant)
        try:
            result = await bp.scan_brand(db, brand, source="mcp")
        except bp.PlacesNotConfiguredError:
            return "No Google search provider is configured on this deployment."
        except bp.PlacesSearchError:
            return "Google search is temporarily unavailable. Try again later."
        except Exception as exc:  # noqa: BLE001 - provider failure shown to caller
            return f"Brand Protection scan failed: {short(str(exc), 300)}"
        brand_name = brand.name
    if not result.get("configured", True):
        return str(
            result.get("reason")
            or "Brand Protection scanning is not configured for this workspace."
        )
    lines = [
        f"# Sayvors Guard Brand Protection scan - {escape_cell(brand_name)}",
        as_of_line(),
        f"- Scan id: {result.get('scan_id') or '-'}",
        f"- Queries run: {int(result.get('queries') or 0)} "
        f"(website: {int(result.get('website_queries') or 0)})",
        f"- Candidates checked: {int(result.get('candidates') or 0)} "
        f"(website: {int(result.get('website_candidates') or 0)})",
        f"- Weak website findings suppressed by review pass: {int(result.get('website_suppressed') or 0)}",
        f"- New alerts: {int(result.get('alerts_created') or 0)}",
    ]
    if result.get("website_error"):
        lines.append(f"- Website note: {short(result['website_error'], 240)}")
    alerts = result.get("alerts") or []
    if alerts:
        lines.extend(["", "## New alerts"])
        lines.extend(
            table(
                ["id", "type", "reference", "name"],
                [
                    [
                        item.get("id") or "-",
                        item.get("type") or "-",
                        short(item.get("place_id") or "-", 70),
                        short(item.get("name") or "-", 70),
                    ]
                    for item in alerts[:20]
                ],
            )
        )
    if result.get("scan_id"):
        scan_path = "/dashboard/guard/scans/" + str(result["scan_id"])
        lines.append(f"- Scan detail: {dashboard_url(scan_path)}")
    lines.append(
        f"- Brand Protection: {dashboard_url('/dashboard/guard#brand-protection')}"
    )
    return "\n".join(lines)


@register_write_tool
async def sayvors_update_guard_alert_status(
    alert_id: str,
    status: str,
    notes: str | None = None,
) -> str:
    """Update one Brand Protection alert status (reported, resolved or ignored).

    Args:
        alert_id: alert id from sayvors_guard_brand_alerts.
        status: REPORTED, RESOLVED or IGNORED.
        notes: optional note stored on the alert (max 1000 chars).

    Returns:
        Confirmation with alert id, new status and type. This does not submit
        anything to Google; it only updates the workspace alert record.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    ident = str(alert_id or "").strip()
    if not ident:
        return "An alert_id is required. Use sayvors_guard_brand_alerts."
    wanted = str(status or "").strip().upper()
    if wanted not in ("REPORTED", "RESOLVED", "IGNORED"):
        return "status must be REPORTED, RESOLVED or IGNORED."
    cred = current_credential()
    actor_id = (
        str(cred.credential_id)[:36]
        if cred is not None and cred.credential_id
        else None
    )
    async with session() as db:
        try:
            row = await bp.update_alert_status(
                db,
                tenant,
                ident,
                status=wanted,
                actor_id=actor_id,
                notes=notes,
            )
        except ValueError as exc:
            return str(exc)
    if row is None:
        return (
            f"Alert '{ident}' not found in this workspace. "
            "Use sayvors_guard_brand_alerts."
        )
    return (
        f"Alert {row.id} ({row.alert_type}) is now {row.status}."
        + (f" Note: {short(row.notes, 200)}" if row.notes else "")
    )


@register_write_tool
async def sayvors_whitelist_guard_alert(alert_id: str) -> str:
    """Mark one Brand Protection alert as an official branch or partner website.

    Fake-listing alerts add the place to the official branch whitelist.
    Website alerts add the domain to approved partner/official domains.
    The alert becomes IGNORED and future scans stop flagging that place/domain.

    Args:
        alert_id: fake-listing or website alert id from
            sayvors_guard_brand_alerts. Unauthorized-edit alerts cannot be
            whitelisted.

    Returns:
        Confirmation with alert id, target and new status.
    """
    from ...guard import brand_protection as bp

    tenant = current_tenant()
    ident = str(alert_id or "").strip()
    if not ident:
        return "An alert_id is required. Use sayvors_guard_brand_alerts."
    cred = current_credential()
    actor_id = (
        str(cred.credential_id)[:36]
        if cred is not None and cred.credential_id
        else None
    )
    async with session() as db:
        try:
            row = await bp.whitelist_alert_location(
                db, tenant, ident, actor_id=actor_id
            )
        except ValueError as exc:
            return str(exc)
    if row is None:
        return (
            f"Alert '{ident}' not found in this workspace. "
            "Use sayvors_guard_brand_alerts."
        )
    return (
        f"Alert {row.id} ({row.alert_type}) is now {row.status}. "
        f"{short(_target(row), 120)} is treated as official/approved on future scans."
    )
