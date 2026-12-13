"""Facebook video proxy: mint a signed URL, then stream it back.

Facebook's CDN refuses cross-origin playback, so the in-app player has to ask
this API for a short-lived capability URL. These tests pin the properties that
make that safe to expose without a session on the streaming route: only Meta
hosts may be proxied, the signature is bound to one exact URL, it expires, and
the fetch itself goes through the DNS-pinned guard rather than raw httpx.
"""
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.core import pinned_http
from app.modules.channels.meta import router as meta_mod

CDN_URL = "https://scontent.fruh6-1.fna.fbcdn.net/o1/v/t2/fvideo.mp4?_nc_cat=1"


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    """Stub only the resolver.

    `assert_public_http_url` proves the host resolves to public IPs, which
    would need real DNS in CI. The Meta host allowlist — the half these tests
    care about — is pure string matching and stays real.
    """
    monkeypatch.setattr(meta_mod, "assert_public_http_url", lambda url: url)


class _FakeStream:
    """Stand-in for core.pinned_http.PinnedStream."""

    def __init__(self, status=200, headers=(), body=b""):
        self.status = status
        self.headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers]
        self._body = body
        self.closed = False

    def iter_bytes(self):
        for i in range(0, len(self._body), 4):
            yield self._body[i : i + 4]

    def close(self):
        self.closed = True


@pytest.fixture
def stream(monkeypatch):
    """Replace the pinned fetch with a recorder the tests drive."""
    state = SimpleNamespace(calls=[], response=_FakeStream(), error=None)

    def fake_open(url, *, request_headers=(), allowed_hosts=frozenset(),
                  host_suffixes=(), timeout=30.0):
        state.calls.append(
            {
                "url": url,
                "request_headers": dict(request_headers),
                "host_suffixes": tuple(host_suffixes),
                "allowed_hosts": tuple(allowed_hosts),
            }
        )
        if state.error is not None:
            raise state.error
        return state.response

    monkeypatch.setattr(meta_mod, "open_pinned_stream", fake_open)
    return state


def _mint(client, url=CDN_URL):
    res = client.get("/api/v1/meta/facebook/video-url", params={"url": url})
    assert res.status_code == 200, res.text
    return res.json()


def _stream_query(client):
    return parse_qs(urlparse(_mint(client)["url"]).query)


def _get(client, query, **headers):
    return client.get(
        "/api/v1/meta/facebook/video",
        params={"url": query["url"][0], "exp": query["exp"][0], "sig": query["sig"][0]},
        headers=headers,
    )


def test_mint_returns_signed_url_that_streams_with_range_intact(client, stream):
    minted = _mint(client)
    path = minted["url"]

    assert path.startswith("/api/v1/meta/facebook/video?")
    query = parse_qs(urlparse(path).query)
    assert query["url"] == [CDN_URL]
    assert int(query["exp"][0]) > int(time.time())
    assert len(query["sig"][0]) == 64

    stream.response = _FakeStream(
        status=206,
        headers=[
            ("content-type", "video/mp4"),
            ("content-range", "bytes 0-9/100"),
            ("accept-ranges", "bytes"),
        ],
        body=b"0123456789",
    )

    res = client.get(path, headers={"Range": "bytes=0-9"})

    assert res.status_code == 206
    assert res.content == b"0123456789"
    assert res.headers["content-range"] == "bytes 0-9/100"
    assert res.headers["accept-ranges"] == "bytes"
    assert res.headers["content-type"].startswith("video/mp4")

    sent = stream.calls[-1]
    assert sent["url"] == CDN_URL
    assert sent["request_headers"][b"range"] == b"bytes=0-9"
    # Or a compressed body would arrive with no content-encoding declared.
    assert sent["request_headers"][b"accept-encoding"] == b"identity"
    # The fetch is host-restricted and DNS-pinned, never raw httpx.
    assert sent["host_suffixes"] == meta_mod._VIDEO_HOST_SUFFIXES
    assert sent["allowed_hosts"] == ()


def test_stream_closes_the_pinned_connection_after_the_body(client, stream):
    stream.response = _FakeStream(body=b"abcdef")

    res = client.get(_mint(client)["url"])

    assert res.status_code == 200
    assert res.content == b"abcdef"
    assert stream.response.closed is True


