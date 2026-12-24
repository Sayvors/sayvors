"""Sayvors Guard website brand protection (Phase 1).

Scans a brand for lookalike domains, websites impersonating the brand
(login/payment forms or official-site claims), and websites claiming to be an
authorized branch/agent without being on the owner's official or approved
domain list.

Discovery is intentionally bounded and high-signal:

* Brand-name web searches through the existing keyless public-web search helper.
* Certificate Transparency log lookups for ASCII brand tokens.
* At most a small number of pages are fetched through the SSRF-safe,
  DNS-pinned fetcher; every result is matched with deterministic rules. No LLM
  is in the decision path.

The module does not persist alerts itself. It returns findings so the brand
scan can upsert them through Guard's existing deduplication, notification and
email batching code.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

from ...config import settings

from . import website_discovery as web_discovery
from . import website_evidence as web_evidence
from .website_discovery import (
    IGNORED_DOMAIN_SUFFIXES,
    PATH_HOSTS,
    PRIVATE_SUFFIXES,
    SECOND_LEVEL_SUFFIXES,
    SHARED_HOSTING_SUFFIXES,
    host_matches_set,
    idn_skeleton,
    is_ignored_host,
    is_shared_hosting_host,
    normalize_host,
    normalize_web_url,
    registrable_domain,
)

logger = logging.getLogger(__name__)

ALERT_TYPE_LOOKALIKE = "LOOKALIKE_DOMAIN"
ALERT_TYPE_IMPERSONATION = "WEBSITE_IMPERSONATION"
ALERT_TYPE_AGENT = "UNAUTHORIZED_AGENT_SITE"
ALERT_TYPE_SUBDOMAIN = "UNEXPECTED_SUBDOMAIN"
WEBSITE_ALERT_TYPES = (
    ALERT_TYPE_LOOKALIKE,
    ALERT_TYPE_IMPERSONATION,
    ALERT_TYPE_AGENT,
    ALERT_TYPE_SUBDOMAIN,
)
WEBSITE_ALERT_TYPE_RANK = {
    ALERT_TYPE_LOOKALIKE: 1,
    ALERT_TYPE_SUBDOMAIN: 1,
    ALERT_TYPE_AGENT: 2,
    ALERT_TYPE_IMPERSONATION: 3,
}

SAFE_BROWSING_REPORT_URL = (
    "https://safebrowsing.google.com/safebrowsing/report_phish/"
)
REGISTRAR_LOOKUP_URL = "https://lookup.icann.org/en/lookup?q={domain}"

# Deterministic scoring rules (stored on every website alert for explainability).
RULE_VERSION = "brand_website_rules_v1"
SIGNAL_WEIGHTS: dict[str, int] = {
    "brand_in_domain": 35,
    "brand_in_url_path": 35,
    "typo_domain": 35,
    "homoglyph_domain": 15,
    "shared_hosting": 10,
    "suspicious_keyword": 15,
    "multiple_suspicious_keywords": 15,
    "suspicious_tld": 15,
    "hyphenated_domain": 5,
    "brand_mentioned_on_page": 10,
    "brand_in_title": 10,
    "login_form": 25,
    "payment_form": 25,
    "otp_form": 25,
    "official_claim": 15,
    "agent_claim": 20,
    "official_phone_found": 10,
    "official_address_found": 10,
    "favicon_matches_official": 15,
    "page_cloned_from_official": 20,
    "newly_registered_domain": 15,
    "web_risk_flagged": 30,
    "parked_domain": -25,
    "redirects_to_official": -20,
    "unexpected_official_subdomain": 45,
    "brand_in_subdomain": 10,
}
# Severity bands: >= HIGH is high, >= MEDIUM is medium, below is low (dashboard only).
HIGH_SEVERITY_SCORE = 70
MEDIUM_SEVERITY_SCORE = 40
NEW_DOMAIN_AGE_DAYS = 90
# Bounded candidate log stored on each scan for the scan detail page. The
# per-brand scan already caps discovery; this cap keeps the JSON column small
# at 1M+ user scale (oldest entries are dropped, ``candidate_log_truncated``
# tells the UI to say "showing first N of M").
MAX_CANDIDATE_LOG = 150

ALLOWED_CONTENT_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "text/plain",
}
USER_AGENT = "SayvorsGuardBot/1.0 (+https://sayvors.com/bot)"

SUSPICIOUS_TLDS = frozenset({
    "xyz",
    "top",
    "click",
    "live",
    "online",
    "site",
    "shop",
    "store",
    "support",
    "help",
    "info",
    "buzz",
    "rest",
    "icu",
    "tk",
    "ml",
    "ga",
    "cf",
    "gq",
    "work",
    "monster",
    "quest",
    "cam",
    "sbs",
    "cfd",
    "lol",
    "zip",
    "mov",
    "country",
    "stream",
    "download",
    "racing",
    "accountant",
    "science",
    "party",
    "review",
    "win",
    "bid",
    "loan",
    "men",
    "date",
    "faith",
    "trade",
    "webcam",
})

SUSPICIOUS_KEYWORDS = (
    "login",
    "signin",
    "sign-in",
    "sign_in",
    "verify",
    "secure",
    "account",
    "support",
    "help",
    "official",
    "portal",
    "wallet",
    "payment",
    "billing",
    "claim",
    "care",
    "service",
    "admin",
    "update",
    "confirm",
    "recover",
    "auth",
)
HIGH_RISK_KEYWORDS = frozenset({
    "login",
    "signin",
    "sign-in",
    "sign_in",
    "verify",
    "secure",
    "account",
    "wallet",
    "payment",
    "billing",
    "claim",
    "confirm",
    "recover",
    "auth",
})

# Common dictionary words that should not by themselves turn a domain into a
# brand-lookalike signal (e.g. a brand called "Coffee House" should not alert on
# every coffee.* domain).
GENERIC_BRAND_WORDS = frozenset({
    "coffee",
    "house",
    "restaurant",
    "hotel",
    "store",
    "shop",
    "clinic",
    "salon",
    "company",
    "group",
    "trading",
    "services",
    "solutions",
    "marketing",
    "tech",
    "digital",
    "care",
    "center",
    "centre",
    "studio",
    "beauty",
    "fashion",
    "food",
    "market",
    "global",
    "world",
    "arabia",
    "saudi",
    "online",
    "official",
    "support",
    "service",
    "medical",
    "health",
})

_OFFICIAL_CLAIM_PHRASES = (
    "official website",
    "official site",
    "official page",
    "official store",
    "official support",
    "official customer service",
    "official portal",
    "official account",
    "this is the official",
    "the official website",
)
_AGENT_CLAIM_PHRASES = (
    "authorized dealer",
    "authorised dealer",
    "authorized agent",
    "authorised agent",
    "official agent",
    "official branch",
    "authorized branch",
    "authorised branch",
    "authorized distributor",
    "authorised distributor",
    "authorized reseller",
    "authorised reseller",
    "official reseller",
    "franchise",
)
_ARABIC_OFFICIAL_PHRASES = (
    "الموقع الرسمي",
    "الموقع الالكتروني الرسمي",
    "الصفحة الرسمية",
    "المتجر الرسمي",
    "الدعم الرسمي",
    "الحساب الرسمي",
    "الخدمات الرسمية",
)
_ARABIC_AGENT_PHRASES = (
    "وكيل معتمد",
    "الوكيل المعتمد",
    "فرع معتمد",
    "موزع معتمد",
    "مندوب معتمد",
    "الوكيل الرسمي",
)

_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_ARABIC_FOLD = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ة": "ه",
})
_HTTP_URL = re.compile(r"^https?://", re.I)
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_PHONE_CANDIDATE = re.compile(r"(?:\+|00)?\d[\d\s().-]{6,}\d")
_META_CHARSET = re.compile(rb"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", re.I)


def normalize_text(value: str | None) -> str:
    raw = unicodedata.normalize("NFKC", str(value or "")).casefold()
    raw = _DIACRITICS.sub("", raw).translate(_ARABIC_FOLD)
    return re.sub(r"\s+", " ", raw).strip()


def _compact(value: str | None) -> str:
    return re.sub(r"[^0-9a-z\u0600-\u06ff]+", "", normalize_text(value))


def _ascii_compact(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", normalize_text(value))


def website_scan_enabled() -> bool:
    return bool(getattr(settings, "GUARD_BRAND_WEBSITE_ENABLED", True))


def website_shadow_enabled() -> bool:
    """When true, website findings are recorded for review but never alerted."""
    return bool(getattr(settings, "GUARD_BRAND_WEBSITE_SHADOW", False))


def _clamp(value: Any, default: int, *, low: int, high: int) -> int:
    try:
        parsed = int(value if value is not None else default)
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(high, parsed))


def _float_setting(name: str, default: float, *, low: float, high: float) -> float:
    try:
        parsed = float(getattr(settings, name, default) or default)
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(high, parsed))


def brand_domain_tokens(brand_name: str, aliases: list[str] | None = None) -> list[str]:
    """ASCII tokens derived from the brand name/aliases for domain matching.

    Full compact brand and longest words are both useful: ``Tamkeen HR`` should
    match ``tamkeen-hr.com``, ``tamkeenhr.net`` and a typo like ``tamkean.com``.
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for term in [brand_name, *(aliases or [])]:
        normalized = normalize_text(term)
        if not normalized:
            continue
        candidates = [_ascii_compact(normalized)]
        for word in re.findall(r"[a-z0-9]+", normalized):
            if len(word) >= 4:
                candidates.append(word)
        for token in candidates:
            if len(token) < 4 or token in seen or token in GENERIC_BRAND_WORDS:
                continue
            seen.add(token)
            tokens.append(token[:80])
            if len(tokens) >= 4:
                return tokens
    return tokens


