"""Evidence lookups for website brand protection.

RDAP (registrar, creation date, abuse contact, nameservers), DNS records,
TLS certificate summary, parked-domain heuristics and Google Web Risk lookup.

Every network call is bounded (timeout + byte cap) and goes through the
SSRF-guarded, DNS-pinned fetcher. Every lookup fails soft and returns a
plain dict so one unavailable source never fails a scan.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlencode

from ...config import settings
from .website_discovery import USER_AGENT, normalize_host

logger = logging.getLogger(__name__)

RDAP_BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
RDAP_FALLBACK_BASE = "https://rdap.org/domain"
WEB_RISK_ENDPOINT = "https://webrisk.googleapis.com/v1/uris:search"
WEB_RISK_THREAT_TYPES = (
    "MALWARE",
    "SOCIAL_ENGINEERING",
    "UNWANTED_SOFTWARE",
)

PARKING_NAMESERVERS = (
    "sedoparking.com",
    "parkingcrew.net",
    "bodis.com",
    "above.com",
    "dan.com",
    "afternic.com",
    "hugedomains.com",
    "parklogic.com",
    "domainmarket.com",
    "buydomains.com",
    "undeveloped.com",
    "squadhelp.com",
    "namefind.com",
)
PARKING_TEXT_PHRASES = (
    "domain is for sale",
    "domain may be for sale",
    "buy this domain",
    "this domain is parked",
    "domain parking",
    "the domain name is for sale",
    "this domain has expired",
    "hugedomains",
    "sedo domain parking",
    # Registrar parking/lander pages (e.g. Namecheap's "has been recently
    # registered with namecheap.com" page served for syvors.com).
    "has been recently registered",
    "recently registered with namecheap",
    "namecheap url forward",
    "this domain was recently registered",
    "the domain name has been registered",
    "parked domain",
    "parked free",
)

RDAP_TIMEOUT_SECONDS = 8.0
RDAP_MAX_BYTES = 512 * 1024
DNS_TIMEOUT_SECONDS = 3.0
TLS_TIMEOUT_SECONDS = 4.0

JsonFetchFn = Callable[[str, dict[str, str] | None], Awaitable[Any]]
RdapFn = Callable[..., Awaitable[dict[str, Any]]]
DnsFn = Callable[..., Awaitable[dict[str, Any]]]
TlsFn = Callable[..., Awaitable[dict[str, Any]]]
WebRiskFn = Callable[..., Awaitable[dict[str, Any]]]

_RDAP_BOOTSTRAP: tuple[float, dict[str, str]] | None = None
_RDAP_BOOTSTRAP_SECONDS = 3600.0
_RDAP_LOCK = asyncio.Lock()


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    return _as_aware(parsed)


def domain_age_days(
    created_at: Any, now: datetime | None = None
) -> int | None:
    created = parse_datetime(created_at)
    if created is None:
        return None
    current = _as_aware(now) or datetime.now(timezone.utc)
    return max(0, int((current - created).total_seconds() // 86400))


def _sha256_json(payload: Any) -> str:
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _fetch_json(
    url: str,
    headers: dict[str, str] | None = None,
    *,
    timeout: float = RDAP_TIMEOUT_SECONDS,
    max_bytes: int = RDAP_MAX_BYTES,
) -> Any:
    from ...core.pinned_http import fetch_pinned_media

    request_headers = {"Accept": "application/json"}
    request_headers.update(headers or {})
    body, _content_type = await asyncio.to_thread(
        fetch_pinned_media,
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        user_agent=USER_AGENT,
        headers=request_headers,
    )
    if isinstance(body, str):
        return json.loads(body)
    return json.loads(body.decode("utf-8"))


def extract_rdap_summary(payload: Any, domain: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {
            "looked_up": False,
            "domain": domain,
            "error": "invalid_rdap_payload",
        }
    registrar: str | None = None
    abuse_emails: list[str] = []
    all_emails: list[str] = []

    def _walk(entity: Any, depth: int = 0) -> None:
        nonlocal registrar
        if not isinstance(entity, dict) or depth > 4:
            return
        roles = {
            str(role).lower()
            for role in (entity.get("roles") or [])
            if str(role or "").strip()
        }
        fn: str | None = None
        emails: list[str] = []
        vcard = entity.get("vcardArray")
        if isinstance(vcard, list) and len(vcard) > 1 and isinstance(vcard[1], list):
            for prop in vcard[1]:
                if not isinstance(prop, list) or len(prop) < 4:
                    continue
                kind = str(prop[0]).lower()
                raw_value = prop[3]
                if isinstance(raw_value, list):
                    raw_value = " ".join(str(item) for item in raw_value)
                value = str(raw_value or "").strip()
                if kind == "fn" and value and fn is None:
                    fn = value[:200]
                elif kind == "email" and value and "@" in value:
                    emails.append(value[:254])
        if "registrar" in roles and fn and registrar is None:
            registrar = fn
        for email in emails:
            all_emails.append(email)
            if "abuse" in email.lower():
                abuse_emails.append(email)
        if "abuse" in roles:
            abuse_emails.extend(emails)
        nested = entity.get("entities")
        if isinstance(nested, list):
            for child in nested:
                _walk(child, depth + 1)

    entities = payload.get("entities")
    if isinstance(entities, list):
        for entity in entities:
            _walk(entity)

    events: dict[str, str] = {}
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        action = str(event.get("eventAction") or "").strip().lower()
        date = str(event.get("eventDate") or "").strip()
        if action and date and action not in events:
            events[action] = date
    nameservers: list[str] = []
    for item in payload.get("nameservers") or []:
        if isinstance(item, dict):
            name = str(item.get("ldhName") or item.get("unicodeName") or "").lower()
            if name and name not in nameservers:
                nameservers.append(name[:253])
    statuses = [
        str(item) for item in (payload.get("status") or []) if str(item or "").strip()
    ][:10]
    abuse_email = (
        abuse_emails[0]
        if abuse_emails
        else (all_emails[0] if all_emails else None)
    )
    return {
        "looked_up": True,
        "domain": str(payload.get("ldhName") or domain).lower(),
        "registrar": registrar,
        "abuse_email": abuse_email,
        "created_at": events.get("registration"),
        "updated_at": events.get("last changed") or events.get("last update"),
        "expires_at": events.get("expiration"),
        "statuses": statuses,
        "nameservers": nameservers[:10],
        "emails": all_emails[:5],
        "raw_sha256": _sha256_json(payload),
        "error": None,
    }


async def _rdap_bootstrap() -> dict[str, str]:
    global _RDAP_BOOTSTRAP
    now = time.monotonic()
    if _RDAP_BOOTSTRAP and _RDAP_BOOTSTRAP[0] > now:
        return _RDAP_BOOTSTRAP[1]
    async with _RDAP_LOCK:
        now = time.monotonic()
        if _RDAP_BOOTSTRAP and _RDAP_BOOTSTRAP[0] > now:
            return _RDAP_BOOTSTRAP[1]
        payload = await _fetch_json(
            RDAP_BOOTSTRAP_URL,
            timeout=RDAP_TIMEOUT_SECONDS,
            max_bytes=RDAP_MAX_BYTES,
        )
        mapping: dict[str, str] = {}
        if isinstance(payload, dict):
            for service in payload.get("services") or []:
                if not isinstance(service, list) or len(service) < 2:
                    continue
                urls = service[1] if isinstance(service[1], list) else []
                base = next(
                    (
                        str(url).rstrip("/")
                        for url in urls
                        if isinstance(url, str) and url.startswith("https://")
                    ),
                    "",
                )
                if not base:
                    continue
                for tld in service[0] or []:
                    key = str(tld or "").lower().strip(".")
                    if key:
                        mapping[key] = base
        _RDAP_BOOTSTRAP = (now + _RDAP_BOOTSTRAP_SECONDS, mapping)
        return mapping


async def lookup_rdap(
    domain: str, *, fetch_fn: JsonFetchFn | None = None
) -> dict[str, Any]:
    """RDAP summary for one domain. Never raises; ``looked_up`` says if it worked."""
    clean = normalize_host(domain)
    if not clean:
        return {
            "looked_up": False,
            "domain": str(domain or ""),
            "error": "invalid_domain",
        }
    tld = clean.rsplit(".", 1)[-1]
    urls: list[str] = []
    if fetch_fn is not None:
        urls = [f"{RDAP_FALLBACK_BASE}/{quote(clean, safe='')}"]
    else:
        try:
            mapping = await _rdap_bootstrap()
            base = mapping.get(tld)
            if base:
                urls.append(f"{base}/domain/{quote(clean, safe='')}")
        except Exception as exc:  # noqa: BLE001 - fallback below still works
            logger.debug(
                "Guard RDAP bootstrap failed: %s: %s", type(exc).__name__, str(exc)[:120]
            )
        urls.append(f"{RDAP_FALLBACK_BASE}/{quote(clean, safe='')}")
    last_error: Exception | None = None
    for url in urls:
        try:
            if fetch_fn is not None:
                payload = await fetch_fn(url, None)
            else:
                payload = await _fetch_json(
                    url, timeout=RDAP_TIMEOUT_SECONDS, max_bytes=RDAP_MAX_BYTES
                )
            return extract_rdap_summary(payload, clean)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - one source, never fail scan
            last_error = exc
    return {
        "looked_up": False,
        "domain": clean,
        "error": f"{type(last_error).__name__}: {str(last_error)[:160]}"
        if last_error
        else "unavailable",
    }


async def lookup_dns(
    host: str, *, resolver: Callable[[str], Awaitable[Any]] | None = None
) -> dict[str, Any]:
    """Resolve A/AAAA (and MX/NS/TXT via dnspython when installed)."""
    clean = normalize_host(host)
    if not clean:
        return {
            "looked_up": False,
            "host": str(host or ""),
            "a": [],
            "aaaa": [],
            "mx": [],
            "ns": [],
            "txt": [],
            "error": "invalid_host",
        }
    result: dict[str, Any] = {
        "looked_up": True,
        "host": clean,
        "a": [],
        "aaaa": [],
        "mx": [],
        "ns": [],
        "txt": [],
        "error": None,
    }
    if resolver is not None:
        try:
            answer = await resolver(clean)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            result["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
            return result
        if isinstance(answer, dict):
            for key in ("a", "aaaa", "mx", "ns", "txt"):
                value = answer.get(key)
                if isinstance(value, list):
                    result[key] = [str(item)[:255] for item in value[:20]]
        return result
    try:
        infos = await asyncio.wait_for(
            asyncio.to_thread(
                socket.getaddrinfo, clean, None, 0, socket.SOCK_STREAM
            ),
            timeout=DNS_TIMEOUT_SECONDS,
        )
        for info in infos or []:
            address = str((info[4] or ("",))[0] or "")
            if not address:
                continue
            family = info[0]
            if family == socket.AF_INET6:
                if address not in result["aaaa"]:
                    result["aaaa"].append(address)
            elif address not in result["a"]:
                result["a"].append(address)
    except Exception as exc:  # noqa: BLE001 - no records is a valid answer
        result["error"] = f"{type(exc).__name__}"
    try:
        import dns.asyncresolver  # type: ignore  # optional dependency at runtime

        async def _query(name: str, rrtype: str) -> list[str]:
            try:
                answers = await asyncio.wait_for(
                    dns.asyncresolver.resolve(name, rrtype),
                    timeout=DNS_TIMEOUT_SECONDS,
                )
                return [str(item).strip(".\"")[:255] for item in answers][:20]
            except Exception:  # noqa: BLE001
                return []

        mx_results, ns_results, txt_results = await asyncio.gather(
            _query(clean, "MX"), _query(clean, "NS"), _query(clean, "TXT")
        )
        result["mx"] = [item for item in mx_results if item]
        result["ns"] = [item for item in ns_results if item]
        result["txt"] = [item for item in txt_results if item]
    except Exception:  # noqa: BLE001 - dnspython optional
        pass
    return result


def _tls_context(*, verify: bool = True) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if verify:
        try:
            import certifi

            context.load_verify_locations(cafile=certifi.where())
        except Exception:  # noqa: BLE001 - system store may already be loaded
            pass
        return context
    # Certificate metadata only: no content is requested with this context.
    # It exists so a self-signed/misissued cert is still recorded as evidence.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _tls_sync(host: str, port: int, timeout: float) -> dict[str, Any]:
    from ...core.http import resolve_public_ips

    ips = resolve_public_ips(host)
    if not ips:
        return {"available": False, "error": "unresolvable"}
    der: bytes | None = None
    cipher = None
    verified = False
    last_error: Exception | None = None
    for verify in (True, False):
        context = _tls_context(verify=verify)
        try:
            raw_sock = socket.create_connection((ips[0], port), timeout=timeout)
        except OSError as exc:
            return {"available": False, "error": type(exc).__name__}
        try:
            with context.wrap_socket(raw_sock, server_hostname=host) as tls_sock:
                der = tls_sock.getpeercert(binary_form=True)
                cipher = tls_sock.cipher()
            verified = verify
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001 - TLS failure is evidence, not error
            last_error = exc
            continue
        finally:
            try:
                raw_sock.close()
            except OSError:
                pass
    if not der:
        return {
            "available": False,
            "error": type(last_error).__name__ if last_error else "no_certificate",
        }
    summary: dict[str, Any] = {
        "available": True,
        "verified": verified,
        "sha256": hashlib.sha256(der).hexdigest(),
        "cipher": cipher[0] if isinstance(cipher, tuple) and cipher else None,
        "error": None,
    }
    try:
        from cryptography import x509

        cert = x509.load_der_x509_certificate(der)
        summary["subject"] = cert.subject.rfc4514_string()[:300]
        summary["issuer"] = cert.issuer.rfc4514_string()[:300]
        summary["not_before"] = cert.not_valid_before_utc.isoformat()
        summary["not_after"] = cert.not_valid_after_utc.isoformat()
        try:
            extension = cert.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            )
            summary["san"] = [
                str(name)[:200]
                for name in extension.value.get_values_for_type(x509.DNSName)
            ][:10]
        except x509.ExtensionNotFound:
            summary["san"] = []
    except Exception:  # noqa: BLE001 - hashes still usable without x509 parse
        pass
    return summary


async def lookup_tls_certificate(
    host: str, *, port: int = 443, timeout: float = TLS_TIMEOUT_SECONDS
) -> dict[str, Any]:
    clean = normalize_host(host)
    if not clean:
        return {"available": False, "error": "invalid_host"}
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_tls_sync, clean, port, timeout),
            timeout=timeout + 1.0,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": type(exc).__name__}


def is_parked_domain(
    rdap: dict[str, Any] | None,
    dns: dict[str, Any] | None,
    analysis: dict[str, Any] | None,
) -> bool:
    """Heuristic for parked/for-sale domains (reduces false positives)."""
    nameservers = " ".join(
        str(item) for item in ((rdap or {}).get("nameservers") or [])
    ).lower()
    if nameservers and any(
        marker in nameservers for marker in PARKING_NAMESERVERS
    ):
        return True
    page = analysis or {}
    text = " ".join(
        [
            str(page.get("title") or ""),
            str(page.get("description") or ""),
            str(page.get("page_excerpt") or ""),
        ]
    ).lower()
    return any(phrase in text for phrase in PARKING_TEXT_PHRASES)


async def web_risk_lookup(
    url: str,
    *,
    api_key: str | None = None,
    fetch_fn: JsonFetchFn | None = None,
) -> dict[str, Any]:
    """Google Web Risk lookup (commercial-safe; 100k calls/month free)."""
    key = (
        api_key
        if api_key is not None
        else str(getattr(settings, "GOOGLE_WEB_RISK_API_KEY", "") or "")
    ).strip()
    if not key:
        return {"checked": False, "flagged": False, "threat_types": []}
    clean = str(url or "").strip()
    if not clean:
        return {"checked": False, "flagged": False, "threat_types": []}
    params = [("uri", clean)]
    params.extend(("threatTypes", item) for item in WEB_RISK_THREAT_TYPES)
    endpoint = f"{WEB_RISK_ENDPOINT}?{urlencode(params)}"
    try:
        if fetch_fn is not None:
            payload = await fetch_fn(endpoint, {"X-Goog-Api-Key": key})
        else:
            payload = await _fetch_json(
                endpoint,
                {"X-Goog-Api-Key": key},
                timeout=6.0,
                max_bytes=64 * 1024,
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - enrichment only
        return {
            "checked": False,
            "flagged": False,
            "threat_types": [],
            "error": f"{type(exc).__name__}: {str(exc)[:120]}",
        }
    threat = payload.get("threat") if isinstance(payload, dict) else None
    types = (
        [str(item) for item in (threat.get("threatTypes") or [])]
        if isinstance(threat, dict)
        else []
    )
    return {
        "checked": True,
        "flagged": bool(types),
        "threat_types": types[:5],
    }
