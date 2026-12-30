"""DNS-rebinding-proof fetching for user-supplied URLs.

Threat: validation resolves example.com -> public 1.2.3.4, but the fetch
re-resolves and the attacker's DNS now answers 127.0.0.1 (TOCTOU). Fix:
resolve ONCE via resolve_public_ips(), then dial exactly that IP while
keeping the original hostname for the Host header, TLS SNI and cert
verification (all derived from the request URL by httpcore, untouched).

Each redirect hop is re-validated AND re-pinned, so cross-host redirects
can't smuggle a private target through a public start URL either.
"""
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpcore

from .http import (
    MAX_FETCH_BYTES,
    MAX_REDIRECT_HOPS,
    UnsafeUrlError,
    assert_public_http_url,
    is_trusted_google_media_host,
    resolve_public_ips,
)

_REDIRECTS = {301, 302, 303, 307, 308}
_CRAWLABLE_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
_TIMEOUTS = {"connect": 10.0, "read": 20.0, "write": 10.0, "pool": 10.0}
_EVIDENCE_HEADER_NAMES = frozenset({
    "server",
    "content-type",
    "content-length",
    "x-powered-by",
    "via",
    "location",
})


@dataclass(frozen=True)
class PinnedFetchResult:
    """SSRF-pinned GET result with evidence metadata.

    ``redirect_chain`` is the sequence of validated URLs visited, starting
    with the requested URL and ending with ``final_url``.
    """

    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    content_type: str = ""
    final_url: str = ""
    redirect_chain: list[str] = field(default_factory=list)


def _validated_header_pairs(
    headers: dict[str, str] | None,
) -> list[tuple[bytes, bytes]]:
    pairs: list[tuple[bytes, bytes]] = []
    for key, value in (headers or {}).items():
        name = str(key or "").strip()
        val = str(value or "").strip()
        if (
            not name
            or "\r" in name
            or "\n" in name
            or "\r" in val
            or "\n" in val
        ):
            raise ValueError("invalid request header")
        try:
            pairs.append((name.encode("latin-1"), val.encode("latin-1")))
        except UnicodeEncodeError as exc:
            raise ValueError("invalid request header") from exc
    return pairs


class _PinnedBackend(httpcore.SyncBackend):
    """Network backend that TCP-dials a pre-validated IP.

    Only the dial target changes: Host header, SNI and certificate checks
    keep using the request's original hostname (httpcore derives those from
    the URL/origin, never from the socket peer).
    """

    def __init__(self, ip: str):
        self._ip = ip

    def connect_tcp(self, host: str, port: int, timeout=None, local_address=None, socket_options=None):
        return super().connect_tcp(
            self._ip, port, timeout, local_address, socket_options
        )


def _header(headers, name: str) -> str:
    """First value of `name` from an httpcore header list, or ""."""
    target = name.encode("latin-1")
    for key, value in headers:
        if key.lower() == target:
            return value.decode("latin-1")
    return ""


def _host_allowed(host: str, allowed_hosts: frozenset[str], host_suffixes: Sequence[str]) -> bool:
    """Exact match for a fixed host list, suffix match for CDN-style hosts.

    Suffixes carry their leading dot, so ".fbcdn.net" accepts
    "scontent.fna.fbcdn.net" but never "notfbcdn.net".
    """
    if host in allowed_hosts:
        return True
    return any(host.endswith(suffix) for suffix in host_suffixes)


class PinnedStream:
    """A DNS-pinned HTTP response opened for incremental reading.

    For media too large to buffer: `fetch_pinned_bytes` caps at
    MAX_FETCH_BYTES and returns the whole body, which cannot serve a video.
    The pool owns the pinned connection, so it stays open until close() —
    the caller that opens a stream is the caller that must close it.
    """

    def __init__(self, pool: httpcore.ConnectionPool, resp: httpcore.Response):
        self._pool = pool
        self._resp = resp
        self._closed = False

    @property
    def status(self) -> int:
        return self._resp.status

    @property
    def headers(self) -> list[tuple[bytes, bytes]]:
        return list(self._resp.headers)

    def iter_bytes(self):
        """Yield the body as it arrives. Single-pass; call close() after."""
        for chunk in self._resp.stream:
            yield chunk

    def close(self) -> None:
        """Release the pinned connection. Idempotent: a streaming response
        closes it from its own teardown AND from a background task, and
        neither may fail for having run first."""
        if self._closed:
            return
        self._closed = True
        try:
            self._resp.close()
        finally:
            self._pool.close()