def brand_match_terms(brand_name: str, aliases: list[str] | None = None) -> list[str]:
    """Compact normalized strings used to detect brand mentions in page text."""
    terms: list[str] = []
    seen: set[str] = set()
    for term in [brand_name, *(aliases or [])]:
        compact = _compact(term)
        if len(compact) < 3 or compact in seen:
            continue
        seen.add(compact)
        terms.append(compact[:120])
        # Also include long individual words so a page saying only "Tamkeen"
        # is still matched when the brand is "Tamkeen HR".
        for word in re.findall(r"[0-9a-z\u0600-\u06ff]+", normalize_text(term)):
            if len(word) >= 5 and word not in seen:
                seen.add(word)
                terms.append(word[:120])
        if len(terms) >= 8:
            break
    return terms[:8]


def _dedupe_signals(signals: list[str]) -> list[str]:
    out: list[str] = []
    for signal in signals:
        if signal and signal not in out:
            out.append(signal)
    return out


def _signal_score(signals: list[str]) -> int:
    return sum(
        SIGNAL_WEIGHTS.get(signal, 0) for signal in _dedupe_signals(signals)
    )


def build_rules(signals: list[str]) -> list[dict[str, Any]]:
    """Explainable rule list for one finding (rule id, weight, explanation)."""
    rules: list[dict[str, Any]] = []
    for signal in _dedupe_signals(signals):
        if signal not in SIGNAL_WEIGHTS:
            continue
        rules.append({
            "rule_id": signal,
            "weight": SIGNAL_WEIGHTS[signal],
            "explanation": _signal_labels([signal])[0],
        })
    return rules


def _deobfuscate(value: str) -> str:
    return (
        value.replace("0", "o")
        .replace("1", "l")
        .replace("3", "e")
        .replace("4", "a")
        .replace("5", "s")
        .replace("7", "t")
        .replace("8", "b")
    )


def _suffix_label_count(host: str) -> int:
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in SECOND_LEVEL_SUFFIXES:
        return 2
    return 1


def score_domain(
    host: str | None,
    tokens: list[str],
    *,
    official_hosts: set[str],
    approved_hosts: set[str],
    url_path: str | None = None,
) -> dict[str, Any] | None:
    """Deterministic domain-only signals. Returns None for allowed hosts."""
    normalized = normalize_host(host)
    if not normalized:
        return None
    if host_matches_set(normalized, official_hosts) or host_matches_set(
        normalized, approved_hosts
    ):
        return None
    if is_ignored_host(normalized):
        return None

    parts = normalized.split(".")
    suffix_count = _suffix_label_count(normalized)
    name_labels = parts[:-suffix_count] if len(parts) > suffix_count else [parts[0]]
    sld = name_labels[-1] if name_labels else ""
    name_compact = "".join(name_labels)
    sld_compact = re.sub(r"[^a-z0-9]+", "", sld)
    deobfuscated = _deobfuscate(name_compact)
    deobf_sld = _deobfuscate(sld_compact)
    skeleton, skeleton_changed = idn_skeleton(normalized)
    skeleton_compact = _compact(skeleton)
    tld = parts[-1]
    path_compact = _ascii_compact(url_path or "")[:400]
    path_host = normalized in PATH_HOSTS
    shared_hosting = is_shared_hosting_host(normalized)

    signals: list[str] = []
    brand_in_domain = False
    brand_in_url_path = False
    typo_domain = False
    homoglyph_domain = False
    for token in tokens:
        if not token or len(token) < 4:
            continue
        if path_host and path_compact and (
            token in path_compact or token in _deobfuscate(path_compact)
        ):
            brand_in_url_path = True
        if (
            token in name_compact
            or token in deobfuscated
            or token in sld_compact
            or token in deobf_sld
        ):
            brand_in_domain = True
        elif skeleton_changed and token in skeleton_compact:
            # Brand appears only after IDN/confusable folding (punycode,
            # Cyrillic/Greek lookalikes, digit substitutions).
            homoglyph_domain = True
        if len(token) >= 5 and len(sld_compact) >= 4:
            ratio = difflib.SequenceMatcher(None, sld_compact, token).ratio()
            ratio_deobf = difflib.SequenceMatcher(None, deobf_sld, token).ratio()
            if max(ratio, ratio_deobf) >= 0.82:
                typo_domain = True

    if brand_in_domain:
        signals.append("brand_in_domain")
    if homoglyph_domain:
        signals.append("homoglyph_domain")
    if brand_in_url_path:
        signals.append("brand_in_url_path")
    if typo_domain:
        signals.append("typo_domain")
    if shared_hosting:
        signals.append("shared_hosting")

    host_tokens = set(re.split(r"[^a-z0-9]+", normalized))
    compact_for_keywords = (
        f"{name_compact}{path_compact}{skeleton_compact}"
        if path_host
        else f"{name_compact}{skeleton_compact}"
    )
    keyword_hits: list[str] = []
    for keyword in SUSPICIOUS_KEYWORDS:
        clean = keyword.replace("-", "").replace("_", "")
        if not clean:
            continue
        if clean in host_tokens or clean in compact_for_keywords:
            keyword_hits.append(clean)
    if keyword_hits:
        signals.append("suspicious_keyword")
        if len(set(keyword_hits)) >= 2:
            signals.append("multiple_suspicious_keywords")
        if any(
            hit in HIGH_RISK_KEYWORDS or hit.replace("-", "") in HIGH_RISK_KEYWORDS
            for hit in keyword_hits
        ):
            signals.append("high_risk_keyword")

    if tld in SUSPICIOUS_TLDS:
        signals.append("suspicious_tld")

    if "-" in name_compact or "-" in sld:
        signals.append("hyphenated_domain")

    signals = _dedupe_signals(signals)
    lookalike = (
        brand_in_domain or typo_domain or brand_in_url_path or homoglyph_domain
    )
    return {
        "host": normalized,
        "registrable": registrable_domain(normalized) or normalized,
        "lookalike": lookalike,
        "shared_hosting": shared_hosting,
        "path_host": path_host,
        "skeleton": skeleton,
        "signals": signals,
        "score": _signal_score(signals),
    }


def score_official_subdomain(
    host: str | None,
    tokens: list[str],
    *,
    official_hosts: set[str],
    approved_hosts: set[str],
) -> dict[str, Any] | None:
    """Score a CT-discovered subdomain of an official domain.

    Subdomains of official domains are normally treated as official. This
    only runs for CT-discovered subdomains that are not explicitly listed and
    requires a high-risk keyword, or a brand token plus a suspicious keyword,
    so generic infrastructure hosts (www, api, staging, mail) stay quiet.
    """
    normalized = normalize_host(host)
    if not normalized or not official_hosts:
        return None
    if normalized in official_hosts or host_matches_set(normalized, approved_hosts):
        return None
    root = None
    for official in official_hosts:
        if normalized.endswith("." + official) and len(normalized) > len(official) + 1:
            if root is None or len(official) > len(root):
                root = official
    if root is None:
        return None
    prefix = normalized[: -(len(root) + 1)]
    prefix_compact = re.sub(r"[^a-z0-9]+", "", prefix)
    if not prefix_compact:
        return None
    high_risk = any(
        keyword.replace("-", "").replace("_", "") in prefix_compact
        for keyword in HIGH_RISK_KEYWORDS
    )
    keyword_hits = [
        keyword.replace("-", "").replace("_", "")
        for keyword in SUSPICIOUS_KEYWORDS
        if keyword.replace("-", "").replace("_", "") in prefix_compact
    ]
    brand_hit = any(
        token and len(token) >= 4 and token in prefix_compact for token in tokens
    )
    if not (high_risk or (brand_hit and keyword_hits)):
        return None
    signals = ["unexpected_official_subdomain"]
    if brand_hit:
        signals.append("brand_in_subdomain")
    if keyword_hits:
        signals.append("suspicious_keyword")
        if high_risk:
            signals.append("high_risk_keyword")
    signals = _dedupe_signals(signals)
    return {
        "host": normalized,
        "registrable": normalized,
        "lookalike": False,
        "shared_hosting": False,
        "path_host": False,
        "official_subdomain": True,
        "official_root": root,
        "subdomain_label": prefix[:120],
        "signals": signals,
        "score": _signal_score(signals),
    }