def test_mint_rejects_a_host_that_is_not_meta(client):
    res = client.get(
        "/api/v1/meta/facebook/video-url",
        params={"url": "https://evil.example.com/video.mp4"},
    )

    assert res.status_code == 400


def test_stream_rejects_a_host_that_is_not_meta_even_with_a_valid_shape(client, stream):
    """The allowlist runs before the signature: no signing oracle, no relay."""
    res = client.get(
        "/api/v1/meta/facebook/video",
        params={"url": "https://evil.example.com/v.mp4", "exp": 4102444800, "sig": "0" * 64},
    )

    assert res.status_code == 400
    assert stream.calls == []


def test_stream_rejects_a_tampered_signature(client, stream):
    query = _stream_query(client)
    query["sig"][0] = "f" * 64

    res = _get(client, query)

    assert res.status_code == 403
    assert stream.calls == []


def test_stream_rejects_a_url_swapped_after_minting(client, stream):
    """The signature covers the target, so a minted link is not a proxy for
    whatever else the holder decides to point it at."""
    query = _stream_query(client)
    query["url"][0] = "https://scontent.fruh6-1.fna.fbcdn.net/o1/v/other.mp4"

    res = _get(client, query)

    assert res.status_code == 403
    assert stream.calls == []


def test_stream_rejects_an_expired_capability(client, stream):
    expired = int(time.time()) - 1
    sig = meta_mod._sign_video_url(CDN_URL, expired)

    res = client.get(
        "/api/v1/meta/facebook/video",
        params={"url": CDN_URL, "exp": expired, "sig": sig},
    )

    assert res.status_code == 403
    assert stream.calls == []


def test_stream_rejects_a_signature_that_is_not_ascii(client, stream):
    """compare_digest raises on non-ASCII str — that must still be a 403,
    not a 502 that blames Facebook for the caller's malformed link."""
    query = _stream_query(client)

    res = client.get(
        "/api/v1/meta/facebook/video",
        params={"url": query["url"][0], "exp": query["exp"][0], "sig": "café"},
    )

    assert res.status_code == 403
    assert stream.calls == []


def test_stream_refuses_a_file_larger_than_the_egress_cap(client, stream):
    query = _stream_query(client)
    stream.response = _FakeStream(
        status=200,
        headers=[("content-type", "video/mp4"), ("content-length", str(600 * 1024 * 1024))],
        body=b"x",
    )

    res = _get(client, query)

    assert res.status_code == 413
    # Refused before a single byte of video was relayed: the body is the
    # JSON error, not the file.
    assert res.headers["content-type"].startswith("application/json")
    assert stream.response.closed is True


def test_stream_maps_a_rejected_redirect_to_a_502(client, stream):
    """A redirect landing off the Meta allowlist is upstream's fault: the
    caller gets a generic failure, never the URL that was refused."""
    query = _stream_query(client)
    stream.error = pinned_http.UnsafeUrlError("host '169.254.169.254' is not an allowed stream host")

    res = _get(client, query)

    assert res.status_code == 502
    assert "169.254.169.254" not in res.text


def test_stream_maps_a_transport_failure_to_a_502(client, stream):
    query = _stream_query(client)
    stream.error = OSError("connection reset")

    res = _get(client, query)

    assert res.status_code == 502
    assert "connection reset" not in res.text


def test_stream_refuses_a_non_2xx_upstream_status(client, stream):
    query = _stream_query(client)
    stream.response = _FakeStream(status=403, headers=[("content-type", "text/plain")])

    res = _get(client, query)

    assert res.status_code == 502
    assert stream.response.closed is True


def test_pinned_stream_requires_a_host_restriction():
    """Without one, the streaming primitive is an open relay to anywhere
    that resolves publicly — exactly what the guard exists to prevent."""
    with pytest.raises(ValueError):
        pinned_http.open_pinned_stream("https://example.com/v.mp4")


def test_host_suffix_matching_is_dot_anchored():
    allowed = pinned_http._host_allowed

    assert allowed("scontent.fna.fbcdn.net", frozenset(), (".fbcdn.net",))
    # "notfbcdn.net" ends with the same characters but has no dot boundary.
    assert not allowed("notfbcdn.net", frozenset(), (".fbcdn.net",))
    assert allowed("maps.app.goo.gl", frozenset({"maps.app.goo.gl"}), ())
    assert not allowed("evil.com", frozenset(), ())