def open_pinned_stream(
    url: str,
    *,
    request_headers: Sequence[tuple[bytes, bytes]] = (),
    allowed_hosts: frozenset[str] = frozenset(),
    host_suffixes: Sequence[str] = (),
    timeout: float = 30.0,
) -> PinnedStream:
    """GET `url` with the SSRF guard and DNS pinning, body left unread.

    This is the streaming sibling of `fetch_pinned_bytes` and the only
    sanctioned replacement for a raw httpx fetch of a caller-supplied URL:
    same per-hop validation and re-pinning, but the response is handed back
    open so the caller can relay it chunk by chunk under its own size cap.

    A host restriction is mandatory. Without one this would be an open
    relay to any publicly resolvable host, which is precisely the primitive
    the guard exists to prevent.

    Each redirect hop is re-validated AND re-pinned, and the pin for a hop
    lives exactly as long as that hop's response. Raises UnsafeUrlError for
    blocked URLs and ValueError for protocol/redirect failures.
    """
    if not allowed_hosts and not host_suffixes:
        raise ValueError("open_pinned_stream requires allowed_hosts or host_suffixes")
    timeouts = {"connect": min(10.0, timeout), "read": timeout, "write": 10.0, "pool": 10.0}
    current = assert_public_http_url(url)
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = (parts.hostname or "").rstrip(".").lower()
        if not _host_allowed(host, allowed_hosts, host_suffixes):
            raise UnsafeUrlError(f"host {host!r} is not an allowed stream host")
        ips = resolve_public_ips(host)
        if not ips:
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            port = 443 if parts.scheme == "https" else 80
        if (parts.scheme == "https" and port != 443) or (
            parts.scheme == "http" and port != 80
        ):
            host_header = f"{host}:{port}"
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            req = httpcore.Request(
                "GET",
                current,
                headers=[
                    (b"host", host_header.encode("utf-8")),
                    (b"accept", b"*/*"),
                    *request_headers,
                ],
                extensions={"timeout": timeouts},
            )
            resp = pool.handle_request(req)
        except BaseException:
            pool.close()
            raise
        if resp.status in _REDIRECTS:
            location = _header(resp.headers, "location")
            # Drain nothing: the redirect body is discarded, so close the
            # response before the pool that owns its connection.
            resp.close()
            pool.close()
            if not location:
                raise ValueError("redirect without location")
            # Re-validated AND re-pinned: a redirect is exactly how an
            # allowlisted host would be used to reach something else.
            current = assert_public_http_url(urljoin(current, location))
            continue
        return PinnedStream(pool, resp)
    raise ValueError("too many redirects")


def fetch_pinned_status(url: str, *, timeout: float = 10.0) -> int:
    """Check that a user-supplied URL is publicly reachable.

    Validates scheme/host (SSRF guard), pins DNS, then connects. Returns the
    final HTTP status code. Does NOT read the body and does NOT restrict
    content-type — suitable for image/media URLs that are not crawlable text.

    Each redirect hop is re-validated and re-pinned. Max 3 hops.
    Raises UnsafeUrlError for blocked URLs; httpcore/ValueError for transport
    or protocol failures.
    """
    timeouts = {"connect": min(5.0, timeout), "read": timeout, "write": 5.0, "pool": 5.0}
    current = assert_public_http_url(url)
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = (parts.hostname or "").rstrip(".")
        ips = resolve_public_ips(host)
        if not ips:
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            port = 443 if parts.scheme == "https" else 80
        if (parts.scheme == "https" and port != 443) or (parts.scheme == "http" and port != 80):
            host_header = f"{host}:{port}"
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            req = httpcore.Request(
                "HEAD",
                current,
                headers=[
                    (b"user-agent", b"SayvorsBot/1.0"),
                    (b"host", host_header.encode("utf-8")),
                    (b"accept", b"*/*"),
                ],
                extensions={"timeout": timeouts},
            )
            resp = pool.handle_request(req)
            if resp.status in _REDIRECTS:
                location = None
                for name, value in resp.headers:
                    if name.decode("latin-1").lower() == "location":
                        location = value.decode("latin-1")
                        break
                if not location:
                    raise ValueError("redirect without location")
                current = assert_public_http_url(urljoin(current, location))
                continue
            return resp.status
        finally:
            pool.close()
    raise ValueError("too many redirects")