class _PageParser(HTMLParser):
    """Bounded HTML parser extracting only signals we need, never raw markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.text_chars = 0
        self.description = ""
        self.form_count = 0
        self.form_fields: list[str] = []
        self.tel_links: list[str] = []
        self.hrefs: list[str] = []
        self.iframes: list[str] = []
        self.has_script = False
        self.meta_refresh = ""
        self.has_password = False
        self.in_title = False
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "script":
            self.has_script = True
        if lower in {"script", "style", "noscript", "svg", "template"}:
            self.skip_depth += 1
            return
        if lower == "title":
            self.in_title = True
            return
        attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
        if lower == "meta":
            name = (attr_map.get("name") or attr_map.get("property") or "").lower()
            if name in {"description", "og:description"} and not self.description:
                self.description = attr_map.get("content", "").strip()[:1000]
            elif name == "refresh" and not self.meta_refresh:
                content = attr_map.get("content", "")
                match = re.search(r"url\s*=\s*['\"]?([^'\";]+)", content, re.I)
                if match:
                    self.meta_refresh = match.group(1).strip()[:300]
            return
        if lower == "iframe":
            src = attr_map.get("src", "").strip()
            if src and len(self.iframes) < 20:
                self.iframes.append(src[:300])
            return
        if lower == "form":
            self.form_count += 1
            action = attr_map.get("action", "")
            if action:
                self.form_fields.append(action[:300])
            return
        if lower == "input":
            input_type = attr_map.get("type", "text").lower()
            if input_type == "password":
                self.has_password = True
            fields = " ".join(
                attr_map.get(key, "")
                for key in ("type", "name", "id", "placeholder", "autocomplete", "aria-label")
            )
            if fields.strip():
                self.form_fields.append(fields[:300])
            return
        if lower == "a":
            href = attr_map.get("href", "").strip()
            if href:
                if len(self.hrefs) < 100:
                    self.hrefs.append(href[:300])
                if href.lower().startswith("tel:"):
                    self.tel_links.append(href[4:][:60])

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript", "svg", "template"}:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if lower == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0 or not data:
            return
        if self.in_title:
            if len(self.title_parts) < 20:
                self.title_parts.append(data[:500])
            return
        if self.text_chars >= 30_000:
            return
        chunk = data.strip()
        if not chunk:
            return
        remaining = 30_000 - self.text_chars
        self.text_parts.append(chunk[:remaining])
        self.text_chars += min(len(chunk), remaining)


def _decode_html(body: bytes, content_type: str = "") -> str:
    for label in ("utf-8",):
        try:
            return body.decode(label)
        except UnicodeDecodeError:
            pass
    match = _META_CHARSET.search(body[:4096])
    if match:
        for candidate in (match.group(1).decode("ascii", errors="ignore"),):
            try:
                return body.decode(candidate)
            except (LookupError, UnicodeDecodeError):
                pass
    return body.decode("latin-1", errors="replace")


def analyze_html(html: str, *, match_terms: list[str], official_phones: set[str],
                 official_addresses: list[str] | None = None) -> dict[str, Any]:
    parser = _PageParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        # Malformed pages are common; whatever was parsed before the error is
        # still useful and the parser is bounded.
        pass
    title = " ".join(" ".join(parser.title_parts).split())[:300]
    description = " ".join(parser.description.split())[:1000]
    text = " ".join(parser.text_parts)
    visible = f"{title}\n{description}\n{text}"
    normalized = normalize_text(visible)
    compact = _compact(visible)
    title_compact = _compact(title)
    brand_mentioned = any(term in compact for term in match_terms if term)
    brand_in_title = any(term in title_compact for term in match_terms if term)

    form_blob = " ".join(parser.form_fields).lower()
    login_keywords = ("login", "signin", "sign-in", "sign in", "log in", "auth", "session")
    login_form = bool(
        parser.has_password
        or any(keyword in form_blob for keyword in login_keywords)
    )
    payment_keywords = (
        "card", "cc-number", "ccnum", "cardnumber", "card_number", "card-number",
        "cvv", "cvc", "expiry", "expiration", "exp-date", "billing", "iban",
        "payment", "checkout", "pay now",
    )
    payment_form = any(keyword in form_blob for keyword in payment_keywords)
    otp_keywords = (
        "otp", "one-time", "one time", "one_time", "verification code",
        "verification-code", "verification_code", "verify code", "sms code",
        "security code", "2fa", "mfa",
    )
    otp_form = any(keyword in form_blob for keyword in otp_keywords)

    official_phrases = [
        normalize_text(item)
        for item in (*_OFFICIAL_CLAIM_PHRASES, *_ARABIC_OFFICIAL_PHRASES)
    ]
    agent_phrases = [
        normalize_text(item)
        for item in (*_AGENT_CLAIM_PHRASES, *_ARABIC_AGENT_PHRASES)
    ]
    official_claim = any(phrase and phrase in normalized for phrase in official_phrases)
    agent_claim = any(phrase and phrase in normalized for phrase in agent_phrases)

    phone_digits: list[str] = []
    for raw in [*parser.tel_links, *_PHONE_CANDIDATE.findall(visible)]:
        digits = re.sub(r"\D", "", raw or "")
        if len(digits) >= 7:
            phone_digits.append(digits)
    official_suffixes = {
        re.sub(r"\D", "", phone)[-9:]
        for phone in official_phones
        if len(re.sub(r"\D", "", phone)) >= 9
    }
    official_phone_found = any(
        digits[-9:] in official_suffixes
        for digits in phone_digits
        if len(digits) >= 9
    )
    official_address_found = False
    if official_addresses:
        for address in official_addresses:
            addr_compact = _compact(address)
            if len(addr_compact) >= 12 and addr_compact in compact:
                official_address_found = True
                break
    whatsapp_link = any(
        marker in href.lower()
        for href in parser.hrefs
        for marker in ("wa.me/", "api.whatsapp.com", "whatsapp://", "whatsapp.com/send")
    ) or "wa.me/" in normalized

    return {
        "fetched": True,
        "title": title,
        "description": description,
        "page_excerpt": text[:280],
        "page_text": text[:4000],
        "forms": parser.form_count,
        "has_password": parser.has_password,
        "login_form": login_form,
        "payment_form": payment_form,
        "otp_form": otp_form,
        "whatsapp_link": whatsapp_link,
        "iframes": parser.iframes[:10],
        "meta_refresh": parser.meta_refresh or None,
        "has_script": parser.has_script,
        "js_only": bool(parser.has_script and len(text) < 120),
        "brand_mentioned": brand_mentioned,
        "brand_in_title": brand_in_title,
        "official_claim": official_claim,
        "agent_claim": agent_claim,
        "official_phone_found": official_phone_found,
        "official_address_found": official_address_found,
    }


def _signal_labels(signals: list[str]) -> list[str]:
    labels = {
        "brand_in_domain": "Brand name appears in the domain",
        "brand_in_url_path": "Brand name appears in the URL path",
        "brand_in_subdomain": "Brand name appears in the subdomain",
        "homoglyph_domain": "Domain uses lookalike/homoglyph characters",
        "shared_hosting": "Hosted on a free/shared hosting platform",
        "typo_domain": "Domain resembles your brand (typo)",
        "suspicious_keyword": "Domain contains a suspicious keyword (login/support/secure)",
        "multiple_suspicious_keywords": "Domain contains multiple suspicious keywords",
        "high_risk_keyword": "Domain contains a high-risk keyword (login/payment/verify)",
        "suspicious_tld": "Domain uses a frequently abused TLD",
        "hyphenated_domain": "Domain uses hyphenated brand wording",
        "brand_mentioned_on_page": "Page mentions your brand",
        "brand_in_title": "Brand appears in the page title",
        "login_form": "Page contains a login form or password field",
        "payment_form": "Page contains payment/card fields",
        "otp_form": "Page asks for an OTP/verification code",
        "official_claim": "Page claims to be the official website",
        "agent_claim": "Page claims to be an official branch/agent/dealer",
        "official_phone_found": "Page shows an official phone number",
        "official_address_found": "Page shows an official address",
        "favicon_matches_official": "Favicon matches your official website",
        "page_cloned_from_official": "Page text is similar to your official website",
        "newly_registered_domain": "Domain was registered recently (under 90 days)",
        "parked_domain": "Domain appears to be parked or for sale",
        "no_mx_record": "Domain has no mail (MX) record",
        "redirects_to_official": "Website redirects to your official domain",
        "web_risk_flagged": "Google Web Risk flags this URL",
        "unexpected_official_subdomain": "Subdomain of your official domain found in Certificate Transparency logs",
    }
    return [labels.get(code, code.replace("_", " ")) for code in signals]


def signal_labels(signals: list[str]) -> list[str]:
    """Human-readable evidence labels for emails and API consumers."""
    return _signal_labels(signals)


# Review-pass thresholds. These keep lookalike alerts actionable while still
# catching typosquats and high-risk impersonation pages.
MIN_LOOKALIKE_SCORE = 45
MIN_WEAK_LOOKALIKE_SCORE = 60
MIN_IMPERSONATION_CONFIDENCE = 0.80
MIN_AGENT_CONFIDENCE = 0.75


def review_website_finding(
    finding: dict[str, Any] | None,
    *,
    domain: dict[str, Any],
    analysis: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Deterministic allow/deny review pass for one candidate finding.

    Returns (finding_or_none, suppression_reason). The pass is intentionally
    conservative: high-risk impersonation/login/payment evidence is kept, while
    weak lookalike-only matches are suppressed to reduce false positives.
    """
    if finding is None:
        return None, None

    alert_type = str(finding.get("alert_type") or "")
    signals = set(finding.get("signals") or [])
    score = int(finding.get("score") or 0)
    confidence = float(finding.get("confidence") or 0)
    page = analysis or {}
    fetched = bool(page.get("fetched"))
    lookalike = bool(domain.get("lookalike"))
    has_brand_domain = bool(
        {
            "brand_in_domain",
            "typo_domain",
            "brand_in_url_path",
            "homoglyph_domain",
            "brand_in_subdomain",
        } & signals
    )
    has_high_risk = bool(
        signals.intersection(
            {"high_risk_keyword", "login_form", "payment_form", "otp_form"}
        )
    )
    has_supporting_context = bool(
        signals.intersection(
            {
                "suspicious_keyword",
                "multiple_suspicious_keywords",
                "suspicious_tld",
                "official_claim",
                "agent_claim",
                "brand_mentioned_on_page",
                "brand_in_title",
                "official_phone_found",
                "official_address_found",
                "hyphenated_domain",
                "newly_registered_domain",
                "favicon_matches_official",
                "page_cloned_from_official",
                "web_risk_flagged",
            }
        )
    )
    if "parked_domain" in signals and not has_high_risk:
        return None, "parked_domain"
    if "redirects_to_official" in signals and not has_high_risk:
        return None, "redirects_to_official"

    if alert_type == ALERT_TYPE_SUBDOMAIN:
        return finding, None

    if alert_type == ALERT_TYPE_LOOKALIKE:
        if "typo_domain" in signals:
            # A typo-shaped domain alone proves nothing: it may be parked, a
            # defensive registration or an unrelated business. Require a
            # reachable page or independent risk context before alerting;
            # otherwise it stays visible in the scan candidate log only.
            if fetched or has_high_risk or has_supporting_context:
                return finding, None
            if page.get("fetch_status") == "not_fetched":
                return None, "fetch_limit_reached"
            return None, "unverified_typo_domain"
        if not lookalike or not has_brand_domain:
            return None, "lookalike_missing_brand_domain"
        if has_high_risk or "suspicious_keyword" in signals or "suspicious_tld" in signals:
            if score < MIN_LOOKALIKE_SCORE:
                return None, "lookalike_score_too_low"
            return finding, None
        # Brand token alone on an ordinary domain is too weak (common false
        # positive for unrelated businesses/blogs with a similar name token).
        if score < MIN_WEAK_LOOKALIKE_SCORE or not has_supporting_context:
            return None, "lookalike_evidence_too_weak"
        return finding, None

    if alert_type == ALERT_TYPE_AGENT:
        if confidence < MIN_AGENT_CONFIDENCE:
            return None, "agent_confidence_too_low"
        if not (page.get("brand_mentioned") and page.get("agent_claim")):
            return None, "agent_missing_brand_or_claim"
        return finding, None

    if alert_type == ALERT_TYPE_IMPERSONATION:
        if confidence < MIN_IMPERSONATION_CONFIDENCE:
            return None, "impersonation_confidence_too_low"
        if has_high_risk:
            # Login/payment/OTP collection on a lookalike or brand-mentioned page
            # is actionable even when the text is sparse.
            if lookalike or page.get("brand_mentioned"):
                return finding, None
        if not page.get("brand_mentioned"):
            return None, "impersonation_missing_brand_mention"
        if not (
            page.get("login_form")
            or page.get("payment_form")
            or page.get("otp_form")
            or page.get("official_claim")
            or page.get("official_phone_found")
            or page.get("official_address_found")
            or page.get("favicon_matches_official")
            or page.get("page_cloned_from_official")
        ):
            return None, "impersonation_missing_strong_signal"
        # If we could not fetch the page, require lookalike+high-risk evidence.
        if not fetched and not (lookalike and has_high_risk):
            return None, "impersonation_unverified"
        return finding, None

    return None, "unknown_alert_type"


