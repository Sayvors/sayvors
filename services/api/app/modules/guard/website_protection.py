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
import ipaddress
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit, urlunsplit

from ...config import settings

logger = logging.getLogger(__name__)

ALERT_TYPE_LOOKALIKE = "LOOKALIKE_DOMAIN"
ALERT_TYPE_IMPERSONATION = "WEBSITE_IMPERSONATION"
ALERT_TYPE_AGENT = "UNAUTHORIZED_AGENT_SITE"
WEBSITE_ALERT_TYPES = (
    ALERT_TYPE_LOOKALIKE,
    ALERT_TYPE_IMPERSONATION,
    ALERT_TYPE_AGENT,
)
WEBSITE_ALERT_TYPE_RANK = {
    ALERT_TYPE_LOOKALIKE: 1,
    ALERT_TYPE_AGENT: 2,
    ALERT_TYPE_IMPERSONATION: 3,
}

SAFE_BROWSING_REPORT_URL = (
    "https://safebrowsing.google.com/safebrowsing/report_phish/"
)
REGISTRAR_LOOKUP_URL = "https://lookup.icann.org/en/lookup?q={domain}"

ALLOWED_CONTENT_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "text/plain",
}
USER_AGENT = "SayvorsGuardBot/1.0 (+https://sayvors.com/bot)"

# Social/search/directory hosts are not useful impersonation targets for this
# layer: their pages are usually login-walled, are legitimate reviews/news, or
# are handled by platform reporting separately. Free hosting subdomains (e.g.
# sites.google.com, blogspot.com) are intentionally handled by
# SHARED_HOSTING_SUFFIXES below and are never ignored, because they are
# frequently used for phishing pages.
IGNORED_DOMAIN_SUFFIXES = frozenset({
    "google.com",
    "googleusercontent.com",
    "gstatic.com",
    "youtube.com",
    "bing.com",
    "microsoft.com",
    "apple.com",
    "amazon.com",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "snapchat.com",
    "pinterest.com",
    "reddit.com",
    "wikipedia.org",
    "yelp.com",
    "tripadvisor.com",
    "trustpilot.com",
    "yellowpages.com",
    "crunchbase.com",
    "glassdoor.com",
    "indeed.com",
    "booking.com",
    "airbnb.com",
    "goo.gl",
    "maps.app.goo.gl",
    "bit.ly",
    "t.co",
    "tinyurl.com",
})

# Free/user-content hosting platforms where brand impersonation pages commonly
# live. These override the parent-domain ignore rules above (e.g.
# sites.google.com is user content while google.com is ignored).
SHARED_HOSTING_SUFFIXES = frozenset({
    "sites.google.com",
    "pages.dev",
    "vercel.app",
    "netlify.app",
    "github.io",
    "workers.dev",
    "web.app",
    "firebaseapp.com",
    "blogspot.com",
    "glitch.me",
})

# Shared-hosting suffixes whose label before the suffix is tenant-controlled
# (brand-login.pages.dev, brand.blogspot.com). Used by registrable_domain so
# each tenant subdomain is its own identity instead of the platform root.
PRIVATE_SUFFIXES = frozenset({
    "pages.dev",
    "vercel.app",
    "netlify.app",
    "github.io",
    "workers.dev",
    "web.app",
    "firebaseapp.com",
    "blogspot.com",
    "glitch.me",
})

# User-content hosts where the brand typically appears in the URL path
# (sites.google.com/view/<brand>) rather than in the hostname.
PATH_HOSTS = frozenset({"sites.google.com"})

# Common multi-label public suffixes. This is a bounded heuristic rather than
# a full PSL dependency: it only needs to group subdomains for deduplication.
SECOND_LEVEL_SUFFIXES = frozenset({
    "co.uk",
    "org.uk",
    "ac.uk",
    "gov.uk",
    "com.sa",
    "net.sa",
    "org.sa",
    "gov.sa",
    "edu.sa",
    "com.eg",
    "com.ae",
    "com.au",
    "net.au",
    "org.au",
    "co.jp",
    "ne.jp",
    "or.jp",
    "com.br",
    "com.mx",
    "com.tr",
    "com.pk",
    "com.ng",
    "co.za",
    "co.in",
    "com.cn",
    "com.hk",
    "com.sg",
    "co.kr",
})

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