def fetch_pinned_final_url(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    timeout: float = 10.0,
) -> str:
    """Return the final URL after a short redirect chain, host-restricted.

    This exists for share links (Google Maps' ``maps.app.goo.gl``) whose
    coordinates are not in the link itself. It uses the same SSRF validation
    and DNS pinning as ``fetch_pinned_status``, but every hop must also be in
    ``allowed_hosts``. That allowlist is what stops an attacker from using a
    public short-link host as an open redirect into their own server.

    HEAD only; no body is read; at most ``MAX_REDIRECT_HOPS`` redirects.
    """
    if not allowed_hosts:
        raise ValueError("allowed_hosts must not be empty")

    def host_of(candidate: str) -> str:
        return (urlparse(candidate).hostname or "").strip().rstrip(".").lower()

    def validate(candidate: str) -> str:
        cleaned = assert_public_http_url(candidate)
        parts = urlparse(cleaned)
        host = host_of(cleaned)
        if host not in allowed_hosts:
            raise UnsafeUrlError(f"host {host!r} is not an allowed maps host")
        try:
            port = parts.port
        except ValueError as exc:
            raise UnsafeUrlError("invalid URL port") from exc
        if parts.scheme == "https" and port not in (None, 443):
            raise UnsafeUrlError("non-standard https port")
        if parts.scheme == "http" and port not in (None, 80):
            raise UnsafeUrlError("non-standard http port")
        return cleaned

    timeouts = {"connect": min(5.0, timeout), "read": timeout, "write": 5.0, "pool": 5.0}
    current = validate(url)
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = host_of(current)
        ips = resolve_public_ips(host)
        if not ips:
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if (parts.scheme == "https" and port != 443) or (parts.scheme == "http" and port != 80):
            host_header = f"{host}:{port}"
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            req = httpcore.Request(
                "HEAD",
                current,
                headers=[
                    (b"user-agent", b"SayvorsBot/1.0"),
                    (b"host", host_header.encode("utf-8")),
                    (b"accept", b"*/*"),
                ],
                extensions={"timeout": timeouts},
            )
            resp = pool.handle_request(req)
            if resp.status in _REDIRECTS:
                location = None
                for name, value in resp.headers:
                    if name.decode("latin-1").lower() == "location":
                        location = value.decode("latin-1")
                        break
                if not location:
                    raise ValueError("redirect without location")
                current = validate(urljoin(current, location))
                continue
            if resp.status >= 400:
                raise ValueError(f"fetch failed with status {resp.status}")
            return current
        finally:
            pool.close()
    raise ValueError("too many redirects")


def _read_text(resp: httpcore.Response) -> str:
    ctype = ""
    length = None
    for name, value in resp.headers:
        key = name.decode("latin-1").lower()
        if key == "content-type":
            ctype = value.decode("latin-1").split(";")[0].strip().lower()
        elif key == "content-length" and value.decode("latin-1").strip().isdigit():
            length = int(value.decode("latin-1").strip())
    if ctype and ctype not in _CRAWLABLE_TYPES:
        raise ValueError(f"not a crawlable page (content-type: {ctype or 'unknown'})")
    if length is not None and length > MAX_FETCH_BYTES:
        raise ValueError("page exceeds size limit")
    # Stream with our own cap: Content-Length may lie or be absent.
    body = bytearray()
    for chunk in resp.stream:
        body += chunk
        if len(body) > MAX_FETCH_BYTES:
            raise ValueError("page exceeds size limit")
    return bytes(body).decode("utf-8", errors="ignore")


def _proxy_configured() -> bool:
    import os

    return bool(
        os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
        or os.getenv("HTTP_PROXY") or os.getenv("http_proxy")
    )


def _fetch_trusted_via_proxy(
    url: str,
    headers: list[tuple[bytes, bytes]],
    timeout: float,
    max_bytes: int,
) -> tuple[bytes, str]:
    """Fetch a Google-owned CDN image through the configured egress proxy.

    Each hop is still validated by ``assert_public_http_url`` in the caller;
    DNS pinning is bypassed only because the host is Google's own CDN and the
    proxy (not this process) resolves and dials it.
    """
    import httpx

    request_headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in headers}
    with httpx.Client(trust_env=True, follow_redirects=False, timeout=timeout) as client:
        resp = client.get(url, headers=request_headers)
        if resp.status_code in _REDIRECTS:
            location = resp.headers.get("location")
            if not location:
                raise ValueError("redirect without location")
            raise _ProxyRedirect(urljoin(url, location))
        if resp.status_code >= 400:
            raise ValueError(f"fetch failed with status {resp.status_code}")
        content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        declared = resp.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > max_bytes:
            raise ValueError("response exceeds size limit")
        body = bytearray()
        for chunk in resp.iter_bytes():
            body += chunk
            if len(body) > max_bytes:
                raise ValueError("response exceeds size limit")
        return bytes(body), content_type


