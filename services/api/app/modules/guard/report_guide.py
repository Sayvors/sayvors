"""Google Business Redressal Complaint Form guidance for Guard alerts.

Builds deterministic, copy-ready field values from the alert's own evidence.
No LLM is involved: every sentence is assembled from the listing/branch values
already recorded in the alert so complaints stay specific, factual and short.

Listing and unauthorized-edit alerts get Business Redressal Complaint Form
guidance. Website alerts get Safe Browsing + registrar/host abuse guidance
with English and Arabic abuse messages.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..users.models import User
from . import media_protection
from . import website_protection as web_protection
from .brand_protection import (
    ALERT_TYPE_DUPLICATE,
    ALERT_TYPE_FAKE,
    ALERT_TYPE_MEDIA,
    ALERT_TYPE_REVIEW_ANOMALY,
    ALERT_TYPE_TAMPER,
    GOOGLE_REDRESSAL_FORM_URL,
    MERCHANT_EXTORTION_FORM_URL,
    SAFE_BROWSING_REPORT_URL,
    _place_maps_url,
    is_website_alert_type,
)
from .models import GuardAlert, GuardBrand

CATEGORY_TITLE = "Title"
CATEGORY_ADDRESS = "Address"
CATEGORY_PHONE = "Phone number"
CATEGORY_WEBSITE = "Website"
CATEGORY_NOT_EXIST = "This business doesn't exist"

_FIELD_TO_CATEGORY = {
    "title": CATEGORY_TITLE,
    "name": CATEGORY_TITLE,
    "address": CATEGORY_ADDRESS,
    "address_lines": CATEGORY_ADDRESS,
    "phone_primary": CATEGORY_PHONE,
    "phone_additional": CATEGORY_PHONE,
    "phone": CATEGORY_PHONE,
    "website": CATEGORY_WEBSITE,
}
_CATEGORY_PRIORITY = {
    CATEGORY_WEBSITE: 5,
    CATEGORY_PHONE: 4,
    CATEGORY_ADDRESS: 3,
    CATEGORY_TITLE: 2,
    CATEGORY_NOT_EXIST: 1,
}
_FIELD_LABELS = {
    "title": "business name",
    "phone_primary": "phone number",
    "phone_additional": "phone number",
    "website": "website",
    "address": "address",
}
_MAX_CHANGES = 6


def _clean(value: Any) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", text).strip()


def _quoted(value: Any) -> str:
    text = _clean(value).strip("\"")
    return f'"{text}"' if text else ""


def _join_words(items: list[str]) -> str:
    values = [item for item in items if item]
    if len(values) <= 1:
        return values[0] if values else ""
    if len(values) == 2:
        return f"{values[0]} and {values[1]}"
    return ", ".join(values[:-1]) + f", and {values[-1]}"


def _unique_strings(value: Any, *, limit: int = 6) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = _clean(item)
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _official_context(expected: dict[str, Any]) -> list[str]:
    names = _unique_strings(expected.get("official_names"), limit=4)
    phones = _unique_strings(expected.get("official_phones"), limit=3)
    websites = _unique_strings(expected.get("official_websites"), limit=3)
    lines: list[str] = []
    if websites:
        lines.append(
            "Our official website"
            + ("s are " if len(websites) > 1 else " is ")
            + _join_words([_quoted(item) for item in websites])
            + "."
        )
    if phones:
        lines.append(
            "Our official phone number"
            + ("s are " if len(phones) > 1 else " is ")
            + _join_words([_quoted(item) for item in phones])
            + "."
        )
    if names:
        lines.append(
            "Our official Google Maps location"
            + ("s are listed as " if len(names) > 1 else " is listed as ")
            + _join_words([_quoted(item) for item in names])
            + "."
        )
    return lines


def _listing_facts(
    *,
    listing_name: str | None,
    detected: dict[str, Any],
    address: str | None,
) -> list[str]:
    facts: list[str] = []
    name = _clean(listing_name or detected.get("name"))
    if name:
        facts.append(f"The listing name is {_quoted(name)}.")
    phone = _clean(detected.get("phone"))
    if phone:
        facts.append(f"The phone number shown is {_quoted(phone)}.")
    website = _clean(detected.get("website"))
    if website:
        facts.append(f"The website shown is {_quoted(website)}.")
    clean_address = _clean(address or detected.get("address"))
    if clean_address:
        facts.append(f"The address shown is {_quoted(clean_address)}.")
    return facts


def _fake_listing_explanation(
    *,
    brand_name: str,
    listing_name: str | None,
    address: str | None,
    detected: dict[str, Any],
    expected: dict[str, Any],
) -> str:
    org = brand_name or "our business"
    lines = [
        f"I am authorised to submit this complaint on behalf of {org}. "
        f"This Google Maps listing is using our business name without permission."
    ]
    lines.extend(
        _listing_facts(
            listing_name=listing_name,
            detected=detected,
            address=address,
        )
    )

    phone = _clean(detected.get("phone"))
    website = _clean(detected.get("website"))
    clean_address = _clean(address or detected.get("address"))
    if phone or website:
        bits: list[str] = []
        if phone:
            bits.append("phone number")
        if website:
            bits.append("website")
        lines.append(
            f"The listing shows a {' and '.join(bits)} that we do not own or use."
        )
        if phone:
            lines.append(
                f"If a customer calls {_quoted(phone)}, they are not reaching {org}."
            )
        if website:
            lines.append(
                f"A customer who opens {_quoted(website)} is not being sent to an official {org} page."
            )
    if clean_address:
        lines.append(f"We do not operate a {org} branch at {clean_address}.")

    lines.extend(_official_context(expected))
    lines.append(
        "We did not authorise this listing or anyone to use our name at this location. "
        "Customers can mistake it for our real business. Please review the listing and "
        "remove it, or tell us what verification you need from us."
    )
    return "\n\n".join(line for line in lines if line)


def _change_text(change: dict[str, Any]) -> tuple[str, str] | None:
    field = _clean(change.get("field")).lower()
    label = _clean(change.get("label")) or _FIELD_LABELS.get(field, field)
    old = _clean(change.get("old"))
    new = _clean(change.get("new"))
    if not old and not new:
        return None
    if old and new:
        return f"old:{old}", f"The {label} was changed from {_quoted(old)} to {_quoted(new)}."
    if old:
        return f"old:{old}", f"The {label} {_quoted(old)} was removed."
    return f"new:{new}", f"A new {label}, {_quoted(new)}, was added."


def _tamper_fields(alert: GuardAlert) -> list[dict[str, Any]]:
    detected = alert.detected_value or {}
    expected = alert.expected_value or {}
    raw_changes = detected.get("changes")
    changes: list[dict[str, Any]] = [
        item for item in raw_changes if isinstance(item, dict)
    ] if isinstance(raw_changes, list) else []
    if changes:
        return changes[:_MAX_CHANGES]
    # Fallback for legacy alerts that stored only flat detected/expected values.
    labels = {
        "name": ("title", "business name", expected.get("name")),
        "phone": ("phone_primary", "phone number", expected.get("phone")),
        "website": ("website", "website", expected.get("website")),
    }
    out: list[dict[str, Any]] = []
    for key, (field, label, old) in labels.items():
        new = detected.get(key)
        if _clean(new) and _clean(new) != _clean(old):
            out.append({
                "field": field,
                "label": label,
                "old": old,
                "new": new,
            })
    return out


def _tamper_explanation(
    *,
    brand_name: str,
    listing_name: str | None,
    address: str | None,
    changes: list[dict[str, Any]],
) -> str:
    org = brand_name or "our business"
    branch = _clean(listing_name) or "our official listing"
    lines = [
        f"I am authorised to submit this complaint on behalf of {org}. "
        f"Our official Google Business Profile for {_quoted(branch)} was changed without our permission."
    ]
    if _clean(address):
        lines.append(f"The official branch address is {_quoted(address)}.")
    change_lines = [
        text for text in (_change_text(change) for change in changes) if text
    ]
    for _key, text in change_lines:
        lines.append(text)
    lines.append(
        "We did not request or approve these changes. The new information is not ours "
        "and can mislead customers who are trying to contact this branch. Please review "
        "the edit history on this listing and restore the official details that were "
        "shown before the change."
    )
    return "\n\n".join(lines)


APWG_REPORT_EMAIL = "reportphishing@apwg.org"
GOOGLE_ADS_TRADEMARK_URL = "https://support.google.com/google-ads/answer/176378"

_WEBSITE_SIGNAL_LABELS_AR = {
    "brand_in_domain": "اسم العلامة يظهر في النطاق",
    "brand_in_url_path": "اسم العلامة يظهر في مسار الرابط",
    "brand_in_subdomain": "اسم العلامة يظهر في النطاق الفرعي",
    "homoglyph_domain": "النطاق يستخدم حروفاً متشابهة (homoglyph)",
    "shared_hosting": "مستضاف على منصة استضافة مجانية/مشتركة",
    "typo_domain": "النطاق يشبه علامتك (خطأ إملائي)",
    "suspicious_keyword": "النطاق يحتوي كلمة مشبوهة (login/support/secure)",
    "multiple_suspicious_keywords": "النطاق يحتوي عدة كلمات مشبوهة",
    "high_risk_keyword": "النطاق يحتوي كلمة عالية الخطورة (login/payment/verify)",
    "suspicious_tld": "النطاق يستخدم امتداداً كثير الإساءة",
    "hyphenated_domain": "النطاق يستخدم صياغة العلامة بشرطة",
    "brand_mentioned_on_page": "الصفحة تذكر علامتك",
    "brand_in_title": "العلامة تظهر في عنوان الصفحة",
    "login_form": "الصفحة تحتوي نموذج دخول أو حقل كلمة مرور",
    "payment_form": "الصفحة تحتوي حقول دفع/بطاقة",
    "otp_form": "الصفحة تطلب رمز تحقق (OTP)",
    "official_claim": "الصفحة تدّعي أنها الموقع الرسمي",
    "agent_claim": "الصفحة تدّعي أنها فرع/وكيل/موزع رسمي",
    "official_phone_found": "الصفحة تعرض هاتفاً رسمياً",
    "official_address_found": "الصفحة تعرض عنواناً رسمياً",
    "favicon_matches_official": "أيقونة الموقع تطابق موقعك الرسمي",
    "page_cloned_from_official": "نص الصفحة مشابه لموقعك الرسمي",
    "newly_registered_domain": "النطاق مسجّل حديثاً (أقل من 90 يوماً)",
    "parked_domain": "النطاق يبدو موقوفاً أو معروضاً للبيع",
    "no_mx_record": "لا يوجد سجل بريد (MX) للنطاق",
    "redirects_to_official": "الموقع يعيد التوجيه إلى نطاقك الرسمي",
    "web_risk_flagged": "Google Web Risk يشير إلى أن الرابط خطر",
    "unexpected_official_subdomain": "نطاق فرعي على نطاقك الرسمي وُجد في سجلات الشفافية",
}


def _website_abuse_message(
    *,
    brand_name: str,
    domain: str,
    url: str,
    title: str,
    signals: list[str],
    labels: list[str],
    official_domains: list[str],
    arabic: bool,
) -> str:
    org = brand_name or ("our business" if not arabic else "نشاطنا التجاري")
    if arabic:
        reason_text = "; ".join(
            _WEBSITE_SIGNAL_LABELS_AR.get(code, code.replace("_", " "))
            for code in signals
        ) or "يستخدم اسم علامتنا التجارية خارج نطاقاتنا الرسمية"
        lines = [
            "السلام عليكم،",
            "",
            f"أنا مفوّض بإرسال هذا البلاغ باسم {org}.",
            "",
            "هذا الموقع يستخدم اسم علامتنا التجارية دون إذن وليس من مواقعنا الرسمية:",
            f"- الرابط: {url or '-'}",
            f"- النطاق: {domain or '-'}",
            f"- عنوان الصفحة: {title or '-'}",
            f"- سبب الإشارة: {reason_text}",
        ]
        if official_domains:
            lines.append(f"- مواقعنا الرسمية: {', '.join(official_domains)}")
        lines.extend([
            "",
            "لم نصرّح بهذا الموقع ولم نأذن لأي جهة باستخدام اسمنا عليه. "
            "نرجو مراجعة النطاق واتخاذ الإجراء المناسب وفق سياسة الاستخدام المقبول.",
            "",
            "شكراً.",
        ])
        return "\n".join(lines)
    reason_text = "; ".join(labels) or (
        "it uses our brand name outside our official domains"
    )
    lines = [
        "Hello,",
        "",
        f"I am authorised to submit this abuse report on behalf of {org}.",
        "",
        "This website uses our brand name without permission and is not one of our official websites:",
        f"- URL: {url or '-'}",
        f"- Domain: {domain or '-'}",
        f"- Page title: {title or '-'}",
        f"- Why it was flagged: {reason_text}",
    ]
    if official_domains:
        lines.append(f"- Our official website(s): {', '.join(official_domains)}")
    lines.extend([
        "",
        "We did not authorise this website or anyone to use our name on it. "
        "Please review the domain and take appropriate action under your acceptable use policy.",
        "",
        "Thank you.",
    ])
    return "\n".join(lines)


def _website_guide(alert: GuardAlert, brand_name: str) -> dict[str, Any]:
    detected = alert.detected_value or {}
    expected = alert.expected_value or {}
    evidence = (
        detected.get("evidence")
        if isinstance(detected.get("evidence"), dict)
        else {}
    )
    rdap = evidence.get("rdap") if isinstance(evidence.get("rdap"), dict) else {}
    registrar = _clean(detected.get("registrar") or (rdap or {}).get("registrar"))
    abuse_email = _clean(detected.get("abuse_email") or (rdap or {}).get("abuse_email"))
    domain_created = _clean(
        detected.get("domain_created_at") or (rdap or {}).get("created_at")
    )
    domain = _clean(detected.get("domain")) or str(alert.place_id or "").removeprefix("web:")
    url = _clean(detected.get("url")) or (f"https://{domain}/" if domain else "")
    title = _clean(alert.listing_name or detected.get("title")) or domain
    is_subdomain = alert.alert_type == web_protection.ALERT_TYPE_SUBDOMAIN
    official_root = _clean(detected.get("official_root"))
    signals = [
        str(item)
        for item in (detected.get("signals") or [])
        if str(item or "").strip()
    ]
    labels = [
        str(item)
        for item in (detected.get("signal_labels") or [])
        if str(item or "").strip()
    ]
    if not labels:
        labels = web_protection.signal_labels(signals)
    official_domains = _unique_strings(expected.get("official_domains"), limit=10)
    registrar_url = (
        web_protection.REGISTRAR_LOOKUP_URL.format(domain=domain) if domain else ""
    )
    english = _website_abuse_message(
        brand_name=brand_name,
        domain=domain,
        url=url,
        title=title,
        signals=signals,
        labels=labels,
        official_domains=official_domains,
        arabic=False,
    )
    arabic = _website_abuse_message(
        brand_name=brand_name,
        domain=domain,
        url=url,
        title=title,
        signals=signals,
        labels=labels,
        official_domains=official_domains,
        arabic=True,
    )
    if is_subdomain:
        fields: list[dict[str, Any]] = [
            {
                "key": "subdomain",
                "label": "Subdomain found in Certificate Transparency logs",
                "value": domain,
                "hint": "This hostname sits under your official domain.",
                "multiline": False,
                "copyable": bool(domain),
            },
        ]
        if official_root:
            fields.append({
                "key": "official_root",
                "label": "Official domain",
                "value": official_root,
                "hint": "The parent domain registered to your business.",
                "multiline": False,
                "copyable": True,
            })
        fields.append({
            "key": "website_url",
            "label": "Subdomain URL",
            "value": url,
            "hint": "Open this URL and verify whether it is yours.",
            "multiline": False,
            "copyable": bool(url),
        })
        if registrar:
            fields.append({
                "key": "registrar",
                "label": "Registrar",
                "value": registrar,
                "hint": "The registrar for the domain.",
                "multiline": False,
                "copyable": True,
            })
        if abuse_email:
            fields.append({
                "key": "abuse_email",
                "label": "Registrar abuse email",
                "value": abuse_email,
                "hint": "Contact the registrar if this subdomain is not yours.",
                "multiline": False,
                "copyable": True,
            })
        fields.append({
            "key": "safe_browsing_url",
            "label": "Google Safe Browsing report page",
            "value": SAFE_BROWSING_REPORT_URL,
            "hint": "Only use this if the page is impersonating your brand without permission.",
            "multiline": False,
            "copyable": True,
        })
        fields.append({
            "key": "why_flagged",
            "label": "Why it was flagged",
            "value": "; ".join(labels),
            "hint": "Deterministic evidence from the scan.",
            "multiline": True,
            "copyable": bool(labels),
        })
        checklist = [
            "Confirm whether you or your team created this subdomain.",
            "Check your DNS A/CNAME records and hosting for this exact hostname.",
            "If it is NOT yours: remove any dangling DNS record, revoke unused hosting, "
            "change your DNS/registrar passwords, enable 2FA, and report the URL to Safe Browsing.",
            "If it IS yours: go back to Sayvors Guard and click "
            "\"This is my official/partner website\" to approve it and stop future alerts.",
        ]
        notes = [
            "Sayvors never changes your DNS or reports on your behalf.",
            "Subdomains of your official domain normally count as official; this alert "
            "means a new high-risk subdomain certificate appeared after your brand profile "
            "was created.",
            "If you did not create this subdomain, treat it as a possible DNS or hosting "
            "compromise and rotate credentials.",
        ]
        category_reason = (
            "This is a newly seen subdomain of your official domain from Certificate "
            "Transparency logs. Verify it is yours; approve it in Sayvors if it is, or "
            "investigate your DNS/hosting if it is not."
        )
    else:
        fields = [
            {
                "key": "domain",
                "label": "Suspicious domain",
                "value": domain,
                "hint": "The domain that uses your brand name without permission.",
                "multiline": False,
                "copyable": bool(domain),
            },
            {
                "key": "website_url",
                "label": "Suspicious website URL",
                "value": url,
                "hint": "Submit this exact URL to Google Safe Browsing and your registrar/host.",
                "multiline": False,
                "copyable": bool(url),
            },
            {
                "key": "why_flagged",
                "label": "Why it was flagged",
                "value": "; ".join(labels),
                "hint": "Deterministic evidence from the scan.",
                "multiline": True,
                "copyable": bool(labels),
            },
            {
                "key": "safe_browsing_url",
                "label": "Google Safe Browsing report page",
                "value": SAFE_BROWSING_REPORT_URL,
                "hint": "Open this page, paste the suspicious URL and submit the report yourself.",
                "multiline": False,
                "copyable": True,
            },
        ]
        if registrar or abuse_email:
            fields.append({
                "key": "registrar_contact",
                "label": "Registrar / abuse contact (from RDAP)",
                "value": " · ".join(
                    part for part in (registrar, abuse_email) if part
                ),
                "hint": "Send the abuse report below to this registrar abuse contact.",
                "multiline": False,
                "copyable": True,
            })
        fields.append({
            "key": "registrar_lookup_url",
            "label": "Find the registrar / abuse contact (ICANN Lookup)",
            "value": registrar_url,
            "hint": "Look up the domain's registrar and send the abuse message to its abuse contact.",
            "multiline": False,
            "copyable": bool(registrar_url),
        })
        if domain_created:
            fields.append({
                "key": "domain_created_at",
                "label": "Domain registered on",
                "value": domain_created,
                "hint": "Registration date from RDAP.",
                "multiline": False,
                "copyable": True,
            })
        fields.extend([
            {
                "key": "abuse_report_en",
                "label": "Abuse report message (English)",
                "value": english,
                "hint": "Paste this into the registrar's or hosting provider's abuse form/email.",
                "multiline": True,
                "copyable": True,
            },
            {
                "key": "abuse_report_ar",
                "label": "رسالة البلاغ للشركة المسجّلة / المستضيف (العربية)",
                "value": arabic,
                "hint": "Arabic version of the same abuse report.",
                "multiline": True,
                "copyable": True,
            },
            {
                "key": "apwg_email",
                "label": "Optional: forward the URL to APWG",
                "value": APWG_REPORT_EMAIL,
                "hint": "The Anti-Phishing Working Group accepts phishing URLs by email.",
                "multiline": False,
                "copyable": True,
            },
        ])
        checklist = [
            "Open the Google Safe Browsing report page and submit the suspicious URL.",
            "Find the registrar and its abuse contact on ICANN Lookup "
            "(or use the RDAP contact above when present).",
            "Send the English or Arabic abuse report message below to the registrar's abuse address "
            "(and to the hosting provider if it is different).",
            "Never enter your password, OTP or card details on the suspicious website.",
            "Optionally forward the URL to reportphishing@apwg.org.",
            "Come back to Sayvors Guard and mark this alert reported.",
        ]
        notes = [
            "Sayvors never reports on your behalf. You submit every report yourself.",
            "Google and the registrar decide what action to take; Sayvors cannot guarantee removal.",
            "If the website was reached through a Google Ad, you can also use Google's trademark "
            f"complaint form: {GOOGLE_ADS_TRADEMARK_URL}",
            "For persistent impersonation, consider a UDRP or .sa domain dispute with your "
            "trademark evidence.",
        ]
        category_reason = (
            "This is a website impersonation alert, not a Google Maps listing. "
            "Use Google Safe Browsing and the domain registrar/host abuse contact instead of "
            "the Business Redressal Complaint Form."
        )
    return {
        "alert_id": alert.id,
        "alert_type": alert.alert_type,
        "brand_name": brand_name,
        "listing_name": title,
        "category": "Website",
        "category_reason": category_reason,
        "form_url": SAFE_BROWSING_REPORT_URL,
        "maps_url": None,
        "fields": fields,
        "explanation": english,
        "checklist": checklist,
        "notes": notes,
    }


def _choose_category(alert: GuardAlert, changes: list[dict[str, Any]]) -> tuple[str, str]:
    detected = alert.detected_value or {}
    reasons = set(
        str(item) for item in (detected.get("reasons") or [])
        if isinstance(item, str)
    )
    if alert.alert_type == ALERT_TYPE_FAKE:
        candidates: list[tuple[str, str]] = []
        if _clean(detected.get("website")) and (
            "website_not_official" in reasons or not reasons
        ):
            candidates.append((
                CATEGORY_WEBSITE,
                "The website field on this listing is not one of your official domains. "
                "Choose Website and quote the listing website in the explanation.",
            ))
        if _clean(detected.get("phone")) and (
            "phone_not_official" in reasons or not reasons
        ):
            candidates.append((
                CATEGORY_PHONE,
                "The phone number on this listing is not one of your official numbers. "
                "Choose Phone number and quote the listing phone in the explanation.",
            ))
        if _clean(alert.address or detected.get("address")):
            candidates.append((
                CATEGORY_ADDRESS,
                "The listing shows an address where you do not operate. Choose Address "
                "and quote the listing address in the explanation.",
            ))
        candidates.append((
            CATEGORY_TITLE,
            "The listing uses your brand name without permission. Choose Title and quote "
            "the listing name in the explanation.",
        ))
        # Prefer the most specific malicious field; keep Title as fallback.
        for category in (CATEGORY_WEBSITE, CATEGORY_PHONE, CATEGORY_ADDRESS, CATEGORY_TITLE):
            for candidate, reason in candidates:
                if candidate == category:
                    return candidate, reason
        return CATEGORY_TITLE, "Choose Title for a listing using your brand name without permission."

    categories: list[str] = []
    for change in changes:
        field = _clean(change.get("field")).lower()
        category = _FIELD_TO_CATEGORY.get(field)
        if category and category not in categories:
            categories.append(category)
    if categories:
        primary = max(categories, key=lambda item: _CATEGORY_PRIORITY.get(item, 0))
        extra = [item for item in categories if item != primary]
        reason = (
            f"The {primary.lower()} on this official branch was changed without permission. "
            f"Choose {primary}."
        )
        if extra:
            reason += (
                f" The explanation also quotes the {', '.join(item.lower() for item in extra)} "
                "changes."
            )
        return primary, reason
    return (
        CATEGORY_TITLE,
        "The official branch details were changed. Choose the field that was changed most "
        "seriously, and list every change in the explanation.",
    )


def _duplicate_guide(alert: GuardAlert, brand_name: str) -> dict[str, Any]:
    """Google Maps duplicate-listing remedy (not the Redressal form).

    A duplicate is usually a Google-created copy of an official branch. The
    correct path is a Maps edit ("Duplicate of another place"), not an
    impersonation complaint, and merging has side effects the owner must know.
    """
    detected = alert.detected_value or {}
    listing_name = _clean(alert.listing_name or detected.get("name")) or None
    official_name = _clean(detected.get("duplicate_of_name")) or None
    official_place = _clean(detected.get("duplicate_of_place_id")) or None
    maps_url = _place_maps_url(alert.place_id, alert.google_maps_uri)
    official_url = _place_maps_url(official_place) if official_place else None
    address = _clean(alert.address) or None
    phone = _clean(detected.get("phone")) or None
    brand_part = f" of {brand_name}" if brand_name else ""
    explanation = (
        f'This Google listing ("{listing_name or alert.place_id}") duplicates one of '
        f"our official branches{brand_part}. "
        + (f"Official branch: {official_name}. " if official_name else "")
        + (f"Official listing: {official_url}. " if official_url else "")
        + (f"The duplicate shows {address}. " if address else "")
        + (f"The duplicate shows phone {phone}. " if phone else "")
        + "Please mark it as a duplicate of the official place and merge it, so "
        "customers are not split between two listings."
    )
    fields = [
        {
            "key": "maps_url",
            "label": "Duplicate listing URL",
            "value": maps_url or "",
            "hint": "Open this listing on Google Maps and use Suggest an edit.",
            "multiline": False,
            "copyable": bool(maps_url),
        },
        {
            "key": "official_url",
            "label": "Official branch URL",
            "value": official_url or "",
            "hint": "The official listing the duplicate should merge into.",
            "multiline": False,
            "copyable": bool(official_url),
        },
        {
            "key": "explanation",
            "label": "Why this is a duplicate",
            "value": explanation,
            "hint": "Paste this into the edit note if Google asks for details.",
            "multiline": True,
            "copyable": True,
        },
    ]
    return {
        "alert_id": alert.id,
        "alert_type": alert.alert_type,
        "brand_name": brand_name,
        "listing_name": listing_name,
        "category": "Duplicate listing",
        "category_reason": (
            "This listing matches an official branch, so it needs the duplicate "
            "remedy instead of a fake-listing report."
        ),
        "form_url": maps_url or "",
        "maps_url": maps_url,
        "fields": fields,
        "explanation": explanation,
        "checklist": [
            "Open the duplicate listing on Google Maps.",
            "Choose Suggest an edit → Close or remove → Duplicate of another place.",
            "Select the official branch as the place this duplicates.",
            "Add the explanation below if Google asks for a note.",
            "Return to Sayvors Guard and mark this alert reported.",
        ],
        "notes": [
            "Merging is done by Google; it may take days or weeks and can be refused.",
            "Reviews usually combine into the surviving listing, but owner replies on "
            "the duplicate can be lost. Export any important replies first.",
            "Do not use the Business Redressal form for a duplicate: it is for "
            "fraudulent or misleading content, not for merging your own listings.",
        ],
    }


def _review_anomaly_guide(alert: GuardAlert, brand_name: str) -> dict[str, Any]:
    """Review-bombing/extortion guidance (extortion form, not Redressal)."""
    detected = alert.detected_value or {}
    current = detected.get("current") or {}
    previous = detected.get("previous") or {}
    reasons = [str(item) for item in (detected.get("reasons") or [])]
    maps_url = _place_maps_url(alert.place_id)
    explanation = (
        f"A sudden review change was detected for {brand_name or 'our business'}"
        f"{' (' + ', '.join(reasons) + ')' if reasons else ''}. "
        f"Rating went from {previous.get('rating')} to {current.get('rating')} and "
        f"the review count from {previous.get('count')} to {current.get('count')}, "
        f"with {current.get('low_star_24h') or 0} low-star review(s) in 24 hours. "
        "We believe this is coordinated fake review activity"
        + (
            " and we received a demand for payment to stop or remove it."
            if "extortion" in str(detected.get("summary") or "").lower()
            else "."
        )
    )
    return {
        "alert_id": alert.id,
        "alert_type": alert.alert_type,
        "brand_name": brand_name,
        "listing_name": alert.listing_name,
        "category": "Review anomaly / extortion",
        "category_reason": (
            "Sudden low-star reviews or a rating/count drop need Google's "
            "review-integrity or merchant-extortion path."
        ),
        "form_url": MERCHANT_EXTORTION_FORM_URL,
        "maps_url": maps_url,
        "fields": [
            {
                "key": "public_url",
                "label": "Public URL for the location",
                "value": maps_url or "",
                "hint": "Paste your official Google Maps listing URL.",
                "multiline": False,
                "copyable": bool(maps_url),
            },
            {
                "key": "explanation",
                "label": "What happened",
                "value": explanation,
                "hint": "Describe the review burst, any demand for payment, and dates.",
                "multiline": True,
                "copyable": True,
            },
        ],
        "explanation": explanation,
        "checklist": [
            "Open the reviews page in Sayvors and note the new 1-2 star reviews (dates, names, text).",
            "Report each fake review to Google from the review itself (Report review).",
            "If someone demanded payment, open Google's merchant extortion form.",
            "Keep evidence: screenshots, reviewer names, dates, and any message you received.",
            "Return to Sayvors Guard and mark this alert reported.",
        ],
        "notes": [
            "Google's Redressal form is for listing content, not review attacks.",
            "Never pay the attacker; paying often increases the abuse.",
            "If you feel unsafe, contact local authorities as well.",
        ],
    }


def _media_guide(alert: GuardAlert, brand_name: str) -> dict[str, Any]:
    """Copy-ready guidance for a suspicious gallery/review photo."""
    detected = alert.detected_value or {}
    source = str(detected.get("media_source") or "gallery")
    is_review = source == "review"
    branch_place_id = _clean(
        detected.get("branch_place_id") or detected.get("official_place_id")
    )
    maps_url = _place_maps_url(branch_place_id, alert.google_maps_uri)
    listing_name = (
        _clean(alert.listing_name or detected.get("branch_name"))
        or "our official location"
    )
    categories = [
        str(item) for item in (detected.get("categories") or []) if str(item).strip()
    ]
    raw_labels = [
        str(item)
        for item in (detected.get("category_labels") or [])
        if str(item).strip()
    ]
    labels = raw_labels or [
        media_protection.CATEGORY_LABELS.get(item, item) for item in categories
    ]
    summary = _clean(detected.get("summary"))
    reasons = _unique_strings(detected.get("reasons"), limit=4)
    sha = _clean(detected.get("content_sha256"))
    confidence = detected.get("confidence")
    confidence_text = (
        f"Detection confidence: {round(float(confidence) * 100)}%. "
        if isinstance(confidence, (int, float))
        else ""
    )
    review_rating = detected.get("review_rating")
    media_label = "customer review photo" if is_review else "gallery or profile photo"
    what = "; ".join(labels) or "content that needs review"
    explanation = (
        f"Our official Google Business Profile location \"{listing_name}\""
        + (f" ({brand_name})" if brand_name else "")
        + f" shows a {media_label}"
        + (
            f" attached to a {review_rating}-star customer review"
            if is_review and review_rating
            else ""
        )
        + f" that Sayvors Guard flagged as {what}. "
        + (f"{summary} " if summary else "")
        + (f"Reasons: {'; '.join(reasons)}. " if reasons else "")
        + confidence_text
        + (f"Photo SHA-256 fingerprint: {sha}. " if sha else "")
        + "Please review this media and remove or restrict it if it violates "
        "Google's policies for business profiles or reviews. We are the "
        "verified owner of this business location."
    )
    if is_review:
        media_location = "Photo attached to a customer review on this location"
        checklist = [
            "Open this official branch's reviews on Google Maps and locate the flagged review photo.",
            "Use the review's Report review / Report photo option and explain that the image contains the issue described below. Google's API does not let the business delete a customer's review photo.",
            "If the photo is from the owner gallery or profile instead, use Google Business Profile > Photos.",
            "Review the photo yourself first: the category is automated and advisory.",
            "Attach the stored preview or evidence packet; do not redistribute illegal or abusive imagery.",
            "Return to Sayvors Guard and mark this alert reported after you submit.",
        ]
    else:
        media_location = "Photo in the official Google Business Profile gallery/profile"
        checklist = [
            "Open this branch's alert in Sayvors Guard and use 'Delete from Google gallery' to remove the photo with the connected Google owner account (explicit owner action). You can also open Google Business Profile > Photos and delete it there.",
            "If the photo is not yours to delete, use the photo's report option or submit the Google Business Redressal Complaint Form with the fields below.",
            "Paste the exact Google Maps URL and the explanation below so Google can find the location.",
            "Review the photo yourself first: the category is automated and advisory.",
            "Attach the stored preview or evidence packet; do not redistribute illegal or abusive imagery.",
            "Return to Sayvors Guard and mark this alert reported after you submit.",
        ]
    return {
        "alert_id": alert.id,
        "alert_type": alert.alert_type,
        "brand_name": brand_name,
        "listing_name": listing_name,
        "category": "Suspicious media on an official location",
        "category_reason": (
            "Gallery and review photos are reviewed manually by Google; report "
            "the photo through Maps/Business Profile or the Business Redressal "
            "Complaint Form. Sayvors never deletes or reports media for you."
        ),
        "form_url": GOOGLE_REDRESSAL_FORM_URL,
        "maps_url": maps_url,
        "fields": [
            {
                "key": "public_url",
                "label": "What is the public URL for the location",
                "value": maps_url or "",
                "hint": "Paste this exact Google Maps URL for your official branch.",
                "multiline": False,
                "copyable": bool(maps_url),
            },
            {
                "key": "media_location",
                "label": "Where the media appears",
                "value": media_location,
                "hint": "Tells Google whether to look in the gallery or on a review.",
                "multiline": False,
                "copyable": True,
            },
            {
                "key": "what_was_found",
                "label": "What was found in the media",
                "value": "; ".join(labels) or "Suspicious media",
                "hint": "Automated category labels; verify the image yourself first.",
                "multiline": False,
                "copyable": True,
            },
            {
                "key": "media_fingerprint",
                "label": "Photo SHA-256 fingerprint",
                "value": sha,
                "hint": "Useful when describing the exact image to Google.",
                "multiline": False,
                "copyable": bool(sha),
            },
            {
                "key": "explanation",
                "label": "Why you believe the content is malicious",
                "value": explanation,
                "hint": "Paste the full explanation; it names the branch and the reported issue.",
                "multiline": True,
                "copyable": True,
            },
        ],
        "explanation": explanation,
        "checklist": checklist,
        "notes": [
            "Sayvors never deletes photos or submits reports to Google automatically.",
            "Google's Business Profile API exposes owner gallery media and review-attached media only; customer-contributed Maps photos and Street View/360 imagery are not covered.",
            "The classification is automated and advisory; review the photo yourself before reporting.",
            "Previews of abusive, sexual or illegal imagery are not copied into Sayvors storage; inspect the original on Google Maps.",
            "Google decides what action to take and response times vary; Sayvors cannot guarantee removal.",
            "Do not redistribute illegal, abusive or sexual imagery; keep it only for reporting.",
            "This is not legal advice.",
        ],
    }


async def build_report_guide(
    db: AsyncSession,
    tenant_id: str,
    alert_id: str,
    *,
    user: User | None = None,
) -> dict[str, Any] | None:
    """Return copy-ready Google Redressal form guidance for one listing alert."""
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
    if is_website_alert_type(alert.alert_type):
        brand = await db.get(GuardBrand, alert.brand_id)
        brand_name = _clean(brand.name if brand is not None else "")
        return _website_guide(alert, brand_name)
    if alert.alert_type == ALERT_TYPE_DUPLICATE:
        brand = await db.get(GuardBrand, alert.brand_id)
        brand_name = _clean(brand.name if brand is not None else "")
        return _duplicate_guide(alert, brand_name)
    if alert.alert_type == ALERT_TYPE_REVIEW_ANOMALY:
        brand = await db.get(GuardBrand, alert.brand_id)
        brand_name = _clean(brand.name if brand is not None else "")
        return _review_anomaly_guide(alert, brand_name)
    if alert.alert_type == ALERT_TYPE_MEDIA:
        brand = await db.get(GuardBrand, alert.brand_id)
        brand_name = _clean(brand.name if brand is not None else "")
        return _media_guide(alert, brand_name)
    if alert.alert_type not in (ALERT_TYPE_FAKE, ALERT_TYPE_TAMPER):
        raise ValueError("This alert type does not use the Google Business Redressal form.")

    brand = await db.get(GuardBrand, alert.brand_id)
    brand_name = _clean(brand.name if brand is not None else "")
    detected = alert.detected_value or {}
    expected = alert.expected_value or {}
    listing_name = _clean(alert.listing_name or detected.get("name")) or None
    maps_url = _place_maps_url(alert.place_id, alert.google_maps_uri)

    changes = _tamper_fields(alert) if alert.alert_type == ALERT_TYPE_TAMPER else []
    category, category_reason = _choose_category(alert, changes)
    if alert.alert_type == ALERT_TYPE_TAMPER:
        explanation = _tamper_explanation(
            brand_name=brand_name,
            listing_name=listing_name,
            address=_clean(alert.address) or None,
            changes=changes,
        )
    else:
        explanation = _fake_listing_explanation(
            brand_name=brand_name,
            listing_name=listing_name,
            address=_clean(alert.address) or None,
            detected=detected,
            expected=expected,
        )

    full_name = " ".join(
        part
        for part in (
            _clean(getattr(user, "first_name", None)),
            _clean(getattr(user, "last_name", None)),
        )
        if part
    ).strip()
    contact_email = _clean(getattr(user, "email", None)) or _clean(
        brand.alert_email if brand is not None else ""
    )
    org_name = brand_name or "Your business name"

    fields = [
        {
            "key": "full_name",
            "label": "Full name",
            "value": full_name,
            "hint": "Use your own name, even if you are submitting for the business.",
            "multiline": False,
            "copyable": bool(full_name),
        },
        {
            "key": "contact_email",
            "label": "Contact email address",
            "value": contact_email,
            "hint": "Use an email address Google can contact you at.",
            "multiline": False,
            "copyable": bool(contact_email),
        },
        {
            "key": "organisation",
            "label": "Name of the entity or organisation that is getting impacted",
            "value": org_name,
            "hint": "Use the exact brand/business name.",
            "multiline": False,
            "copyable": bool(brand_name),
        },
        {
            "key": "public_url",
            "label": "What is the public URL for the location",
            "value": maps_url or "",
            "hint": "Paste this exact Google Maps URL into the location URL field.",
            "multiline": False,
            "copyable": bool(maps_url),
        },
        {
            "key": "explanation",
            "label": "Why you believe the content is malicious",
            "value": explanation,
            "hint": "Paste the full explanation. It quotes the exact listing details and "
            "explains how customers could be misled.",
            "multiline": True,
            "copyable": True,
        },
    ]

    checklist = [
        "Open the Google Business Redressal Complaint Form.",
        "Use your own full name in the form, even if you are reporting for the business.",
        f'Under "Identify the content", choose "{category}".',
        "Paste the exact Google Maps URL into the public URL field.",
        "Paste the explanation exactly as written below. It quotes the listing details.",
        "Attach a screenshot only if it helps show the listing or your official branch.",
        "After Google accepts the form, return to Sayvors Guard and mark this alert reported.",
    ]
    notes = [
        "Google says it cannot guarantee action or provide status updates after submission.",
        "If you have several fake listings, add their Google Maps URLs to the same form "
        "(Google recommends 10 to 100 URLs per complaint) so they can be reviewed together.",
        "Do not use this form for a simple correction to your own listing. It is for "
        "fraudulent or misleading content related to a name, phone number, address or URL.",
    ]
    return {
        "alert_id": alert.id,
        "alert_type": alert.alert_type,
        "brand_name": brand_name,
        "listing_name": listing_name,
        "category": category,
        "category_reason": category_reason,
        "form_url": GOOGLE_REDRESSAL_FORM_URL,
        "maps_url": maps_url,
        "fields": fields,
        "explanation": explanation,
        "checklist": checklist,
        "notes": notes,
    }
