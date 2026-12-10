"""OAuth binding cookies span web/API subdomains only where configured.

The connect starts on the web origin (the SPA proxies the API) while the
provider redirects the browser to the API origin. Host-only cookies made that
callback fail with "browser binding mismatch" on the tunnel; COOKIE_DOMAIN is
the parent both subdomains share. On localhost the cookie must stay host-only
(a .sayvors.com cookie would be rejected by the browser).
"""
from fastapi import Response
from starlette.requests import Request

from app.config import settings
from app.modules.channels import oauth_binding


def _request(host: str) -> Request:
    return Request({
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"host", host.encode())],
    })


def test_domain_is_shared_on_configured_subdomains_only(monkeypatch):
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", ".sayvors.com")

    assert oauth_binding._cookie_domain(_request("dev-web.sayvors.com")) == ".sayvors.com"
    assert oauth_binding._cookie_domain(_request("dev-api.sayvors.com")) == ".sayvors.com"
    assert oauth_binding._cookie_domain(_request("sayvors.com")) == ".sayvors.com"
    # Localhost and foreign hosts never get the parent-domain cookie.
    assert oauth_binding._cookie_domain(_request("localhost:3000")) is None
    assert oauth_binding._cookie_domain(_request("evil.com")) is None
    assert oauth_binding._cookie_domain(None) is None


def test_the_browser_origin_wins_over_the_proxied_host(monkeypatch):
    """The Next rewrite forwards Host=localhost, but Origin names the page."""
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", ".sayvors.com")
    proxied = Request({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/meta/facebook/connect",
        "headers": [
            (b"host", b"localhost:8000"),
            (b"origin", b"https://dev-web.sayvors.com"),
        ],
    })

    assert oauth_binding._cookie_domain(proxied) == ".sayvors.com"

    local = Request({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/meta/facebook/connect",
        "headers": [
            (b"host", b"localhost:8000"),
            (b"origin", b"http://localhost:3000"),
        ],
    })
    assert oauth_binding._cookie_domain(local) is None


def test_set_and_clear_cookie_use_the_same_domain(monkeypatch):
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", ".sayvors.com")
    request = _request("dev-web.sayvors.com")

    response = Response()
    oauth_binding.set_binding_cookie(response, "meta", "nonce-1", request)
    assert "Domain=.sayvors.com" in response.headers["set-cookie"]

    cleared = Response()
    oauth_binding.clear_binding_cookie(cleared, "meta", request)
    # A deletion without the original domain leaves the cookie behind.
    assert "Domain=.sayvors.com" in cleared.headers["set-cookie"]


def test_localhost_stays_host_only(monkeypatch):
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", ".sayvors.com")

    response = Response()
    oauth_binding.set_binding_cookie(response, "meta", "nonce-1", _request("localhost:3000"))

    assert "Domain=" not in response.headers["set-cookie"]
