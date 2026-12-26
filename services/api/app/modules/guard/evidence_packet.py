"""Evidence packet export for Guard alerts.

Turns one alert into an evidence package an owner can attach to a Google,
registrar or hosting complaint:

- the deterministic complaint text and form fields from ``report_guide``;
- a CSV of Google Maps URLs (suspected listing + official branches);
- a manifest of the stored technical evidence (RDAP/DNS/TLS/HTTP/page
  hashes) with canonical SHA-256 fingerprints;
- the submission log (status, case fields, notes);
- 2/4/6-week re-check reminders.

The packet never submits anything; it is read-only evidence.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import report_guide
from .models import GuardAlert, GuardBrand

RECHECK_WEEKS = (2, 4, 6)
# Google recommends 10-100 URLs per Redressal complaint; keep the CSV bounded.
MAX_MAPS_URLS = 100


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _canonical_sha256(payload: Any) -> str:
    text = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _maps_rows(alert: GuardAlert) -> list[dict[str, str]]:
    detected = alert.detected_value or {}
    expected = alert.expected_value or {}
    rows: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(role: str, place_id: Any, name: Any, fallback: Any = None) -> None:
        pid = str(place_id or "").strip()
        if not pid or pid.startswith(("media:", "web:", "channel:")):
            url = str(fallback or "") if str(fallback or "").startswith("https://") else None
        else:
            url = report_guide._place_maps_url(pid, fallback)
        if not url or url in seen or len(rows) >= MAX_MAPS_URLS:
            return
        seen.add(url)
        rows.append({
            "role": role,
            "place_id": pid,
            "name": str(name or "")[:255],
            "url": url,
        })

    if alert.alert_type == "SUSPICIOUS_MEDIA":
        add(
            "official_branch",
            detected.get("branch_place_id") or detected.get("official_place_id"),
            alert.listing_name or detected.get("branch_name"),
            alert.google_maps_uri,
        )
    else:
        add(
            "suspected",
            alert.place_id,
            alert.listing_name,
            alert.google_maps_uri,
        )
        add(
            "duplicate_of",
            detected.get("duplicate_of_place_id"),
            detected.get("duplicate_of_name"),
        )
    for place_id in expected.get("official_place_ids") or []:
        add("official", place_id, "")
    return rows


def _maps_csv(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=["role", "place_id", "name", "url"], lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _manifest(alert: GuardAlert) -> dict[str, Any]:
    detected = alert.detected_value or {}
    expected = alert.expected_value or {}
    evidence = detected.get("evidence") if isinstance(detected.get("evidence"), dict) else {}
    rdap = evidence.get("rdap") or {}
    dns = evidence.get("dns") or {}
    tls = evidence.get("tls") or {}
    http = evidence.get("http") or {}
    return {
        "alert": {
            "id": alert.id,
            "type": alert.alert_type,
            "status": alert.status,
            "severity": alert.severity,
            "confidence": alert.confidence,
            "place_id": alert.place_id,
            "listing_name": alert.listing_name,
            "address": alert.address,
            "scan_id": alert.scan_id,
            "guard_change_id": alert.guard_change_id,
            "first_seen_at": _iso(alert.first_seen_at),
            "last_seen_at": _iso(alert.last_seen_at),
        },
        "domain": {
            "domain": detected.get("domain"),
            "host": detected.get("host"),
            "url": detected.get("url"),
            "registrar": detected.get("registrar"),
            "domain_created_at": detected.get("domain_created_at"),
            "domain_expires_at": detected.get("domain_expires_at"),
            "nameservers": list(detected.get("nameservers") or []),
            "signals": list(detected.get("signals") or []),
            "rule_version": detected.get("rule_version"),
        },
        "rdap": {
            "registrar": rdap.get("registrar"),
            "abuse_email": rdap.get("abuse_email"),
            "created_at": rdap.get("created_at"),
            "expires_at": rdap.get("expires_at"),
            "nameservers": list(rdap.get("nameservers") or []),
            "raw_sha256": rdap.get("raw_sha256"),
        },
        "dns": {
            "a": list(dns.get("a") or []),
            "aaaa": list(dns.get("aaaa") or []),
            "mx": list(dns.get("mx") or []),
            "ns": list(dns.get("ns") or []),
        },
        "tls": {
            "sha256": tls.get("sha256"),
            "issuer": tls.get("issuer"),
            "subject": tls.get("subject"),
            "not_after": tls.get("not_after"),
            "san": list(tls.get("san") or []),
        },
        "http": {
            "status": http.get("status"),
            "final_url": http.get("final_url"),
            "redirect_chain": list(http.get("redirect_chain") or []),
            "server": http.get("server"),
            "content_sha256": http.get("content_sha256")
            or detected.get("content_sha256"),
        },
        "page": {
            "fetch_status": detected.get("fetch_status"),
            "fetch_error": detected.get("fetch_error"),
            "favicon_sha256": evidence.get("favicon_sha256"),
            "clone_similarity": evidence.get("clone_similarity"),
            "web_risk": evidence.get("web_risk"),
        },
        "media": {
            "source": detected.get("media_source"),
            "kind": detected.get("media_kind"),
            "google_media_name": detected.get("google_media_name"),
            "review_id": detected.get("review_id"),
            "review_rating": detected.get("review_rating"),
            "branch_place_id": detected.get("branch_place_id"),
            "branch_name": detected.get("branch_name"),
            "categories": list(detected.get("categories") or []),
            "category_labels": list(detected.get("category_labels") or []),
            "confidence": detected.get("confidence"),
            "summary": detected.get("summary"),
            "reasons": list(detected.get("reasons") or []),
            "signals": list(detected.get("signals") or []),
            "engine": detected.get("engine"),
            "model": detected.get("model"),
            "content_sha256": detected.get("content_sha256"),
            "storage_key": detected.get("storage_key"),
            "media_url": detected.get("media_url"),
        },
        "fingerprints": {
            "detected_value_sha256": _canonical_sha256(detected),
            "expected_value_sha256": _canonical_sha256(expected),
        },
    }


async def build_evidence_packet(
    db: AsyncSession,
    tenant_id: str,
    alert_id: str,
    *,
    locale: str = "en",
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Build one evidence packet. Returns None for a foreign/missing alert."""
    alert = (
        await db.execute(
            select(GuardAlert).where(
                GuardAlert.id == str(alert_id),
                GuardAlert.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if alert is None:
        return None
    guide = await report_guide.build_report_guide(db, tenant_id, alert.id)
    if guide is None:
        return None
    brand = await db.get(GuardBrand, alert.brand_id)
    stamp = now or _utcnow()
    maps_rows = _maps_rows(alert)
    anchor = alert.submitted_at or alert.reported_at or stamp
    reminders = [
        {
            "weeks": weeks,
            "due_at": (anchor + timedelta(weeks=weeks)).isoformat(),
            "label": f"{weeks}-week re-check: confirm the listing/website is gone or fixed",
        }
        for weeks in RECHECK_WEEKS
    ]
    return {
        "alert_id": alert.id,
        "alert_type": alert.alert_type,
        "brand_name": brand.name if brand is not None else "",
        "locale": str(locale or "en")[:8],
        "generated_at": stamp.isoformat(),
        "complaint_text": str(guide.get("explanation") or ""),
        "form_url": str(guide.get("form_url") or ""),
        "fields": list(guide.get("fields") or []),
        "maps_urls": maps_rows,
        "maps_urls_csv": _maps_csv(maps_rows),
        "manifest": _manifest(alert),
        "submission_log": {
            "status": alert.status,
            "submitted_at": _iso(alert.submitted_at),
            "reported_at": _iso(alert.reported_at),
            "resolved_at": _iso(alert.resolved_at),
            "case_id": alert.case_id,
            "submission_channel": alert.submission_channel,
            "outcome": alert.outcome,
            "notes": alert.notes,
            "source": alert.source,
            "source_keyword": alert.source_keyword,
        },
        "recheck_reminders": reminders,
        "checklist": list(guide.get("checklist") or []),
        "notes": list(guide.get("notes") or []),
    }