def _classify(
    *,
    domain: dict[str, Any],
    analysis: dict[str, Any] | None,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    del evidence  # evidence is folded into `analysis` flags by the scan loop
    signals = list(domain.get("signals") or [])
    lookalike = bool(domain.get("lookalike"))
    page = analysis or {}
    fetched = bool(page.get("fetched"))
    page_signal_flags = (
        ("brand_mentioned", "brand_mentioned_on_page"),
        ("brand_in_title", "brand_in_title"),
        ("login_form", "login_form"),
        ("payment_form", "payment_form"),
        ("otp_form", "otp_form"),
        ("official_claim", "official_claim"),
        ("agent_claim", "agent_claim"),
        ("official_phone_found", "official_phone_found"),
        ("official_address_found", "official_address_found"),
    )
    if fetched:
        for key, signal in page_signal_flags:
            if page.get(key):
                signals.append(signal)
    for key, signal in (
        ("favicon_matches_official", "favicon_matches_official"),
        ("page_cloned_from_official", "page_cloned_from_official"),
        ("redirects_to_official", "redirects_to_official"),
        ("parked_domain", "parked_domain"),
        ("no_mx_record", "no_mx_record"),
        ("newly_registered_domain", "newly_registered_domain"),
        ("web_risk_flagged", "web_risk_flagged"),
    ):
        if page.get(key):
            signals.append(signal)
    signals = _dedupe_signals(signals)

    brand_mentioned = bool(page.get("brand_mentioned")) if fetched else False
    login_or_payment = bool(
        page.get("login_form") or page.get("payment_form") or page.get("otp_form")
    )
    official_signal = bool(
        page.get("official_claim")
        or page.get("official_phone_found")
        or page.get("official_address_found")
    )
    agent_signal = bool(page.get("agent_claim"))
    score = _signal_score(signals)

    alert_type: str | None = None
    if domain.get("official_subdomain"):
        alert_type = ALERT_TYPE_SUBDOMAIN
    elif brand_mentioned and login_or_payment:
        alert_type = ALERT_TYPE_IMPERSONATION
    elif brand_mentioned and agent_signal:
        alert_type = ALERT_TYPE_AGENT
    elif brand_mentioned and official_signal:
        alert_type = ALERT_TYPE_IMPERSONATION
    elif lookalike and login_or_payment:
        # Credential/payment collection on a lookalike domain is high-risk even
        # if the brand text is hidden in an image or client-side script.
        alert_type = ALERT_TYPE_IMPERSONATION
    elif lookalike:
        # Weak lookalikes still go to the review pass (which keeps typos).
        alert_type = ALERT_TYPE_LOOKALIKE

    if alert_type is None:
        return None

    if alert_type == ALERT_TYPE_IMPERSONATION:
        confidence = 0.94 if login_or_payment else 0.87
    elif alert_type == ALERT_TYPE_AGENT:
        confidence = 0.82
    elif alert_type == ALERT_TYPE_SUBDOMAIN:
        confidence = 0.85
    else:
        confidence = min(0.9, 0.55 + 0.05 * max(0, len(signals) - 1))

    if score >= HIGH_SEVERITY_SCORE:
        severity = "high"
    elif score >= MEDIUM_SEVERITY_SCORE:
        severity = "medium"
    else:
        severity = "low"

    return {
        "alert_type": alert_type,
        "signals": signals,
        "score": score,
        "confidence": round(float(confidence), 4),
        "severity": severity,
        "rule_version": RULE_VERSION,
        "rules": build_rules(signals),
    }


FetchPageFn = Callable[[str], Awaitable[Any]]
SearchFn = Callable[[str, str], Awaitable[list[Any]]]
CtFn = Callable[[str], Awaitable[list[str]]]
OfficialCtFn = Callable[[str], Awaitable[list[Any]]]
ResolveFn = Callable[[str], Awaitable[bool]]
FaviconFn = Callable[[str], Awaitable[str | None]]


async def _default_fetch_page(url: str) -> Any:
    from ...core.pinned_http import fetch_pinned_evidence

    timeout = _float_setting(
        "GUARD_BRAND_WEBSITE_FETCH_TIMEOUT_SECONDS", 6.0, low=2.0, high=20.0
    )
    max_bytes = _clamp(
        getattr(settings, "GUARD_BRAND_WEBSITE_MAX_PAGE_BYTES", 512 * 1024),
        512 * 1024,
        low=32 * 1024,
        high=2 * 1024 * 1024,
    )
    return await asyncio.to_thread(
        fetch_pinned_evidence,
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
    )


async def _default_favicon(host: str) -> str | None:
    """SHA-256 of ``https://<host>/favicon.ico`` (bounded), or None."""
    from ...core.pinned_http import fetch_pinned_media

    normalized = normalize_host(host)
    if not normalized:
        return None
    try:
        body, _content_type = await asyncio.to_thread(
            fetch_pinned_media,
            f"https://{normalized}/favicon.ico",
            timeout=4.0,
            max_bytes=64 * 1024,
            user_agent=USER_AGENT,
        )
    except Exception:  # noqa: BLE001 - favicon is optional evidence
        return None
    if not body:
        return None
    return hashlib.sha256(body).hexdigest()


async def _default_search(
    tenant_id: str, query: str, tokens: list[str] | None = None
) -> list[Any]:
    from ..ai_visibility.search import search_public_web

    return await search_public_web(
        tenant_id,
        query,
        distinctive=set(tokens or ()) or None,
    )


async def _default_ct(token: str) -> list[str]:
    timeout = _float_setting(
        "GUARD_BRAND_WEBSITE_CT_TIMEOUT_SECONDS", 8.0, low=2.0, high=20.0
    )
    max_bytes = _clamp(
        getattr(settings, "GUARD_BRAND_WEBSITE_CT_MAX_BYTES", 2 * 1024 * 1024),
        2 * 1024 * 1024,
        low=64 * 1024,
        high=4 * 1024 * 1024,
    )
    attempts = _clamp(
        getattr(settings, "GUARD_BRAND_WEBSITE_CT_ATTEMPTS", 2),
        2,
        low=1,
        high=3,
    )
    # crt.sh is public and occasionally returns 429/502/504 or empty HTML.
    # Try a deduped query first, then the plain query. Bounded retries keep
    # scans responsive while improving reliability during transient outages.
    encoded = quote("%" + token + "%", safe="")
    urls = [
        f"https://crt.sh/?q={encoded}&output=json&exclude=expired&deduplicate=Y",
        f"https://crt.sh/?q={encoded}&output=json",
    ]
    last_error: Exception | None = None
    for index, url in enumerate(urls):
        for attempt in range(attempts):
            try:
                body, content_type = await asyncio.to_thread(
                    _fetch_ct_body, url, timeout, max_bytes
                )
                hosts = parse_ct_hosts(body)
                # A valid JSON response (possibly empty) is authoritative for
                # this query; do not fail over to another URL variant.
                if hosts or _looks_like_ct_json(body, content_type):
                    return hosts
            except Exception as exc:  # noqa: BLE001 - retry for 429/5xx/timeouts
                message = str(exc)
                # Some crt.sh query forms return 404 for "no results"/bad form.
                # Treat as empty for that URL variant and try the next form.
                if "status 404" in message:
                    last_error = None
                    break
                last_error = exc
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.4 * (attempt + 1))
        # Different URL form may succeed where the first form 404s/500s.
        if index + 1 < len(urls):
            await asyncio.sleep(0.2)
    if last_error is not None:
        raise last_error
    return []