def normalize_host(value: str | None) -> str | None:
    raw = str(value or "").strip().lower().strip(".")
    if not raw or len(raw) > 253:
        return None
    if "://" in raw:
        try:
            raw = (urlsplit(raw).hostname or "").lower().strip(".")
        except ValueError:
            return None
    if raw.startswith("www."):
        raw = raw[4:]
    if ":" in raw:
        raw = raw.split(":", 1)[0]
    if not raw or raw == "localhost" or raw.endswith(".local"):
        return None
    try:
        fixed = raw.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return None
    if _HTTP_URL.match(fixed) or len(fixed) > 253 or "." not in fixed:
        return None
    try:
        ipaddress.ip_address(fixed)
        return None
    except ValueError:
        pass
    labels = fixed.split(".")
    if any(not _HOST_LABEL.match(label) for label in labels):
        return None
    return fixed


def registrable_domain(host: str | None) -> str | None:
    normalized = normalize_host(host)
    if not normalized:
        return None
    if normalized in PATH_HOSTS:
        return normalized
    parts = normalized.split(".")
    for suffix in PRIVATE_SUFFIXES:
        suffix_parts = suffix.split(".")
        if len(parts) > len(suffix_parts) and ".".join(parts[-len(suffix_parts):]) == suffix:
            return ".".join(parts[-(len(suffix_parts) + 1):])
    if len(parts) <= 2:
        return normalized
    if ".".join(parts[-2:]) in SECOND_LEVEL_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def host_matches_set(host: str | None, allowed: set[str] | frozenset[str]) -> bool:
    if not host:
        return False
    for item in allowed:
        if host == item or host.endswith("." + item):
            return True
    return False


def is_shared_hosting_host(host: str | None) -> bool:
    """True for user-content/free-hosting hosts (brand.pages.dev, sites.google.com)."""
    return host_matches_set(host, SHARED_HOSTING_SUFFIXES)


def is_ignored_host(host: str) -> bool:
    # Shared hosting wins over parent-domain ignore rules: sites.google.com is
    # user content even though google.com is ignored.
    if is_shared_hosting_host(host):
        return False
    return host_matches_set(host, IGNORED_DOMAIN_SUFFIXES)