class _ProxyRedirect(Exception):
    """Internal signal carrying the next validated redirect hop."""

    def __init__(self, location: str):
        super().__init__(location)
        self.location = location


def _fetch_pinned_body(
    url: str,
    *,
    timeout: float,
    user_agent: str,
    max_bytes: int,
    extra_headers: dict[str, str] | None = None,
) -> tuple[bytes, str]:
    """Shared GET implementation for the pinned byte/media fetchers.

    Returns ``(body, content_type)``. Validates and re-pins every redirect
    hop, rejects non-2xx responses, and streams with a hard byte cap so
    neither a lying Content-Length nor an endless body can exhaust memory.
    """
    timeouts = {
        "connect": min(10.0, timeout),
        "read": timeout,
        "write": 10.0,
        "pool": 10.0,
    }
    current = assert_public_http_url(url)
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = (parts.hostname or "").rstrip(".")
        ips = resolve_public_ips(host)
        if not ips:
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            port = 443 if parts.scheme == "https" else 80
        if (parts.scheme == "https" and port != 443) or (
            parts.scheme == "http" and port != 80
        ):
            host_header = f"{host}:{port}"
        req_headers = [
            (b"user-agent", user_agent.encode("utf-8")),
            (b"host", host_header.encode("utf-8")),
            (b"accept", b"*/*"),
        ]
        req_headers.extend(_validated_header_pairs(extra_headers))
        if is_trusted_google_media_host(host) and _proxy_configured():
            try:
                return _fetch_trusted_via_proxy(
                    current, req_headers, timeout, max_bytes
                )
            except _ProxyRedirect as redirect:
                current = assert_public_http_url(redirect.location)
                continue
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            req = httpcore.Request(
                "GET",
                current,
                headers=req_headers,
                extensions={"timeout": timeouts},
            )
            resp = pool.handle_request(req)
            if resp.status in _REDIRECTS:
                location = None
                for name, value in resp.headers:
                    if name.decode("latin-1").lower() == "location":
                        location = value.decode("latin-1")
                        break
                if not location:
                    raise ValueError("redirect without location")
                current = assert_public_http_url(urljoin(current, location))
                continue
            if resp.status >= 400:
                raise ValueError(f"fetch failed with status {resp.status}")
            content_type = ""
            declared_length = None
            for name, value in resp.headers:
                key = name.decode("latin-1").lower()
                if key == "content-type":
                    content_type = value.decode("latin-1").split(";")[0].strip().lower()
                elif key == "content-length":
                    raw = value.decode("latin-1").strip()
                    if raw.isdigit():
                        declared_length = int(raw)
            if declared_length is not None and declared_length > max_bytes:
                raise ValueError("response exceeds size limit")
            body = bytearray()
            for chunk in resp.stream:
                body += chunk
                if len(body) > max_bytes:
                    raise ValueError("response exceeds size limit")
            return bytes(body), content_type
        finally:
            pool.close()
    raise ValueError("too many redirects")


def fetch_pinned_bytes(url: str, *, timeout: float = 20.0, user_agent: str = "SayvorsBot/1.0",
                       max_bytes: int = 8 * 1024 * 1024) -> bytes:
    """GET a user-supplied URL with SSRF validation + DNS pinning, returning raw bytes.

    Same security guarantees as fetch_pinned (DNS pinning, per-hop redirect
    validation, SSRF guard) but returns raw bytes instead of decoded text.
    Suitable for image/media downloads. Raises UnsafeUrlError (ValueError) for
    blocked URLs, ValueError for oversize/too-many-redirects, and httpcore
    exceptions for transport failures.
    """
    body, _ = _fetch_pinned_body(
        url, timeout=timeout, user_agent=user_agent, max_bytes=max_bytes
    )
    return body


