"""Website brand-protection discovery primitives.

Host/domain normalization, shared-hosting platform handling, IDN/homoglyph
skeletons, bounded domain permutation generation, Certificate Transparency
lookups (crt.sh is in ``website_protection``; ctlogs.dev and Cert Spotter are
here) and DNS resolution prefiltering.

Everything is bounded and deterministic. No LLM is involved.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import time
import unicodedata
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from ...config import settings

logger = logging.getLogger(__name__)

USER_AGENT = "SayvorsGuardBot/1.0 (+https://sayvors.com/bot)"

# Social/search/directory hosts are not useful impersonation targets for this
# layer: their pages are usually login-walled, are legitimate reviews/news, or
# are handled by platform reporting separately. Free hosting subdomains (e.g.
# sites.google.com, blogspot.com) are intentionally handled by
# SHARED_HOSTING_SUFFIXES and are never ignored because they are frequently
# used for phishing pages.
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

_HTTP_URL = re.compile(r"^https?://", re.I)
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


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
        if (
            len(parts) > len(suffix_parts)
            and ".".join(parts[-len(suffix_parts):]) == suffix
        ):
            return ".".join(parts[-(len(suffix_parts) + 1):])
    if len(parts) <= 2:
        return normalized
    if ".".join(parts[-2:]) in SECOND_LEVEL_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def host_matches_set(
    host: str | None, allowed: set[str] | frozenset[str]
) -> bool:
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


# ── IDN / homoglyph skeletons ───────────────────────────────────────────────

# Common confusable characters (Cyrillic, Greek, Latin extensions,
# fullwidth handled by NFKD). Used to compare punycode/IDN hosts against the
# ASCII brand tokens. This is a bounded subset of Unicode UTS #39 data.
CONFUSABLES: dict[str, str] = {
    # Cyrillic
    "а": "a", "б": "b", "в": "b", "г": "r", "д": "d", "е": "e", "ё": "e",
    "ж": "x", "з": "3", "и": "u", "й": "u", "к": "k", "л": "n", "м": "m",
    "н": "h", "о": "o", "п": "n", "р": "p", "с": "c", "т": "t", "у": "y",
    "ф": "q", "х": "x", "ц": "u", "ч": "4", "ш": "w", "щ": "w", "ъ": "b",
    "ы": "bi", "ь": "b", "э": "e", "ю": "io", "я": "r",
    # Greek
    "α": "a", "β": "b", "γ": "y", "δ": "d", "ε": "e", "ζ": "z", "η": "n",
    "θ": "o", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "v", "ξ": "x",
    "ο": "o", "π": "n", "ρ": "p", "σ": "o", "ς": "c", "τ": "t", "υ": "u",
    "φ": "o", "χ": "x", "ψ": "w", "ω": "w",
    # Latin extensions / lookalikes
    "ı": "i", "İ": "i", "ɑ": "a", "ɡ": "g", "ʟ": "l", "ɪ": "i", "ɴ": "n",
    "ø": "o", "đ": "d", "ð": "d", "þ": "p", "ł": "l", "æ": "ae", "œ": "oe",
    "ß": "ss", "ɾ": "r", "ʏ": "y", "ʜ": "h", "ʟ": "l",
    # Digits commonly substituted for letters
    "0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b",
}


def _decode_idn_label(label: str) -> tuple[str, bool]:
    if label.lower().startswith("xn--"):
        try:
            return label.encode("ascii").decode("idna"), True
        except (UnicodeError, ValueError):
            return label, True
    return label, any(ord(ch) > 127 for ch in label)


def _fold_confusables(value: str) -> str:
    out: list[str] = []
    for ch in value:
        low = ch.lower()
        if low in CONFUSABLES:
            out.append(CONFUSABLES[low])
            continue
        decomposed = unicodedata.normalize("NFKD", ch)
        ascii_part = "".join(
            c for c in decomposed if ord(c) < 128 and c.isalnum()
        )
        if ascii_part:
            out.append(ascii_part.lower())
        elif ch.isalnum():
            out.append(low)
    return "".join(out)


def idn_skeleton(host: str | None) -> tuple[str, bool]:
    """Return ``(skeleton, changed)`` for a hostname.

    ``changed`` is True when the host used punycode, non-ASCII characters or
    confusable/digit substitutions, i.e. it is a candidate homoglyph domain.
    """
    normalized = normalize_host(host)
    if not normalized:
        return "", False
    labels: list[str] = []
    changed = False
    for label in normalized.split("."):
        decoded, was_idn = _decode_idn_label(label)
        changed = changed or was_idn
        folded = _fold_confusables(decoded)
        if folded != label:
            changed = True
        labels.append(folded or label)
    return ".".join(labels), changed


# ── Bounded domain permutations ────────────────────────────────────────────

PERMUTATION_TLDS = (
    "com", "net", "org", "co", "io", "app", "sa", "com.sa", "ae", "com.eg",
    "shop", "store", "site", "online", "xyz", "top", "info",
)
PERMUTATION_KEYWORDS = (
    "login", "verify", "support", "official", "care", "service", "agent",
    "order", "pay", "payment", "account", "sa", "ksa", "gulf", "admin",
)
_PERMUTATION_TLDS_BY_KEYWORD = ("com", "net", "sa", "com.sa", "ae")
_PERMUTATION_TLDS_TYPO = ("com", "net", "sa", "com.sa", "ae")
_PERMUTATION_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _valid_domain(candidate: str) -> bool:
    if not candidate or len(candidate) > 253 or "." not in candidate:
        return False
    return all(
        _PERMUTATION_LABEL_RE.match(label) for label in candidate.split(".")
    )


def _typo_variants(token: str) -> list[str]:
    if len(token) < 5:
        return []
    variants: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        if len(value) >= 4 and value != token and value not in seen:
            seen.add(value)
            variants.append(value)

    # Omission (two positions), transposition, duplication, trailing insertions.
    for index in (len(token) - 1, 1, len(token) // 2):
        if 0 < index < len(token):
            add(token[:index] + token[index + 1 :])
    if len(token) >= 5:
        add(token[:1] + token[2] + token[1] + token[3:])
    add(token + token[0])
    add(token + "s")
    add(token[:-1] + "s")
    return variants[:6]


def generate_domain_permutations(
    brand_name: str,
    tokens: list[str],
    *,
    max_domains: int = 200,
) -> list[str]:
    """Generate a bounded, deterministic list of candidate lookalike domains.

    The brand name's ASCII tokens are combined with high-risk keywords, common
    TLDs, and small typo families. The result is only a candidate list; DNS
    resolution and scoring decide what becomes an alert.
    """
    limit = max(0, min(1000, int(max_domains or 0)))
    if limit == 0:
        return []
    usable = [t for t in (tokens or []) if t and len(t) >= 4]
    if not usable:
        ascii_name = re.sub(r"[^a-z0-9]+", "", str(brand_name or "").lower())
        if len(ascii_name) >= 4:
            usable = [ascii_name]
    if not usable:
        return []
    out: list[str] = []
    seen: set[str] = set()

    def add(candidate: str) -> None:
        label = candidate.lower()
        if len(out) >= limit or label in seen:
            return
        if not _valid_domain(label):
            return
        seen.add(label)
        out.append(label)

    primary_tokens = usable[:2]
    typo_map = {token: _typo_variants(token)[:4] for token in primary_tokens}
    # 1) Typo families first (highest-signal lookalikes), interleaved across
    # tokens so a long brand phrase's short word gets equal coverage.
    for index in range(4):
        for token in primary_tokens:
            variants = typo_map.get(token) or []
            if index >= len(variants):
                continue
            for tld in _PERMUTATION_TLDS_TYPO:
                add(f"{variants[index]}.{tld}")
    # 2) Bare brand on common TLDs.
    for tld in PERMUTATION_TLDS:
        for token in primary_tokens:
            add(f"{token}.{tld}")
    # 3) Brand + impersonation keyword combos, interleaved across tokens.
    for word in PERMUTATION_KEYWORDS:
        for token in primary_tokens:
            for tld in _PERMUTATION_TLDS_BY_KEYWORD:
                add(f"{token}-{word}.{tld}")
                add(f"{token}{word}.{tld}")
        if len(out) >= limit:
            break
    return out[:limit]


# ── Certificate Transparency sources ───────────────────────────────────────

def _load_json(body: bytes | str) -> Any:
    if isinstance(body, bytes):
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = body.decode("latin-1", errors="replace")
    else:
        text = body
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def parse_certspotter_hosts(body: bytes | str) -> list[dict[str, Any]]:
    """Parse Cert Spotter issuances JSON into ``[{host, first_seen}]``."""
    payload = _load_json(body)
    if not isinstance(payload, list):
        return []
    earliest: dict[str, str] = {}
    order: list[str] = []
    for item in payload[:500]:
        if not isinstance(item, dict):
            continue
        not_before = str(item.get("not_before") or "").strip()
        names = item.get("dns_names")
        if not isinstance(names, list):
            continue
        for raw in names[:50]:
            candidate = str(raw or "").strip().lower()
            if not candidate or candidate.startswith("*."):
                continue
            host = normalize_host(candidate)
            if not host:
                continue
            if host not in earliest:
                earliest[host] = not_before
                order.append(host)
            elif not_before and (
                not earliest[host] or not_before < earliest[host]
            ):
                earliest[host] = not_before
    return [
        {"host": host, "first_seen": earliest.get(host) or None}
        for host in order[:200]
    ]


def parse_ctlogs_hosts(body: bytes | str) -> list[dict[str, Any]]:
    """Parse ctlogs.dev ``/v1/hosts/{domain}`` JSON into host records."""
    payload = _load_json(body)
    rows = payload.get("hosts") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows[:200]:
        if not isinstance(row, dict):
            continue
        host = normalize_host(str(row.get("host") or ""))
        if not host or host.startswith("*."):
            continue
        first_seen = (
            row.get("first_seen")
            or row.get("first_not_before")
            or row.get("last_not_before")
        )
        out.append({
            "host": host,
            "first_seen": str(first_seen) if first_seen else None,
        })
    return out


def parse_ctlogs_org_hosts(body: bytes | str) -> list[str]:
    """Extract hostnames from ctlogs.dev ``/v1/org?q=`` rows."""
    payload = _load_json(body)
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    hosts: list[str] = []
    seen: set[str] = set()
    for row in rows[:200]:
        if not isinstance(row, dict):
            continue
        raw_names: list[Any] = []
        for key in ("domains", "dns_names", "names"):
            value = row.get(key)
            if isinstance(value, list):
                raw_names.extend(value[:50])
        for key in ("subject_cn", "common_name"):
            value = row.get(key)
            if isinstance(value, str) and value:
                raw_names.append(value)
        for raw in raw_names:
            candidate = str(raw or "").strip().lower()
            if not candidate or candidate.startswith("*.") or " " in candidate:
                continue
            host = normalize_host(candidate)
            if host and host not in seen:
                seen.add(host)
                hosts.append(host)
                if len(hosts) >= 200:
                    return hosts
    return hosts


async def _fetch_ct_json(
    url: str, headers: dict[str, str] | None = None
) -> tuple[bytes, str]:
    from ...core.pinned_http import fetch_pinned_media

    timeout = 8.0
    max_bytes = 2 * 1024 * 1024
    try:
        timeout = float(
            getattr(settings, "GUARD_BRAND_WEBSITE_CT_TIMEOUT_SECONDS", 8.0) or 8.0
        )
    except (TypeError, ValueError):
        timeout = 8.0
    try:
        max_bytes = int(
            getattr(settings, "GUARD_BRAND_WEBSITE_CT_MAX_BYTES", 2 * 1024 * 1024)
            or 2 * 1024 * 1024
        )
    except (TypeError, ValueError):
        max_bytes = 2 * 1024 * 1024
    timeout = max(2.0, min(20.0, timeout))
    max_bytes = max(64 * 1024, min(4 * 1024 * 1024, max_bytes))
    request_headers = {"Accept": "application/json"}
    request_headers.update(headers or {})
    return await asyncio.to_thread(
        fetch_pinned_media,
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
        headers=request_headers,
    )


def _certspotter_headers() -> dict[str, str]:
    key = str(getattr(settings, "SSL_MATE_CT_API_KEY", "") or "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


def _ctlogs_headers() -> dict[str, str]:
    key = str(getattr(settings, "CTLOGS_API_KEY", "") or "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


async def lookup_certspotter(
    domain: str, *, include_subdomains: bool = True
) -> list[dict[str, Any]]:
    """Certificates for one domain (optionally its subdomains) via Cert Spotter."""
    clean = normalize_host(domain)
    if not clean:
        return []
    url = (
        "https://api.certspotter.com/v1/issuances"
        f"?domain={quote(clean, safe='')}"
        f"&include_subdomains={'true' if include_subdomains else 'false'}"
        "&expand=dns_names"
    )
    body, _content_type = await _fetch_ct_json(url, _certspotter_headers())
    return parse_certspotter_hosts(body)


async def lookup_ctlogs_org(brand_name: str) -> list[str]:
    """Certificates whose subject organisation matches the brand via ctlogs.dev."""
    name = " ".join(str(brand_name or "").split())[:120]
    if not name:
        return []
    url = f"https://api.ctlogs.dev/v1/org?q={quote(name, safe='')}"
    body, _content_type = await _fetch_ct_json(url, _ctlogs_headers())
    return parse_ctlogs_org_hosts(body)


async def lookup_official_ct(domain: str) -> list[dict[str, Any]]:
    """Hostnames ever certified under an official domain, with earliest date.

    Uses ctlogs.dev ``/v1/hosts/{domain}`` first, then Cert Spotter. Both are
    optional and fail soft: callers see the raised error only when both fail.
    """
    clean = normalize_host(domain)
    if not clean:
        return []
    errors: list[Exception] = []
    ctlogs_enabled = bool(
        getattr(settings, "GUARD_BRAND_WEBSITE_CTLOGS_ENABLED", True)
    )
    if ctlogs_enabled:
        try:
            body, _content_type = await _fetch_ct_json(
                f"https://api.ctlogs.dev/v1/hosts/{quote(clean, safe='')}",
                _ctlogs_headers(),
            )
            return parse_ctlogs_hosts(body)
        except Exception as exc:  # noqa: BLE001 - fall back to Cert Spotter
            errors.append(exc)
            logger.warning(
                "Guard ctlogs host lookup failed domain=%s err=%s: %s",
                clean,
                type(exc).__name__,
                str(exc)[:160],
            )
    certspotter_enabled = bool(
        getattr(settings, "GUARD_BRAND_WEBSITE_CERTSPOTTER_ENABLED", True)
    )
    if certspotter_enabled:
        try:
            return await lookup_certspotter(clean, include_subdomains=True)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            logger.warning(
                "Guard Cert Spotter lookup failed domain=%s err=%s: %s",
                clean,
                type(exc).__name__,
                str(exc)[:160],
            )
    if errors:
        raise errors[-1]
    return []


# ── DNS prefilter for permutations ─────────────────────────────────────────

_OFFICIAL_CT_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_OFFICIAL_CT_CACHE_SECONDS = 300.0


async def default_resolve_host(host: str) -> bool:
    """True when ``host`` resolves to at least one globally routable IP."""
    from ...core.http import resolve_public_ips

    try:
        ips = await asyncio.wait_for(
            asyncio.to_thread(resolve_public_ips, host), timeout=3.0
        )
    except Exception:  # noqa: BLE001 - unresolvable is a normal negative
        return False
    return bool(ips)


async def filter_registered_domains(
    domains: list[str],
    *,
    resolve_fn=None,
    max_concurrency: int = 20,
) -> list[str]:
    """Keep only domains that resolve publicly, bounded and order-preserving."""
    resolver = resolve_fn or default_resolve_host
    semaphore = asyncio.Semaphore(max(1, min(50, int(max_concurrency or 20))))

    async def _one(domain: str) -> bool:
        async with semaphore:
            try:
                return bool(await resolver(domain))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one lookup never fails the scan
                return False

    if not domains:
        return []
    results = await asyncio.gather(*[_one(domain) for domain in domains])
    return [domain for domain, ok in zip(domains, results) if ok]


def cached_official_ct_lookup():
    """Return a TTL-cached wrapper around :func:`lookup_official_ct`."""
    async def _lookup(domain: str) -> list[dict[str, Any]]:
        key = str(domain or "").lower()
        now = time.monotonic()
        cached = _OFFICIAL_CT_CACHE.get(key)
        if cached and cached[0] > now:
            return list(cached[1])
        rows = await lookup_official_ct(key)
        if len(_OFFICIAL_CT_CACHE) >= 500:
            _OFFICIAL_CT_CACHE.clear()
        _OFFICIAL_CT_CACHE[key] = (now + _OFFICIAL_CT_CACHE_SECONDS, list(rows))
        return rows

    return _lookup
