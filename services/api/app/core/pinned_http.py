"""DNS-rebinding-proof fetching for user-supplied URLs.

Threat: validation resolves example.com -> public 1.2.3.4, but the fetch
re-resolves and the attacker's DNS now answers 127.0.0.1 (TOCTOU). Fix:
resolve ONCE via resolve_public_ips(), then dial exactly that IP while
keeping the original hostname for the Host header, TLS SNI and cert
verification (all derived from the request URL by httpcore, untouched).

Each redirect hop is re-validated AND re-pinned, so cross-host redirects
can't smuggle a private target through a public start URL either.
"""
from urllib.parse import urljoin, urlparse

import httpcore

from .http import (
    MAX_FETCH_BYTES,
    MAX_REDIRECT_HOPS,
    UnsafeUrlError,
    assert_public_http_url,
    resolve_public_ips,
)

_REDIRECTS = {301, 302, 303, 307, 308}
_CRAWLABLE_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
_TIMEOUTS = {"connect": 10.0, "read": 20.0, "write": 10.0, "pool": 10.0}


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


def _fetch_pinned_body(
    url: str,
    *,
    timeout: float,
    user_agent: str,
    max_bytes: int,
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
        pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(ips[0]))
        try:
            req = httpcore.Request(
                "GET",
                current,
                headers=[
                    (b"user-agent", user_agent.encode("utf-8")),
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
                       max_bytes: int = 8 * 1024 * 1024) -> tuple[bytes, str]:
    """GET media with the same SSRF and DNS-pinning guarantees as fetch_pinned_bytes.

    Returns ``(body, content_type)``. The content type is the origin's declared
    type, lowercased with parameters stripped; callers must still check it
    against the media kind they intend to send.
    """
    return _fetch_pinned_body(
        url, timeout=timeout, user_agent=user_agent, max_bytes=max_bytes
    )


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