def normalize_web_url(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw or not _HTTP_URL.match(raw):
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.username or parts.password:
        return None
    host = normalize_host(parts.hostname)
    if not host:
        return None
    path = parts.path or "/"
    query = parts.query[:1500]
    return urlunsplit((parts.scheme.lower(), host, path[:2000], query, ""))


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
    tld = parts[-1]
    path_compact = _ascii_compact(url_path or "")[:400]
    path_host = normalized in PATH_HOSTS
    shared_hosting = is_shared_hosting_host(normalized)

    signals: list[str] = []
    score = 0
    brand_in_domain = False
    brand_in_url_path = False
    typo_domain = False
    for token in tokens:
        if not token or len(token) < 4:
            continue
        if path_host:
            if path_compact and (token in path_compact or token in _deobfuscate(path_compact)):
                brand_in_url_path = True
        if token in name_compact or token in deobfuscated:
            brand_in_domain = True
        if token in sld_compact or token in deobf_sld:
            brand_in_domain = True
        if len(token) >= 5 and len(sld_compact) >= 4:
            ratio = difflib.SequenceMatcher(None, sld_compact, token).ratio()
            ratio_deobf = difflib.SequenceMatcher(None, deobf_sld, token).ratio()
            if max(ratio, ratio_deobf) >= 0.82:
                typo_domain = True

    if brand_in_domain:
        signals.append("brand_in_domain")
        score += 35
    if brand_in_url_path:
        signals.append("brand_in_url_path")
        score += 35
    if typo_domain:
        signals.append("typo_domain")
        score += 35
    if shared_hosting:
        signals.append("shared_hosting")
        score += 10

    host_tokens = set(re.split(r"[^a-z0-9]+", normalized))
    compact_for_keywords = (
        f"{name_compact}{path_compact}" if path_host else name_compact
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
        if any(hit in HIGH_RISK_KEYWORDS or hit.replace("-", "") in HIGH_RISK_KEYWORDS for hit in keyword_hits):
            signals.append("high_risk_keyword")
        score += min(30, 15 * len(set(keyword_hits)))

    if tld in SUSPICIOUS_TLDS:
        signals.append("suspicious_tld")
        score += 15

    if "-" in name_compact or "-" in sld:
        signals.append("hyphenated_domain")
        score += 5

    lookalike = brand_in_domain or typo_domain or brand_in_url_path
    return {
        "host": normalized,
        "registrable": registrable_domain(normalized) or normalized,
        "lookalike": lookalike,
        "shared_hosting": shared_hosting,
        "path_host": path_host,
        "signals": _dedupe_signals(signals),
        "score": score,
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
        self.has_password = False
        self.in_title = False
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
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
        "card", "cc-number", "ccnum", "cvv", "cvc", "expiry", "expiration",
        "billing", "iban", "payment", "checkout", "pay now",
    )
    payment_form = any(keyword in form_blob for keyword in payment_keywords)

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

    return {
        "fetched": True,
        "title": title,
        "description": description,
        "page_excerpt": text[:280],
        "forms": parser.form_count,
        "has_password": parser.has_password,
        "login_form": login_form,
        "payment_form": payment_form,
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
        "shared_hosting": "Hosted on a free/shared hosting platform",
        "typo_domain": "Domain resembles your brand (typo)",
        "suspicious_keyword": "Domain contains a suspicious keyword (login/support/secure)",
        "high_risk_keyword": "Domain contains a high-risk keyword (login/payment/verify)",
        "suspicious_tld": "Domain uses a frequently abused TLD",
        "hyphenated_domain": "Domain uses hyphenated brand wording",
        "brand_mentioned_on_page": "Page mentions your brand",
        "brand_in_title": "Brand appears in the page title",
        "login_form": "Page contains a login form or password field",
        "payment_form": "Page contains payment/card fields",
        "official_claim": "Page claims to be the official website",
        "agent_claim": "Page claims to be an official branch/agent/dealer",
        "official_phone_found": "Page shows an official phone number",
        "official_address_found": "Page shows an official address",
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
        {"brand_in_domain", "typo_domain", "brand_in_url_path"} & signals
    )
    has_high_risk = bool(
        signals.intersection({"high_risk_keyword", "login_form", "payment_form"})
    )
    has_supporting_context = bool(
        signals.intersection(
            {
                "suspicious_keyword",
                "suspicious_tld",
                "official_claim",
                "agent_claim",
                "brand_mentioned_on_page",
                "brand_in_title",
                "official_phone_found",
                "official_address_found",
                "hyphenated_domain",
            }
        )
    )

    if alert_type == ALERT_TYPE_LOOKALIKE:
        if "typo_domain" in signals:
            return finding, None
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
            # Login/payment collection on a lookalike or brand-mentioned page
            # is actionable even when the text is sparse.
            if lookalike or page.get("brand_mentioned"):
                return finding, None
        if not page.get("brand_mentioned"):
            return None, "impersonation_missing_brand_mention"
        if not (
            page.get("login_form")
            or page.get("payment_form")
            or page.get("official_claim")
            or page.get("official_phone_found")
            or page.get("official_address_found")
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
) -> dict[str, Any] | None:
    signals = list(domain.get("signals") or [])
    lookalike = bool(domain.get("lookalike"))
    page = analysis or {}
    fetched = bool(page.get("fetched"))
    if fetched:
        if page.get("brand_mentioned"):
            signals.append("brand_mentioned_on_page")
        if page.get("brand_in_title"):
            signals.append("brand_in_title")
        if page.get("login_form"):
            signals.append("login_form")
        if page.get("payment_form"):
            signals.append("payment_form")
        if page.get("official_claim"):
            signals.append("official_claim")
        if page.get("agent_claim"):
            signals.append("agent_claim")
        if page.get("official_phone_found"):
            signals.append("official_phone_found")
        if page.get("official_address_found"):
            signals.append("official_address_found")
    signals = _dedupe_signals(signals)

    brand_mentioned = bool(page.get("brand_mentioned")) if fetched else False
    login_or_payment = bool(page.get("login_form") or page.get("payment_form"))
    official_signal = bool(
        page.get("official_claim")
        or page.get("official_phone_found")
        or page.get("official_address_found")
    )
    agent_signal = bool(page.get("agent_claim"))

    alert_type: str | None = None
    if brand_mentioned and login_or_payment:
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
        alert_type = ALERT_TYPE_LOOKALIKE

    if alert_type is None:
        return None

    if alert_type == ALERT_TYPE_IMPERSONATION:
        confidence = 0.94 if login_or_payment else 0.87
        severity = "high" if (login_or_payment or official_signal) else "medium"
        score = max(int(domain.get("score") or 0), 60 if login_or_payment else 50)
    elif alert_type == ALERT_TYPE_AGENT:
        confidence = 0.82
        severity = "high" if (official_signal and page.get("brand_in_title")) else "medium"
        score = max(int(domain.get("score") or 0), 45)
    else:
        confidence = min(0.9, 0.55 + 0.05 * max(0, len(signals) - 1))
        severity = "high" if (domain.get("score") or 0) >= 60 else "medium"
        score = int(domain.get("score") or 0) or 30

    return {
        "alert_type": alert_type,
        "signals": signals,
        "score": score,
        "confidence": round(float(confidence), 4),
        "severity": severity,
    }


FetchPageFn = Callable[[str], Awaitable[tuple[bytes, str]]]
SearchFn = Callable[[str, str], Awaitable[list[Any]]]
CtFn = Callable[[str], Awaitable[list[str]]]


async def _default_fetch_page(url: str) -> tuple[bytes, str]:
    from ...core.pinned_http import fetch_pinned_media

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
        fetch_pinned_media,
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
    )


async def _default_search(tenant_id: str, query: str, tokens: list[str]) -> list[Any]:
    from ..ai_visibility.search import search_public_web

    return await search_public_web(
        tenant_id,
        query,
        distinctive=set(tokens) or None,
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
    try:
        body, content_type = await (fetch_fn or _default_fetch_page)(url)
    except Exception as exc:  # noqa: BLE001 - one bad candidate must not fail scan
        logger.debug("Guard website fetch failed host=%s err=%s", urlsplit(url).hostname, type(exc).__name__)
        return {"fetched": False, "fetch_status": "unreachable"}
    base_type = (content_type or "").split(";", 1)[0].strip().lower()
    if base_type not in ALLOWED_CONTENT_TYPES:
        return {"fetched": False, "fetch_status": "non_html", "content_type": base_type[:80]}
    if len(body) > _clamp(
        getattr(settings, "GUARD_BRAND_WEBSITE_MAX_PAGE_BYTES", 512 * 1024),
        512 * 1024,
        low=32 * 1024,
        high=2 * 1024 * 1024,
    ):
        return {"fetched": False, "fetch_status": "too_large"}
    html = _decode_html(body, base_type)
    analysis = analyze_html(
        html,
        match_terms=match_terms,
        official_phones=official_phones,
        official_addresses=official_addresses,
    )
    analysis["fetch_status"] = "ok"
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
    search_fn: SearchFn | None = None,
    ct_fn: CtFn | None = None,
    fetch_fn: FetchPageFn | None = None,
    scan_ordinal: int = 0,
    now: datetime | None = None,
) -> WebsiteScanResult:
    """Run one bounded website-protection scan and return alert findings."""
    del now  # findings are stamped by the caller's scan transaction
    result = WebsiteScanResult()
    if not website_scan_enabled():
        return result

    official = {h for h in (normalize_host(x) for x in (official_hosts or set())) if h}
    approved = {
        h for h in (normalize_host(x) for x in (approved_domains or [])) if h
    }
    allowed = official | approved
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

    candidates: dict[str, dict[str, Any]] = {}

    def _add_candidate(
        *,
        url: str,
        host: str,
        source: str,
        title: str = "",
        snippet: str = "",
        search_query: str = "",
    ) -> None:
        domain = score_domain(
            host,
            tokens,
            official_hosts=official,
            approved_hosts=approved,
            url_path=urlsplit(url).path or "/",
        )
        if domain is None:
            return
        if domain.get("path_host") and not (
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
            "lookalike": domain["lookalike"],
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
        # path) over a bare CT root URL; otherwise keep the higher score.
        replace_url = source == "search" and "search" not in existing["sources"]
        replace_url = replace_url or (
            source == existing["sources"][0] and payload["score"] > existing["score"]
        )
        if payload["score"] > existing["score"]:
            existing["score"] = payload["score"]
            existing["signals"] = _dedupe_signals([*existing["signals"], *payload["signals"]])
            existing["lookalike"] = existing["lookalike"] or payload["lookalike"]
        if title and not existing.get("title"):
            existing["title"] = title[:300]
        if snippet and not existing.get("snippet"):
            existing["snippet"] = snippet[:500]
        if search_query and not existing.get("search_query"):
            existing["search_query"] = search_query[:160]
        if replace_url:
            existing["url"] = url
        existing["sources"] = sources

    discovery_errors: list[str] = []
    search_succeeded = False
    discovery_succeeded = False
    search_callable = search_fn or (
        lambda tid, query: _default_search(tid, query, tokens)
    )
    queries = _search_query_plan(
        brand_name,
        max_search,
        aliases=alias_list,
        scan_ordinal=scan_ordinal,
        official_phones=phones,
    )
    for query in queries:
        if len(candidates) >= max_cand:
            break
        try:
            rows = await search_callable(tenant_id, query)
            search_succeeded = True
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
        for row in rows or []:
            if len(candidates) >= max_cand:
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
                source="search",
                title=title,
                snippet=snippet,
                search_query=query,
            )

    ct_enabled = bool(getattr(settings, "GUARD_BRAND_WEBSITE_CT_ENABLED", True))
    if ct_enabled and tokens:
        ct_callable = ct_fn or _default_ct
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

    if discovery_errors and not discovery_succeeded:
        result.error = _source_error_message(discovery_errors, complete=True)
        return result
    visible_warnings = list(result.warnings)
    if search_succeeded and "certificate_transparency_unavailable" in visible_warnings:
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
            0 if item.get("lookalike") else 1,
            -int(item.get("score") or 0),
            0 if "search" in item.get("sources", []) else 1,
            item.get("domain") or "",
        ),
    )[:max_cand]
    result.candidates = len(ordered)

    # Fetch the highest-priority candidates only; the rest still get a
    # domain-level lookalike alert if applicable.
    fetch_targets = ordered[:max_fetch]
    semaphore = asyncio.Semaphore(concurrency)

    async def _one(candidate: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        async with semaphore:
            page = await _fetch_and_analyze(
                candidate["url"],
                match_terms=match_terms,
                official_phones=phones,
                official_addresses=addresses,
                fetch_fn=fetch_fn,
            )
            return candidate, page

    fetched_map: dict[str, dict[str, Any]] = {}
    if fetch_targets:
        fetched = await asyncio.gather(
            *[_one(candidate) for candidate in fetch_targets],
            return_exceptions=True,
        )
        for item in fetched:
            if isinstance(item, BaseException):
                if isinstance(item, asyncio.CancelledError):
                    raise item
                logger.warning("Guard website fetch task failed: %s", type(item).__name__)
                continue
            candidate, page = item
            fetched_map[candidate["domain"]] = page or {}

    findings: list[dict[str, Any]] = []
    expected_official = sorted(official)[:30]
    expected_approved = sorted(approved)[:30]
    suppressed = 0
    for candidate in ordered:
        page = fetched_map.get(candidate["domain"])
        domain_payload = {
            "host": candidate["host"],
            "registrable": candidate["domain"],
            "lookalike": candidate["lookalike"],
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
            if classified is not None and suppression_reason:
                suppressed += 1
                logger.debug(
                    "Guard website finding suppressed brand=%s host=%s type=%s reason=%s",
                    brand_id,
                    candidate.get("host"),
                    classified.get("alert_type"),
                    suppression_reason,
                )
            continue
        page = page or {}
        title = str(page.get("title") or candidate.get("title") or candidate["domain"])
        signals = reviewed["signals"]
        detected: dict[str, Any] = {
            "domain": candidate["domain"],
            "host": candidate["host"],
            "url": candidate["url"],
            "title": title[:300],
            "description": str(page.get("description") or candidate.get("snippet") or "")[:1000],
            "signals": signals,
            "signal_labels": _signal_labels(signals),
            "score": reviewed["score"],
            "fetch_status": page.get("fetch_status") or ("not_fetched" if page is None else "unreachable"),
            "page_excerpt": str(page.get("page_excerpt") or "")[:280],
            "forms": int(page.get("forms") or 0),
            "has_login_form": bool(page.get("login_form")),
            "has_payment_form": bool(page.get("payment_form")),
            "claims_official": bool(page.get("official_claim")),
            "claims_agent": bool(page.get("agent_claim")),
            "brand_mentioned": bool(page.get("brand_mentioned")),
            "official_phone_found": bool(page.get("official_phone_found")),
            "official_address_found": bool(page.get("official_address_found")),
            "discovery": list(candidate.get("sources") or []),
            "search_query": candidate.get("search_query") or None,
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
                or ("certificate_transparency" if "certificate_transparency" in candidate.get("sources", []) else None)
            ),
        })
    result.findings = findings
    result.suppressed = suppressed
    return result