def _fetch_ct_body(url: str, timeout: float, max_bytes: int) -> tuple[bytes, str]:
    from ...core.pinned_http import fetch_pinned_media

    return fetch_pinned_media(
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
    )


def _looks_like_ct_json(body: bytes | str, content_type: str = "") -> bool:
    """True when the response is a JSON array, even if it contains no hosts."""
    if isinstance(body, bytes):
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = body.decode("latin-1", errors="replace")
    else:
        text = body
    stripped = text.lstrip()
    if stripped.startswith("["):
        try:
            return isinstance(json.loads(text), list)
        except (TypeError, ValueError):
            return False
    base_type = (content_type or "").split(";", 1)[0].strip().lower()
    return base_type in {"application/json", "text/json"}


def parse_ct_hosts(body: bytes | str) -> list[str]:
    """Parse bounded crt.sh JSON into unique, valid hostnames."""
    if isinstance(body, bytes):
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = body.decode("latin-1", errors="replace")
    else:
        text = body
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    hosts: list[str] = []
    seen: set[str] = set()
    for item in payload[:2000]:
        if not isinstance(item, dict):
            continue
        names: list[str] = []
        for key in ("name_value", "common_name"):
            raw = item.get(key)
            if isinstance(raw, str):
                names.extend(raw.splitlines()[:20])
        for raw_name in names:
            candidate = raw_name.strip().lower()
            if candidate.startswith("*."):
                candidate = candidate[2:]
            if not candidate or " " in candidate or "@" in candidate:
                continue
            host = normalize_host(candidate)
            if host and host not in seen:
                seen.add(host)
                hosts.append(host)
                if len(hosts) >= 200:
                    return hosts
    return hosts


async def _fetch_and_analyze(
    url: str,
    *,
    match_terms: list[str],
    official_phones: set[str],
    official_addresses: list[str],
    fetch_fn: FetchPageFn | None,
) -> dict[str, Any]:
    # Many parked/forwarded domains answer on the other scheme or only on the
    # root path (syvors.com: https apex times out, http apex forwards to a
    # parking page). One bounded fallback attempt turns "unreachable" into
    # real evidence without doubling worst-case latency per candidate.
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    attempts = [url]
    if host:
        alt = f"{'http' if parsed.scheme == 'https' else 'https'}://{host}/"
        if alt != url:
            attempts.append(alt)
    raw: Any = None
    attempt_errors: list[dict[str, str]] = []
    fallback_url: str | None = None
    for index, attempt in enumerate(attempts):
        try:
            raw = await (fetch_fn or _default_fetch_page)(attempt)
        except Exception as exc:  # noqa: BLE001 - one bad candidate must not fail scan
            attempt_errors.append(
                {
                    "url": attempt,
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                }
            )
            logger.debug(
                "Guard website fetch failed host=%s url=%s err=%s",
                host,
                attempt,
                type(exc).__name__,
            )
            continue
        if index > 0:
            fallback_url = attempt
        break
    if raw is None:
        return {
            "fetched": False,
            "fetch_status": "unreachable",
            "fetch_error": (
                attempt_errors[-1]["error"] if attempt_errors else "unreachable"
            ),
            "fetch_attempts": attempt_errors[:3],
        }
    meta: dict[str, Any] = {}
    if fallback_url:
        meta["fetch_fallback_url"] = fallback_url
        meta["http_fallback_error"] = attempt_errors[0]["error"] if attempt_errors else None
    if isinstance(raw, tuple):
        body = raw[0] if raw else b""
        content_type = raw[1] if len(raw) > 1 else ""
    else:
        body = getattr(raw, "body", b"") or b""
        content_type = getattr(raw, "content_type", "") or ""
        meta = {
            "http_status": getattr(raw, "status", None),
            "final_url": getattr(raw, "final_url", None) or url,
            "redirect_chain": list(getattr(raw, "redirect_chain", None) or []),
            "server": (getattr(raw, "headers", None) or {}).get("server"),
        }
    if not isinstance(body, (bytes, bytearray)):
        body = str(body).encode("utf-8")
    body = bytes(body)
    base_type = (content_type or "").split(";", 1)[0].strip().lower()
    if base_type not in ALLOWED_CONTENT_TYPES:
        return {
            "fetched": False,
            "fetch_status": "non_html",
            "content_type": base_type[:80],
            **meta,
        }
    if len(body) > _clamp(
        getattr(settings, "GUARD_BRAND_WEBSITE_MAX_PAGE_BYTES", 512 * 1024),
        512 * 1024,
        low=32 * 1024,
        high=2 * 1024 * 1024,
    ):
        return {"fetched": False, "fetch_status": "too_large", **meta}
    html = _decode_html(body, base_type)
    analysis = analyze_html(
        html,
        match_terms=match_terms,
        official_phones=official_phones,
        official_addresses=official_addresses,
    )
    analysis["fetch_status"] = "ok"
    analysis["content_sha256"] = hashlib.sha256(body).hexdigest()
    analysis.update(meta)
    return analysis


@dataclass
class WebsiteScanResult:
    queries: int = 0
    candidates: int = 0
    findings: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    search_queries: int = 0
    ct_queries: int = 0
    suppressed: int = 0
    review_suppressed: list[dict[str, Any]] = field(default_factory=list)
    permutations_generated: int = 0
    permutations_resolved: int = 0
    official_subdomains_checked: int = 0
    # Bounded per-candidate verdicts for the scan detail page:
    # [{kind, host, domain, verdict, reason, alert_type, score, ...}]
    candidate_log: list[dict[str, Any]] = field(default_factory=list)
    candidate_log_truncated: bool = False


_SOURCE_ERROR_LABELS = {
    "web_search_unavailable": "public web search was temporarily unavailable",
    "certificate_transparency_unavailable": (
        "Certificate Transparency log lookup was temporarily unavailable"
    ),
}


def _source_error_message(codes: list[str], *, complete: bool) -> str:
    labels: list[str] = []
    for code in sorted(set(codes)):
        label = _SOURCE_ERROR_LABELS.get(code, code.replace("_", " "))
        if label not in labels:
            labels.append(label)
    joined = "; ".join(labels) or "a website discovery source was unavailable"
    if complete:
        return f"Website sources unavailable: {joined}."
    return f"Partial website coverage: {joined}. Other website checks still ran."


_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF]")


def _has_arabic(value: str) -> bool:
    return bool(_ARABIC_SCRIPT.search(value or ""))


def _search_query_plan(
    brand_name: str,
    max_queries: int,
    *,
    aliases: list[str] | None = None,
    scan_ordinal: int = 0,
    official_phones: set[str] | None = None,
) -> list[str]:
    """Bounded search queries for one scan.

    The brand name is always query 1. Extra queries include aliases, Arabic or
    English variants depending on the script of each term, and the first
    official phone number. Extra queries rotate by ``scan_ordinal`` (the number
    of prior scans) so the small per-scan cap covers different terms over time.
    """
    name = " ".join(str(brand_name or "").split())[:140]
    if not name:
        return []
    limit = max(1, int(max_queries or 1))
    terms: list[str] = [name]
    seen_terms = {normalize_text(name)}
    for raw in aliases or []:
        alias = " ".join(str(raw or "").split())[:140]
        if not alias:
            continue
        key = normalize_text(alias)
        if not key or key in seen_terms:
            continue
        seen_terms.add(key)
        terms.append(alias)
        if len(terms) >= 2:
            break
    extras: list[str] = []
    for term in terms:
        if _has_arabic(term):
            extras.extend([
                f'"{term}" تسجيل الدخول',
                f'"{term}" الدعم',
                f'"{term}" الموقع الرسمي',
                f'"{term}" التحقق من الحساب',
            ])
        else:
            extras.extend([
                f'"{term}" login',
                f'"{term}" support',
                f'"{term}" official',
                f'"{term}" verify account',
            ])
    phones = sorted(
        {str(p).strip() for p in (official_phones or set()) if str(p or "").strip()}
    )
    if phones:
        extras.append(f'"{phones[0]}"')
    deduped: list[str] = []
    for item in extras:
        if item not in deduped:
            deduped.append(item)
    if limit == 1 or not deduped:
        return [name]
    window = limit - 1
    start = (max(0, int(scan_ordinal or 0)) * window) % len(deduped)
    picked = [
        deduped[(start + index) % len(deduped)]
        for index in range(min(window, len(deduped)))
    ]
    return [name, *picked]


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _text_shingles(text: str, *, size: int = 5, limit: int = 4000) -> set[str]:
    words = re.findall(r"[0-9a-z\u0600-\u06ff]+", normalize_text(text))
    if len(words) < size:
        return set()
    return {
        " ".join(words[index:index + size])
        for index in range(min(len(words) - size + 1, limit))
    }


def _clone_similarity(official: set[str], candidate_text: str) -> float:
    if len(official) < 20:
        return 0.0
    candidate = _text_shingles(candidate_text)
    if len(candidate) < 20:
        return 0.0
    overlap = len(official & candidate)
    union = len(official | candidate)
    return round(overlap / union, 4) if union else 0.0