def fetch_pinned_media(url: str, *, timeout: float = 20.0, user_agent: str = "SayvorsBot/1.0",
                       max_bytes: int = 8 * 1024 * 1024,
                       headers: dict[str, str] | None = None) -> tuple[bytes, str]:
    """GET media with the same SSRF and DNS-pinning guarantees as fetch_pinned_bytes.

    Returns ``(body, content_type)``. The content type is the origin's declared
    type, lowercased with parameters stripped; callers must still check it
    against the media kind they intend to send.
    """
    return _fetch_pinned_body(
        url,
        timeout=timeout,
        user_agent=user_agent,
        max_bytes=max_bytes,
        extra_headers=headers,
    )


def fetch_pinned_evidence(
    url: str,
    *,
    timeout: float = 20.0,
    user_agent: str = "SayvorsBot/1.0",
    max_bytes: int = 8 * 1024 * 1024,
    headers: dict[str, str] | None = None,
) -> PinnedFetchResult:
    """GET a URL with SSRF validation + DNS pinning, returning evidence.

    Same security guarantees as ``fetch_pinned_bytes`` (resolve once, dial the
    resolved public IP, re-validate + re-pin every redirect hop, byte cap) but
    also returns the final URL, redirect chain, HTTP status, content type and
    a small curated subset of response headers. Raises ``UnsafeUrlError`` for
    blocked URLs, ``ValueError`` for non-2xx/oversize/too-many-redirects, and
    httpcore exceptions for transport failures.
    """
    timeouts = {
        "connect": min(10.0, timeout),
        "read": timeout,
        "write": 10.0,
        "pool": 10.0,
    }
    current = assert_public_http_url(url)
    redirect_chain: list[str] = [current]
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = (parts.hostname or "").rstrip(".")
        ips = resolve_public_ips(host)
        if not ips:
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            port = 443 if parts.scheme == "https" else 80
        if (parts.scheme == "https" and port != 443) or (
            parts.scheme == "http" and port != 80
        ):
            host_header = f"{host}:{port}"
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            req_headers = [
                (b"user-agent", user_agent.encode("utf-8")),
                (b"host", host_header.encode("utf-8")),
                (
                    b"accept",
                    b"text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                ),
            ]
            req_headers.extend(_validated_header_pairs(headers))
            req = httpcore.Request(
                "GET",
                current,
                headers=req_headers,
                extensions={"timeout": timeouts},
            )
            resp = pool.handle_request(req)
            if resp.status in _REDIRECTS:
                location = _header(resp.headers, "location")
                if not location:
                    raise ValueError("redirect without location")
                current = assert_public_http_url(urljoin(current, location))
                redirect_chain.append(current)
                continue
            if resp.status >= 400:
                raise ValueError(f"fetch failed with status {resp.status}")
            response_headers: dict[str, str] = {}
            for name, value in resp.headers:
                key = name.decode("latin-1").lower()
                if key in _EVIDENCE_HEADER_NAMES:
                    response_headers[key] = value.decode("latin-1").strip()
            content_type = response_headers.get("content-type", "").split(";", 1)[
                0
            ].strip().lower()
            declared = response_headers.get("content-length", "").strip()
            if declared.isdigit() and int(declared) > max_bytes:
                raise ValueError("response exceeds size limit")
            body = bytearray()
            for chunk in resp.stream:
                body += chunk
                if len(body) > max_bytes:
                    raise ValueError("response exceeds size limit")
            return PinnedFetchResult(
                status=resp.status,
                headers=response_headers,
                body=bytes(body),
                content_type=content_type,
                final_url=current,
                redirect_chain=redirect_chain,
            )
        finally:
            pool.close()
    raise ValueError("too many redirects")


def fetch_pinned_conditional(
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    timeout: float = 20.0,
    user_agent: str = "SayvorsBot/1.0",
    max_bytes: int = 5 * 1024 * 1024,
) -> tuple[int, dict[str, str], bytes]:
    """Conditional GET for the crawler: 304-aware, header-capturing.

    Same SSRF + DNS-pinning guarantees as ``fetch_pinned`` (per-hop redirect
    validation, public-IP dial). Adds:

    - ``If-None-Match`` / ``If-Modified-Since`` from the caller's stored
      validators, so an unchanged page answers 304 and we skip the body.
    - The final response's headers (lowercased names) so ETag /
      Last-Modified can be persisted for the next check.

    Returns ``(status, headers, body)``. For 304 the body is empty and the
    headers carry the server's validators. Raises ``UnsafeUrlError`` for
    blocked URLs, ``ValueError`` for oversize/non-reachable/too-many-
    redirects, and httpcore exceptions for transport failures.
    """
    timeouts = {"connect": min(10.0, timeout), "read": timeout, "write": 10.0, "pool": 10.0}
    current = assert_public_http_url(url)
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = (parts.hostname or "").rstrip(".")
        ips = resolve_public_ips(host)
        if not ips:
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            port = 443 if parts.scheme == "https" else 80
        if (parts.scheme == "https" and port != 443) or (parts.scheme == "http" and port != 80):
            host_header = f"{host}:{port}"
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            headers: list[tuple[bytes, bytes]] = [
                (b"user-agent", user_agent.encode("utf-8")),
                (b"host", host_header.encode("utf-8")),
                (b"accept", b"text/html,application/xhtml+xml"),
            ]
            if etag:
                headers.append((b"if-none-match", etag.encode("utf-8")))
            if last_modified:
                headers.append((b"if-modified-since", last_modified.encode("utf-8")))
            req = httpcore.Request("GET", current, headers=headers, extensions={"timeout": timeouts})
            resp = pool.handle_request(req)
            if resp.status in _REDIRECTS:
                location = None
                for name, value in resp.headers:
                    if name.decode("latin-1").lower() == "location":
                        location = value.decode("latin-1")
                        break
                if not location:
                    raise ValueError("redirect without location")
                current = assert_public_http_url(urljoin(current, location))
                continue
            if resp.status >= 400:
                raise ValueError(f"fetch failed with status {resp.status}")
            resp_headers: dict[str, str] = {}
            for name, value in resp.headers:
                key = name.decode("latin-1").lower()
                if key in {"etag", "last-modified", "content-type", "content-length", "retry-after"}:
                    resp_headers[key] = value.decode("latin-1").strip()
            if resp.status == 304:
                return 304, resp_headers, b""
            declared_length = resp_headers.get("content-length", "")
            if declared_length.isdigit() and int(declared_length) > max_bytes:
                raise ValueError("response exceeds size limit")
            body = bytearray()
            for chunk in resp.stream:
                body += chunk
                if len(body) > max_bytes:
                    raise ValueError("response exceeds size limit")
            return resp.status, resp_headers, bytes(body)
        finally:
            pool.close()
    raise ValueError("too many redirects")


def fetch_pinned(url: str, *, timeout: float = 20.0, user_agent: str = "SayvorsBot/1.0") -> str:
    """GET a user-supplied URL with SSRF validation + DNS pinning.

    Returns decoded text. Raises UnsafeUrlError (ValueError) for blocked
    URLs, ValueError for oversize/non-HTML/too-many-redirects, and
    httpcore exceptions for transport failures.
    """
    timeouts = {"connect": min(10.0, timeout), "read": timeout, "write": 10.0, "pool": 10.0}
    current = assert_public_http_url(url)
    for _ in range(MAX_REDIRECT_HOPS + 1):
        parts = urlparse(current)
        host = (parts.hostname or "").rstrip(".")
        ips = resolve_public_ips(host)
        if not ips:
            # Re-check every hop: DNS may have flipped since validation.
            raise UnsafeUrlError(f"host {host!r} resolves to no public IP")
        host_header = host
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            port = 443 if parts.scheme == "https" else 80
        if (parts.scheme == "https" and port != 443) or (parts.scheme == "http" and port != 80):
            host_header = f"{host}:{port}"
        pool = httpcore.ConnectionPool(
            network_backend=_PinnedBackend(ips[0]),
        )
        try:
            req = httpcore.Request(
                "GET",
                current,
                headers=[
                    (b"user-agent", user_agent.encode("utf-8")),
                    (b"host", host_header.encode("utf-8")),
                    (b"accept", b"text/html,application/xhtml+xml"),
                ],
                extensions={"timeout": timeouts},
            )
            resp = pool.handle_request(req)
            if resp.status in _REDIRECTS:
                location = None
                for name, value in resp.headers:
                    if name.decode("latin-1").lower() == "location":
                        location = value.decode("latin-1")
                        break
                if not location:
                    raise ValueError("redirect without location")
                current = assert_public_http_url(urljoin(current, location))
                continue
            if resp.status >= 400:
                raise ValueError(f"fetch failed with status {resp.status}")
            return _read_text(resp)
        finally:
            pool.close()
    raise ValueError("too many redirects")