async def _safe_call(fn, *args, **kwargs):
    try:
        return await fn(*args, **kwargs)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - evidence failure is not scan failure
        logger.debug("Guard website evidence lookup failed: %s", type(exc).__name__)
        return None


def _compact_rdap(rdap: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(rdap, dict):
        return None
    return {
        "looked_up": bool(rdap.get("looked_up")),
        "domain": rdap.get("domain"),
        "registrar": rdap.get("registrar"),
        "abuse_email": rdap.get("abuse_email"),
        "created_at": rdap.get("created_at"),
        "updated_at": rdap.get("updated_at"),
        "expires_at": rdap.get("expires_at"),
        "statuses": list(rdap.get("statuses") or [])[:10],
        "nameservers": list(rdap.get("nameservers") or [])[:10],
        "raw_sha256": rdap.get("raw_sha256"),
        "error": rdap.get("error"),
    }


async def scan_websites(
    *,
    tenant_id: str,
    brand_id: str,
    brand_name: str,
    aliases: list[str] | None = None,
    official_hosts: set[str] | None = None,
    approved_domains: list[str] | None = None,
    official_phones: set[str] | None = None,
    official_addresses: list[str] | None = None,
    max_search_queries: int | None = None,
    max_candidates: int | None = None,
    max_fetches: int | None = None,
    fetch_concurrency: int | None = None,
    max_permutations: int | None = None,
    search_fn: SearchFn | None = None,
    ct_fn: CtFn | None = None,
    official_ct_fn: OfficialCtFn | None = None,
    org_ct_fn: Callable[[str], Awaitable[list[str]]] | None = None,
    fetch_fn: FetchPageFn | None = None,
    resolve_fn: ResolveFn | None = None,
    rdap_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    dns_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    tls_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    web_risk_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    favicon_fn: FaviconFn | None = None,
    scan_ordinal: int = 0,
    monitor_since: datetime | None = None,
    now: datetime | None = None,
) -> WebsiteScanResult:
    """Run one bounded website-protection scan and return alert findings.

    Production (``fetch_fn=None``) uses live sources: public web search,
    crt.sh, ctlogs.dev/Cert Spotter, permutations + DNS, RDAP, DNS, TLS,
    favicon and optional Web Risk. Tests inject the seams they need; live
    lookups are only used for a seam when ``fetch_fn`` is not injected or the
    specific function was injected.
    """
    result = WebsiteScanResult()
    if not website_scan_enabled():
        return result
    stamp = _as_utc(now) or datetime.now(timezone.utc)
    live_sources = fetch_fn is None

    official = {h for h in (normalize_host(x) for x in (official_hosts or set())) if h}
    approved = {
        h for h in (normalize_host(x) for x in (approved_domains or [])) if h
    }
    phones = {str(p) for p in (official_phones or set()) if p}
    addresses = [str(a) for a in (official_addresses or []) if a]
    alias_list = [str(a) for a in (aliases or []) if str(a or "").strip()]
    tokens = brand_domain_tokens(brand_name, alias_list)
    match_terms = brand_match_terms(brand_name, alias_list)

    max_search = _clamp(
        max_search_queries
        if max_search_queries is not None
        else getattr(settings, "GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES", 3),
        3,
        low=1,
        high=10,
    )
    max_cand = _clamp(
        max_candidates
        if max_candidates is not None
        else getattr(settings, "GUARD_BRAND_WEBSITE_MAX_CANDIDATES", 30),
        30,
        low=1,
        high=100,
    )
    max_fetch = _clamp(
        max_fetches
        if max_fetches is not None
        else getattr(settings, "GUARD_BRAND_WEBSITE_MAX_FETCHES", 8),
        8,
        low=0,
        high=20,
    )
    concurrency = _clamp(
        fetch_concurrency
        if fetch_concurrency is not None
        else getattr(settings, "GUARD_BRAND_WEBSITE_FETCH_CONCURRENCY", 4),
        4,
        low=1,
        high=8,
    )
    max_perms = _clamp(
        max_permutations
        if max_permutations is not None
        else getattr(settings, "GUARD_BRAND_WEBSITE_MAX_PERMUTATIONS", 200),
        200,
        low=0,
        high=1000,
    )
    perm_concurrency = _clamp(
        getattr(settings, "GUARD_BRAND_WEBSITE_PERMUTATION_DNS_CONCURRENCY", 20),
        20,
        low=1,
        high=50,
    )

    # Bind the brand tokens for the default searcher; injected search seams keep
    # their two-argument (tenant_id, query) contract.
    search_callable = search_fn or (
        (lambda tenant_id, query: _default_search(tenant_id, query, tokens))
        if live_sources
        else None
    )
    ct_callable = ct_fn or (_default_ct if live_sources else None)
    official_ct_callable = official_ct_fn or (
        web_discovery.cached_official_ct_lookup() if live_sources else None
    )
    org_ct_callable = org_ct_fn or (
        web_discovery.lookup_ctlogs_org if live_sources else None
    )
    resolve_callable = resolve_fn or (
        web_discovery.default_resolve_host if live_sources else None
    )
    rdap_lookup = rdap_fn or (web_evidence.lookup_rdap if live_sources else None)
    dns_lookup = dns_fn or (web_evidence.lookup_dns if live_sources else None)
    tls_lookup = tls_fn or (
        web_evidence.lookup_tls_certificate if live_sources else None
    )
    web_risk_lookup = web_risk_fn or (
        web_evidence.web_risk_lookup if live_sources else None
    )
    favicon_lookup = favicon_fn or (_default_favicon if live_sources else None)

    candidates: dict[str, dict[str, Any]] = {}
    candidate_log: list[dict[str, Any]] = []
    log_seen: set[tuple[str, str, str]] = set()
    log_truncated = False

    def _log_website(
        *,
        host: str,
        domain: str,
        verdict: str,
        reason: str | None = None,
        alert_type: str | None = None,
        score: int = 0,
        severity: str | None = None,
        sources: list[str] | None = None,
        fetch_status: str | None = None,
        fetch_error: str | None = None,
        fetch_fallback_url: str | None = None,
        parked: bool = False,
        registrar: str | None = None,
        official_subdomain: bool = False,
    ) -> None:
        nonlocal log_truncated
        key = (verdict, host, reason or "")
        if key in log_seen:
            return
        if len(candidate_log) >= MAX_CANDIDATE_LOG:
            log_truncated = True
            return
        log_seen.add(key)
        candidate_log.append(
            {
                "kind": "website",
                "host": host,
                "domain": domain,
                "verdict": verdict,
                "reason": reason,
                "alert_type": alert_type,
                "score": int(score or 0),
                "severity": severity,
                "sources": list(sources or [])[:6],
                "fetch_status": fetch_status,
                "fetch_error": fetch_error,
                "fetch_fallback_url": fetch_fallback_url,
                "parked": bool(parked),
                "registrar": registrar,
                "official_subdomain": bool(official_subdomain),
            }
        )

    def _add_candidate(
        *,
        url: str,
        host: str,
        source: str,
        title: str = "",
        snippet: str = "",
        search_query: str = "",
        domain_override: dict[str, Any] | None = None,
        ct_first_seen: str | None = None,
    ) -> None:
        if domain_override is None:
            if host_matches_set(host, official):
                _log_website(
                    host=host,
                    domain=registrable_domain(host) or host,
                    verdict="official",
                    reason="official_domain",
                    sources=[source],
                )
                return
            if host_matches_set(host, approved):
                _log_website(
                    host=host,
                    domain=registrable_domain(host) or host,
                    verdict="approved_partner",
                    reason="approved_domain",
                    sources=[source],
                )
                return
        domain = domain_override or score_domain(
            host,
            tokens,
            official_hosts=official,
            approved_hosts=approved,
            url_path=urlsplit(url).path or "/",
        )
        if domain is None:
            return
        if domain_override is None and domain.get("path_host") and not (
            "brand_in_url_path" in domain["signals"]
            or "suspicious_keyword" in domain["signals"]
            or any(token in _compact(f"{title} {snippet}") for token in tokens if token)
        ):
            # On path-based shared hosts (sites.google.com/view/<brand>) the
            # platform hostname is generic, so require the brand in the URL
            # path or in the search result text.
            return
        key = domain["registrable"]
        existing = candidates.get(key)
        payload = {
            "url": url,
            "host": domain["host"],
            "domain": domain["registrable"],
            "lookalike": bool(domain["lookalike"]),
            "official_subdomain": bool(domain.get("official_subdomain")),
            "official_root": domain.get("official_root"),
            "subdomain_label": domain.get("subdomain_label"),
            "ct_first_seen": ct_first_seen,
            "signals": list(domain["signals"]),
            "score": int(domain["score"]),
            "sources": [source],
            "title": title[:300],
            "snippet": snippet[:500],
            "search_query": search_query[:160],
        }
        if existing is None:
            candidates[key] = payload
            return
        sources = list(dict.fromkeys([*existing["sources"], source]))
        # Prefer the search result page (usually has title/snippet and a deep
        # path) over a bare CT/permutation root URL; otherwise keep the higher
        # score.
        replace_url = source == "search" and "search" not in existing["sources"]
        replace_url = replace_url or (
            source == existing["sources"][0] and payload["score"] > existing["score"]
        )
        if payload["score"] > existing["score"]:
            existing["score"] = payload["score"]
            existing["signals"] = _dedupe_signals(
                [*existing["signals"], *payload["signals"]]
            )
            existing["lookalike"] = existing["lookalike"] or payload["lookalike"]
        for optional in (
            "official_subdomain",
            "official_root",
            "subdomain_label",
            "ct_first_seen",
        ):
            if payload.get(optional) and not existing.get(optional):
                existing[optional] = payload[optional]
        if title and not existing.get("title"):
            existing["title"] = title[:300]
        if snippet and not existing.get("snippet"):
            existing["snippet"] = snippet[:500]
        if search_query and not existing.get("search_query"):
            existing["search_query"] = search_query[:160]
        if replace_url:
            existing["url"] = url
        existing["sources"] = sources

    def _ingest_rows(
        rows: list[Any] | None,
        *,
        source: str,
        search_query: str = "",
        max_items: int | None = None,
    ) -> int:
        added = 0
        for row in rows or []:
            if len(candidates) >= max_cand or (
                max_items is not None and added >= max_items
            ):
                break
            if isinstance(row, dict):
                url_raw = row.get("url")
                title = str(row.get("title") or "")
                snippet = str(row.get("snippet") or "")
            else:
                url_raw = getattr(row, "url", None)
                title = str(getattr(row, "title", "") or "")
                snippet = str(getattr(row, "snippet", "") or "")
            url = normalize_web_url(str(url_raw or ""))
            if not url:
                continue
            host = normalize_host(urlsplit(url).hostname)
            if not host:
                continue
            _add_candidate(
                url=url,
                host=host,
                source=source,
                title=title,
                snippet=snippet,
                search_query=search_query,
            )
            added += 1
        return added

    discovery_errors: list[str] = []
    discovery_succeeded = False

    if search_callable is not None:
        for query in _search_query_plan(
            brand_name,
            max_search,
            aliases=alias_list,
            scan_ordinal=scan_ordinal,
            official_phones=phones,
        ):
            if len(candidates) >= max_cand:
                break
            try:
                rows = await search_callable(tenant_id, query)
                discovery_succeeded = True
                result.search_queries += 1
                result.queries += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate source failure
                logger.warning(
                    "Guard website search failed brand=%s query=%r err=%s: %s",
                    brand_id,
                    query[:80],
                    type(exc).__name__,
                    str(exc)[:200],
                )
                discovery_errors.append("web_search_unavailable")
                result.warnings.append("web_search_unavailable")
                # A tenant/global search rate limit will not recover on the next
                # query in the same scan; stop burning calls.
                break
            _ingest_rows(rows, source="search", search_query=query)

    ct_failed = False
    ct_enabled = bool(getattr(settings, "GUARD_BRAND_WEBSITE_CT_ENABLED", True))
    if ct_callable is not None and ct_enabled and tokens:
        for token in tokens[:2]:
            if len(candidates) >= max_cand:
                break
            try:
                hosts = await ct_callable(token)
                discovery_succeeded = True
                result.ct_queries += 1
                result.queries += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - CT is best effort
                ct_failed = True
                logger.warning(
                    "Guard website CT lookup failed brand=%s token=%r err=%s: %s",
                    brand_id,
                    token[:40],
                    type(exc).__name__,
                    str(exc)[:200],
                )
                discovery_errors.append("certificate_transparency_unavailable")
                result.warnings.append("certificate_transparency_unavailable")
                break
            for raw_host in hosts or []:
                if len(candidates) >= max_cand:
                    break
                host = normalize_host(str(raw_host or ""))
                if not host:
                    continue
                _add_candidate(
                    url=f"https://{host}/",
                    host=host,
                    source="certificate_transparency",
                )

    if ct_failed and org_ct_callable is not None and brand_name:
        # Optional brand-level CT fallback when crt.sh failed. Only when a
        # ctlogs.dev key is configured (lookup_ctlogs_org is key-gated by the
        # caller); failures stay non-fatal.
        try:
            org_hosts = await org_ct_callable(brand_name)
            if org_hosts:
                if "certificate_transparency_unavailable" in result.warnings:
                    result.warnings = [
                        item
                        for item in result.warnings
                        if item != "certificate_transparency_unavailable"
                    ]
                result.ct_queries += 1
                result.queries += 1
                discovery_succeeded = True
                _ingest_rows(
                    [
                        {"url": f"https://{host}/", "title": "", "snippet": ""}
                        for host in org_hosts
                        if normalize_host(host)
                    ],
                    source="ctlogs_org",
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - optional fallback
            logger.warning(
                "Guard ctlogs org CT fallback failed brand=%s err=%s: %s",
                brand_id,
                type(exc).__name__,
                str(exc)[:160],
            )

    # Official-domain subdomains from CT (only new enough subdomains).
    if official_ct_callable is not None and official:
        official_roots: list[str] = []
        for host in sorted(official):
            root = registrable_domain(host) or host
            if root and root not in official_roots:
                official_roots.append(root)
        for root in official_roots[:2]:
            if len(candidates) >= max_cand:
                break
            try:
                rows = await official_ct_callable(root)
                result.ct_queries += 1
                result.queries += 1
                discovery_succeeded = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - official CT is optional
                logger.warning(
                    "Guard official-domain CT lookup failed domain=%s err=%s: %s",
                    root,
                    type(exc).__name__,
                    str(exc)[:160],
                )
                continue
            for row in rows or []:
                if len(candidates) >= max_cand:
                    break
                if isinstance(row, dict):
                    raw_host = row.get("host")
                    first_seen_raw = row.get("first_seen")
                else:
                    raw_host = row
                    first_seen_raw = None
                host = normalize_host(str(raw_host or ""))
                if not host or host == root or not host.endswith("." + root):
                    continue
                if host in official or host_matches_set(host, approved):
                    continue
                first_seen = web_evidence.parse_datetime(first_seen_raw)
                if monitor_since is not None:
                    since = _as_utc(monitor_since)
                    if first_seen is None or (since is not None and first_seen <= since):
                        continue
                subdomain = score_official_subdomain(
                    host,
                    tokens,
                    official_hosts=official,
                    approved_hosts=approved,
                )
                if subdomain is None:
                    continue
                result.official_subdomains_checked += 1
                _add_candidate(
                    url=f"https://{host}/",
                    host=host,
                    source="official_ct",
                    domain_override=subdomain,
                    ct_first_seen=first_seen.isoformat() if first_seen else None,
                )

    # Bounded permutation discovery, DNS-prefiltered.
    if resolve_callable is not None and max_perms > 0 and tokens:
        permutations = web_discovery.generate_domain_permutations(
            brand_name, tokens, max_domains=max_perms
        )
        result.permutations_generated = len(permutations)
        registered = await web_discovery.filter_registered_domains(
            permutations,
            resolve_fn=resolve_callable,
            max_concurrency=perm_concurrency,
        )
        result.permutations_resolved = len(registered)
        for domain in registered:
            if len(candidates) >= max_cand:
                break
            _add_candidate(
                url=f"https://{domain}/",
                host=domain,
                source="permutation",
            )

    if discovery_errors and not discovery_succeeded:
        result.error = _source_error_message(discovery_errors, complete=True)
        return result
    visible_warnings = list(result.warnings)
    if search_callable is not None and "certificate_transparency_unavailable" in visible_warnings:
        # CT is a best-effort discovery source. When public web search ran,
        # keep its outage in logs but do not mark every scan as partially
        # failed in the owner's UI.
        visible_warnings = [
            code
            for code in visible_warnings
            if code != "certificate_transparency_unavailable"
        ]
    if visible_warnings:
        result.error = _source_error_message(visible_warnings, complete=False)

    ordered = sorted(
        candidates.values(),
        key=lambda item: (
            0 if (item.get("lookalike") or item.get("official_subdomain")) else 1,
            -int(item.get("score") or 0),
            0 if "search" in item.get("sources", []) else 1,
            item.get("domain") or "",
        ),
    )[:max_cand]
    result.candidates = len(ordered)
    # Summary first so it survives the bounded log even on busy scans.
    candidate_log.append({
        "kind": "website",
        "verdict": "summary",
        "search_queries": result.search_queries,
        "ct_queries": result.ct_queries,
        "permutations_generated": result.permutations_generated,
        "permutations_resolved": result.permutations_resolved,
        "official_subdomains_checked": result.official_subdomains_checked,
        "candidates": result.candidates,
    })

    # Official homepage baseline for text similarity / favicon comparison.
    official_shingles: set[str] = set()
    official_favicon: str | None = None
    if official and ordered:
        baseline_host = sorted(official)[0]
        baseline = await _fetch_and_analyze(
            f"https://{baseline_host}/",
            match_terms=match_terms,
            official_phones=phones,
            official_addresses=addresses,
            fetch_fn=fetch_fn,
        )
        if baseline.get("fetched"):
            official_shingles = _text_shingles(
                str(baseline.get("page_text") or "")
            )
        if favicon_lookup is not None:
            official_favicon = await _safe_call(favicon_lookup, baseline_host)

    fetch_targets = ordered[:max_fetch]
    semaphore = asyncio.Semaphore(concurrency)

    async def _evidence(candidate: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
        host = candidate["host"]
        url = candidate["url"]
        tasks: dict[str, Any] = {}
        if rdap_lookup is not None:
            tasks["rdap"] = _safe_call(rdap_lookup, candidate["domain"])
        if dns_lookup is not None:
            tasks["dns"] = _safe_call(dns_lookup, host)
        if tls_lookup is not None and url.startswith("https://") and page.get("fetched"):
            tasks["tls"] = _safe_call(tls_lookup, host)
        if web_risk_lookup is not None and page.get("fetched"):
            tasks["web_risk"] = _safe_call(web_risk_lookup, url)
        if favicon_lookup is not None and page.get("fetched"):
            tasks["favicon"] = _safe_call(favicon_lookup, host)
        out: dict[str, Any] = {
            "rdap": None,
            "dns": None,
            "tls": None,
            "web_risk": None,
            "favicon": None,
        }
        if tasks:
            keys = list(tasks)
            values = await asyncio.gather(*(tasks[key] for key in keys))
            for key, value in zip(keys, values):
                out[key] = value
        return out

    async def _one(candidate: dict[str, Any]):
        async with semaphore:
            page = await _fetch_and_analyze(
                candidate["url"],
                match_terms=match_terms,
                official_phones=phones,
                official_addresses=addresses,
                fetch_fn=fetch_fn,
            )
            page_dict = page or {}
            evidence = await _evidence(candidate, page_dict)
            return candidate, page_dict, evidence

    fetched_map: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    if fetch_targets:
        fetched = await asyncio.gather(
            *[_one(candidate) for candidate in fetch_targets],
            return_exceptions=True,
        )
        for item in fetched:
            if isinstance(item, BaseException):
                if isinstance(item, asyncio.CancelledError):
                    raise item
                logger.warning(
                    "Guard website fetch task failed: %s", type(item).__name__
                )
                continue
            candidate, page, evidence = item
            fetched_map[candidate["domain"]] = (page or {}, evidence or {})

    findings: list[dict[str, Any]] = []
    expected_official = sorted(official)[:30]
    expected_approved = sorted(approved)[:30]
    suppressed = 0
    review_suppressed: list[dict[str, Any]] = []
    for candidate in ordered:
        was_fetched = candidate["domain"] in fetched_map
        page, evidence = fetched_map.get(candidate["domain"], ({}, {}))
        page = dict(page or {})
        if not was_fetched:
            page["fetch_status"] = "not_fetched"
        evidence = evidence or {}
        rdap = evidence.get("rdap") if isinstance(evidence.get("rdap"), dict) else None
        dns = evidence.get("dns") if isinstance(evidence.get("dns"), dict) else None
        tls = evidence.get("tls") if isinstance(evidence.get("tls"), dict) else None
        web_risk = (
            evidence.get("web_risk")
            if isinstance(evidence.get("web_risk"), dict)
            else None
        )
        favicon = (
            evidence.get("favicon")
            if isinstance(evidence.get("favicon"), str)
            else None
        )

        created_at = (rdap or {}).get("created_at")
        age_days = (
            web_evidence.domain_age_days(created_at, stamp)
            if created_at
            else None
        )
        page["newly_registered_domain"] = bool(
            age_days is not None and age_days <= NEW_DOMAIN_AGE_DAYS
        )
        page["parked_domain"] = web_evidence.is_parked_domain(rdap, dns, page)
        page["no_mx_record"] = bool(
            dns and dns.get("looked_up") and not (dns.get("mx") or [])
        )
        final_host = normalize_host(
            urlsplit(str(page.get("final_url") or candidate["url"])).hostname
        )
        page["redirects_to_official"] = bool(
            final_host
            and final_host != candidate["host"]
            and host_matches_set(final_host, official)
        )
        page["favicon_matches_official"] = bool(
            favicon and official_favicon and favicon == official_favicon
        )
        similarity = (
            _clone_similarity(
                official_shingles, str(page.get("page_text") or "")
            )
            if official_shingles
            else 0.0
        )
        page["page_cloned_from_official"] = bool(similarity >= 0.4)
        page["web_risk_flagged"] = bool(web_risk and web_risk.get("flagged"))

        domain_payload = {
            "host": candidate["host"],
            "registrable": candidate["domain"],
            "lookalike": candidate["lookalike"],
            "official_subdomain": candidate.get("official_subdomain"),
            "signals": candidate["signals"],
            "score": candidate["score"],
        }
        classified = _classify(
            domain=domain_payload,
            analysis=page,
        )
        reviewed, suppression_reason = review_website_finding(
            classified,
            domain=domain_payload,
            analysis=page,
        )
        if reviewed is None:
            if classified is None:
                _log_website(
                    host=candidate["host"],
                    domain=candidate["domain"],
                    verdict="not_suspicious",
                    reason="no_risk_signals",
                    sources=candidate.get("sources"),
                    fetch_status=page.get("fetch_status"),
                    fetch_error=page.get("fetch_error"),
                    registrar=(rdap or {}).get("registrar"),
                )
            elif suppression_reason:
                suppressed += 1
                if len(review_suppressed) < 100:
                    review_suppressed.append({
                        "host": candidate["host"],
                        "domain": candidate["domain"],
                        "alert_type": classified.get("alert_type"),
                        "reason": suppression_reason,
                        "score": int(classified.get("score") or 0),
                    })
                _log_website(
                    host=candidate["host"],
                    domain=candidate["domain"],
                    verdict="suppressed",
                    reason=suppression_reason,
                    alert_type=classified.get("alert_type"),
                    score=int(classified.get("score") or 0),
                    severity=classified.get("severity"),
                    sources=candidate.get("sources"),
                    fetch_status=page.get("fetch_status"),
                    fetch_error=page.get("fetch_error"),
                    fetch_fallback_url=page.get("fetch_fallback_url"),
                    parked=bool(page.get("parked_domain")),
                    registrar=(rdap or {}).get("registrar"),
                )
            continue

        title = str(
            page.get("title") or candidate.get("title") or candidate["domain"]
        )
        signals = reviewed["signals"]
        evidence_payload = {
            "rdap": _compact_rdap(rdap),
            "dns": dns,
            "tls": tls,
            "web_risk": web_risk,
            "favicon_sha256": favicon,
            "clone_similarity": similarity,
            "http": {
                "status": page.get("http_status"),
                "final_url": page.get("final_url"),
                "redirect_chain": list(page.get("redirect_chain") or []),
                "server": page.get("server"),
                "content_sha256": page.get("content_sha256"),
            },
        }
        detected: dict[str, Any] = {
            "domain": candidate["domain"],
            "host": candidate["host"],
            "url": candidate["url"],
            "title": title[:300],
            "description": str(
                page.get("description") or candidate.get("snippet") or ""
            )[:1000],
            "signals": signals,
            "signal_labels": _signal_labels(signals),
            "score": reviewed["score"],
            "severity": reviewed["severity"],
            "rule_version": reviewed["rule_version"],
            "rules": reviewed["rules"],
            "fetch_status": page.get("fetch_status")
            or ("not_fetched" if not page else "unreachable"),
            "fetch_error": page.get("fetch_error"),
            "fetch_attempts": list(page.get("fetch_attempts") or []),
            "fetch_fallback_url": page.get("fetch_fallback_url"),
            "http_status": page.get("http_status"),
            "final_url": page.get("final_url"),
            "redirect_chain": list(page.get("redirect_chain") or []),
            "server": page.get("server"),
            "content_sha256": page.get("content_sha256"),
            "page_excerpt": str(page.get("page_excerpt") or "")[:280],
            "forms": int(page.get("forms") or 0),
            "has_login_form": bool(page.get("login_form")),
            "has_payment_form": bool(page.get("payment_form")),
            "has_otp_form": bool(page.get("otp_form")),
            "claims_official": bool(page.get("official_claim")),
            "claims_agent": bool(page.get("agent_claim")),
            "brand_mentioned": bool(page.get("brand_mentioned")),
            "official_phone_found": bool(page.get("official_phone_found")),
            "official_address_found": bool(page.get("official_address_found")),
            "favicon_matches_official": bool(
                page.get("favicon_matches_official")
            ),
            "page_cloned_from_official": bool(
                page.get("page_cloned_from_official")
            ),
            "registrar": (rdap or {}).get("registrar"),
            "abuse_email": (rdap or {}).get("abuse_email"),
            "domain_created_at": created_at,
            "domain_expires_at": (rdap or {}).get("expires_at"),
            "domain_age_days": age_days,
            "nameservers": list((rdap or {}).get("nameservers") or []),
            "web_risk_flagged": bool(page.get("web_risk_flagged")),
            "discovery": list(candidate.get("sources") or []),
            "search_query": candidate.get("search_query") or None,
            "official_root": candidate.get("official_root"),
            "subdomain_label": candidate.get("subdomain_label"),
            "ct_first_seen": candidate.get("ct_first_seen"),
            "evidence": evidence_payload,
            "review_pass": "accepted",
        }
        expected: dict[str, Any] = {
            "official_domains": expected_official,
            "approved_domains": expected_approved,
        }
        findings.append({
            "alert_type": reviewed["alert_type"],
            "place_id": f"web:{candidate['domain']}"[:255],
            "listing_name": title[:255],
            "address": candidate["domain"][:255],
            "detected_value": detected,
            "expected_value": expected,
            "severity": reviewed["severity"],
            "confidence": reviewed["confidence"],
            "source_keyword": (
                candidate.get("search_query")
                or (
                    "certificate_transparency"
                    if "certificate_transparency" in candidate.get("sources", [])
                    else None
                )
            ),
        })
        _log_website(
            host=candidate["host"],
            domain=candidate["domain"],
            verdict="alert",
            alert_type=reviewed["alert_type"],
            score=int(reviewed.get("score") or 0),
            severity=reviewed.get("severity"),
            sources=candidate.get("sources"),
            fetch_status=page.get("fetch_status"),
            fetch_error=page.get("fetch_error"),
            parked=bool(page.get("parked_domain")),
            registrar=(rdap or {}).get("registrar"),
            official_subdomain=bool(candidate.get("official_subdomain")),
        )
    result.findings = findings
    result.suppressed = suppressed
    result.review_suppressed = review_suppressed
    result.candidate_log = candidate_log
    result.candidate_log_truncated = log_truncated
    return result
