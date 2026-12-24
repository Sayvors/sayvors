"""MCP OAuth 2.1 account linking: discovery, DCR, PKCE flow, tokens, revoke."""
import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import settings
from app.modules.mcp_server import auth
from app.modules.mcp_server.auth import McpAuthMiddleware

pytestmark = pytest.mark.asyncio


def _base() -> str:
    return settings.PUBLIC_API_URL.rstrip("/")


def _pkce() -> tuple[str, str]:
    verifier = "v" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


def _use_csrf(client) -> None:
    client.cookies.set("csrf_token", "test")
    client.headers["x-csrf-token"] = "test"


def _no_csrf(client) -> None:
    client.headers.pop("x-csrf-token", None)
    client.cookies.clear()


async def _use_test_sessions(monkeypatch, db):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)


def _register(client, **overrides):
    payload = {
        "client_name": "Muse",
        "redirect_uris": ["http://localhost:9999/callback"],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }
    payload.update(overrides)
    return client.post("/api/v1/mcp/oauth/register", json=payload)


def _authorize_params(client_id: str, challenge: str) -> dict:
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": "http://localhost:9999/callback",
        "state": "state-123",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "sayvors:read",
        "resource": f"{_base()}/api/v1/mcp",
    }


async def test_oauth_discovery_and_docs_are_public(client):
    base = _base()
    r = client.get("/.well-known/oauth-protected-resource")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "resource": f"{base}/api/v1/mcp",
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [
            "sayvors:read",
            "sayvors:draft",
            "sayvors:write",
            "sayvors:publish",
        ],
        "resource_documentation": f"{base}/api/v1/mcp/docs",
    }
    r = client.get("/.well-known/oauth-protected-resource/api/v1/mcp")
    assert r.status_code == 200
    assert r.json()["resource"] == f"{base}/api/v1/mcp"

    r = client.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["issuer"] == base
    assert meta["authorization_endpoint"] == f"{base}/api/v1/mcp/oauth/authorize"
    assert meta["token_endpoint"] == f"{base}/api/v1/mcp/oauth/token"
    assert meta["registration_endpoint"] == f"{base}/api/v1/mcp/oauth/register"
    assert meta["revocation_endpoint"] == f"{base}/api/v1/mcp/oauth/revoke"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert meta["scopes_supported"] == [
        "sayvors:read",
        "sayvors:draft",
        "sayvors:write",
        "sayvors:publish",
    ]
    assert meta["authorization_response_iss_parameter_supported"] is True

    r = client.get("/api/v1/mcp/docs")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert f"{base}/api/v1/mcp" in r.text
    assert "sayvors_business_overview" in r.text
    assert "sayvors_request_hours_update" in r.text
    assert "sayvors_request_location_details_update" in r.text
    assert "sayvors_list_services" in r.text
    assert "sayvors_request_services_update" in r.text
    assert "sayvors_guard_status" in r.text
    assert "sayvors_list_guard_changes" in r.text
    assert "sayvors_check_guard_now" in r.text
    assert "sayvors_acknowledge_guard_changes" in r.text
    assert "sayvors_request_guard_restore" in r.text
    assert "sayvors_guard_brand_status" in r.text
    assert "sayvors_guard_brand_alerts" in r.text
    assert "sayvors_guard_alert_report_guide" in r.text
    assert "sayvors_run_guard_brand_scan" in r.text
    assert "sayvors_update_guard_alert_status" in r.text
    assert "sayvors_update_guard_brand_profile" in r.text
    assert "sayvors_add_guard_brand_keyword" in r.text
    assert "sayvors_google_profile" in r.text
    assert "sayvors_google_attributes" in r.text
    assert "sayvors_google_pending_edits" in r.text
    assert "sayvors_list_google_media" in r.text
    assert "sayvors_google_service_items" in r.text
    assert "sayvors_competitor_report" in r.text
    assert "sayvors_list_competitor_changes" in r.text
    assert "sayvors_list_google_posts_live" in r.text
    assert "sayvors_google_performance_live" in r.text
    assert "sayvors_request_google_media_add" in r.text
    assert "sayvors_request_google_media_delete" in r.text
    assert "sayvors_request_google_post_update" in r.text
    assert "sayvors_request_google_post_delete" in r.text
    assert "sayvors_request_competitor_refresh" in r.text
    assert "sayvors_request_review_reply_edit" in r.text
    assert "sayvors_request_review_reply_delete" in r.text
    assert "sayvors_request_batch_review_replies" in r.text
    assert "sayvors_list_google_action_links" in r.text
    assert "sayvors_list_google_action_types" in r.text
    assert "sayvors_request_google_action_link_create" in r.text
    assert "sayvors_request_google_action_link_update" in r.text
    assert "sayvors_request_google_action_link_delete" in r.text
    assert "sayvors_request_google_open_override" in r.text


async def test_401_advertises_oauth_resource_metadata(client):
    r = client.post(
        "/api/v1/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert r.status_code == 401
    www = r.headers["www-authenticate"]
    assert www.startswith("Bearer ")
    assert f'resource_metadata="{_base()}/.well-known/oauth-protected-resource/api/v1/mcp"' in www


async def test_dcr_validates_redirect_uris_and_issues_clients(client):
    _no_csrf(client)
    for bad in (
        "http://evil.example/cb",
        "https://client.example/cb#frag",
        "javascript:alert(1)",
    ):
        r = client.post(
            "/api/v1/mcp/oauth/register",
            json={"client_name": "Bad", "redirect_uris": [bad]},
        )
        assert r.status_code == 400, r.text
        assert r.json()["error"] == "invalid_redirect_uri"

    r = _register(client, redirect_uris=["http://127.0.0.1:4321/cb"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["client_id"].startswith("sv_mcp_")
    assert body["scope"] == "sayvors:read"
    assert "client_secret" not in body

    r = _register(
        client,
        client_name="Confidential",
        token_endpoint_auth_method="client_secret_post",
    )
    assert r.status_code == 201
    secret_body = r.json()
    assert secret_body["client_secret"].startswith("sv_cs_")


async def test_oauth_authorize_validation_and_consent_redirect(client):
    _no_csrf(client)
    reg = _register(client).json()
    cid = reg["client_id"]
    verifier, challenge = _pkce()
    params = _authorize_params(cid, challenge)

    # Unknown client / unregistered redirect is a direct 400, never a redirect.
    bad = dict(params, client_id="nope")
    r = client.get("/api/v1/mcp/oauth/authorize", params=bad, follow_redirects=False)
    assert r.status_code == 400
    bad = dict(params, redirect_uri="https://evil.example/cb")
    r = client.get("/api/v1/mcp/oauth/authorize", params=bad, follow_redirects=False)
    assert r.status_code == 400

    # Valid request redirects to the Sayvors consent page on the web origin.
    r = client.get(
        "/api/v1/mcp/oauth/authorize", params=params, follow_redirects=False
    )
    assert r.status_code == 302, r.text
    loc = urlsplit(r.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == (
        f"{settings.FRONTEND_URL.rstrip('/')}/mcp/authorize"
    )
    qs = parse_qs(loc.query)
    assert qs["client_id"] == [cid]
    assert qs["state"] == ["state-123"]
    assert qs["code_challenge"] == [challenge]

    # Invalid PKCE/scope redirects back with an OAuth error + issuer.
    bad = dict(params, code_challenge_method="plain")
    r = client.get(
        "/api/v1/mcp/oauth/authorize", params=bad, follow_redirects=False
    )
    assert r.status_code == 302
    qs = parse_qs(urlsplit(r.headers["location"]).query)
    assert qs["error"] == ["invalid_request"]
    assert qs["iss"] == [_base()]

    bad = dict(params, scope="sayvors:read write")
    r = client.get(
        "/api/v1/mcp/oauth/authorize", params=bad, follow_redirects=False
    )
    qs = parse_qs(urlsplit(r.headers["location"]).query)
    assert qs["error"] == ["invalid_scope"]


async def test_full_pkce_flow_tokens_refresh_and_revocation(
    client, db, user_id, monkeypatch
):
    await _use_test_sessions(monkeypatch, db)
    _no_csrf(client)
    reg = _register(client).json()
    cid = reg["client_id"]
    verifier, challenge = _pkce()
    params = _authorize_params(cid, challenge)

    # Consent page metadata uses the logged-in user's session.
    _use_csrf(client)
    r = client.get("/api/v1/mcp/oauth/authorize/info", params=params)
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["client_name"] == "Muse"
    assert info["scopes"] == ["sayvors:read"]
    assert info["issuer"] == _base()

    decision = {**params, "decision": "allow"}
    r = client.post("/api/v1/mcp/oauth/authorize/decision", json=decision)
    assert r.status_code == 200, r.text
    redirect = urlsplit(r.json()["redirect_to"])
    assert f"{redirect.scheme}://{redirect.netloc}{redirect.path}" == (
        "http://localhost:9999/callback"
    )
    code_qs = parse_qs(redirect.query)
    code = code_qs["code"][0]
    assert code.startswith("svo_ac_")
    assert code_qs["state"] == ["state-123"]
    assert code_qs["iss"] == [_base()]

    # Token exchange is CSRF-exempt and rejects a wrong verifier first
    # (a failed PKCE check must not consume the code).
    _no_csrf(client)
    token_form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": "http://localhost:9999/callback",
        "client_id": cid,
        "code_verifier": "w" * 64,
    }
    r = client.post("/api/v1/mcp/oauth/token", data=token_form)
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_grant"

    token_form["code_verifier"] = verifier
    r = client.post("/api/v1/mcp/oauth/token", data=token_form)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    tokens = r.json()
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 3600
    assert tokens["scope"] == "sayvors:read"
    access = tokens["access_token"]
    refresh = tokens["refresh_token"]
    assert access.startswith("svo_at_")
    assert refresh.startswith("svo_rt_")

    # The authorization code is single-use.
    r = client.post("/api/v1/mcp/oauth/token", data=token_form)
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"

    identity = await auth.resolve_auth(access)
    assert identity is not None
    assert identity.tenant_id == user_id
    assert identity.scopes == frozenset({"sayvors:read"})
    assert identity.kind == "oauth"
    assert identity.client_id == cid

    # The middleware runs the MCP app with tenant + scopes in context.
    seen: dict = {}

    async def _inner(scope, receive, send):
        seen["tenant"] = auth.current_tenant()
        seen["scopes"] = auth.current_scopes()
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent: list[dict] = []

    async def _send(message):
        sent.append(message)

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    await McpAuthMiddleware(_inner)(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "path": "/api/v1/mcp/",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {access}".encode())],
        },
        _receive,
        _send,
    )
    assert seen == {"tenant": user_id, "scopes": frozenset({"sayvors:read"})}
    assert sent[0]["status"] == 204

    # Refresh rotates the refresh token; the old one is dead.
    r = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": cid,
        },
    )
    assert r.status_code == 200, r.text
    rotated = r.json()
    assert rotated["refresh_token"] != refresh
    access2 = rotated["access_token"]
    assert (await auth.resolve_auth(access2)) is not None
    r = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": cid,
        },
    )
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"

    # Connections API lists the grant and revoking it kills all tokens.
    _use_csrf(client)
    r = client.get("/api/v1/mcp/oauth/connections")
    assert r.status_code == 200, r.text
    conns = r.json()
    assert len(conns) == 1
    assert conns[0]["client_name"] == "Muse"
    assert conns[0]["scopes"] == ["sayvors:read"]
    r = client.delete(f"/api/v1/mcp/oauth/connections/{conns[0]['id']}")
    assert r.status_code == 204
    assert (await auth.resolve_auth(access2)) is None
    assert client.get("/api/v1/mcp/oauth/connections").json() == []


async def test_deny_redirects_with_access_denied(client):
    _no_csrf(client)
    reg = _register(client).json()
    verifier, challenge = _pkce()
    params = _authorize_params(reg["client_id"], challenge)
    _use_csrf(client)
    r = client.post(
        "/api/v1/mcp/oauth/authorize/decision",
        json={**params, "decision": "deny"},
    )
    assert r.status_code == 200
    qs = parse_qs(urlsplit(r.json()["redirect_to"]).query)
    assert qs["error"] == ["access_denied"]
    assert qs["state"] == ["state-123"]


async def test_revoke_endpoint_and_confidential_client_auth(client, db, monkeypatch):
    await _use_test_sessions(monkeypatch, db)
    _no_csrf(client)
    public = _register(client).json()
    verifier, challenge = _pkce()
    params = _authorize_params(public["client_id"], challenge)
    _use_csrf(client)
    code = parse_qs(
        urlsplit(
            client.post(
                "/api/v1/mcp/oauth/authorize/decision",
                json={**params, "decision": "allow"},
            ).json()["redirect_to"]
        ).query
    )["code"][0]
    _no_csrf(client)
    tokens = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://localhost:9999/callback",
            "client_id": public["client_id"],
            "code_verifier": verifier,
        },
    ).json()
    r = client.post(
        "/api/v1/mcp/oauth/revoke",
        data={"token": tokens["access_token"], "client_id": public["client_id"]},
    )
    assert r.status_code == 200
    assert (await auth.resolve_auth(tokens["access_token"])) is None

    confidential = _register(
        client, token_endpoint_auth_method="client_secret_post"
    ).json()
    r = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": "bogus",
            "client_id": confidential["client_id"],
            "client_secret": "wrong",
        },
    )
    assert r.status_code == 401 and r.json()["error"] == "invalid_client"
    r = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": "bogus",
            "client_id": confidential["client_id"],
            "client_secret": confidential["client_secret"],
        },
    )
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


async def test_dcr_accepts_supported_scope_subset_and_rejects_unknown(client):
    _no_csrf(client)
    ok = _register(client, scope="sayvors:draft sayvors:read")
    assert ok.status_code == 201, ok.text
    # Canonical privilege order, deduped.
    assert ok.json()["scope"] == "sayvors:read sayvors:draft"

    bad = _register(client, scope="sayvors:read sayvors:admin")
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_client_metadata"

    bad_dup = _register(client, scope="sayvors:read unknown:scope")
    assert bad_dup.status_code == 400
    assert bad_dup.json()["error"] == "invalid_client_metadata"


async def test_authorize_grants_supported_scope_subset_through_flow(
    client, db, user_id, monkeypatch
):
    await _use_test_sessions(monkeypatch, db)
    _no_csrf(client)
    reg = _register(client, scope="sayvors:read sayvors:draft").json()
    cid = reg["client_id"]
    verifier, challenge = _pkce()
    params = {
        **_authorize_params(cid, challenge),
        "scope": "sayvors:draft sayvors:read",
    }

    r = client.get(
        "/api/v1/mcp/oauth/authorize", params=params, follow_redirects=False
    )
    assert r.status_code == 302, r.text
    qs = parse_qs(urlsplit(r.headers["location"]).query)
    assert qs["scope"] == ["sayvors:read sayvors:draft"]

    _use_csrf(client)
    info = client.get("/api/v1/mcp/oauth/authorize/info", params=params)
    assert info.status_code == 200, info.text
    assert info.json()["scopes"] == ["sayvors:read", "sayvors:draft"]

    decision = client.post(
        "/api/v1/mcp/oauth/authorize/decision",
        json={**params, "decision": "allow"},
    )
    assert decision.status_code == 200, decision.text
    code = parse_qs(urlsplit(decision.json()["redirect_to"]).query)["code"][0]

    _no_csrf(client)
    token_form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": "http://localhost:9999/callback",
        "client_id": cid,
        "code_verifier": verifier,
    }
    tokens = client.post("/api/v1/mcp/oauth/token", data=token_form)
    assert tokens.status_code == 200, tokens.text
    body = tokens.json()
    assert body["scope"] == "sayvors:read sayvors:draft"

    identity = await auth.resolve_auth(body["access_token"])
    assert identity is not None
    assert identity.tenant_id == user_id
    assert identity.kind == "oauth"
    assert identity.scopes == frozenset({"sayvors:read", "sayvors:draft"})
    assert identity.credential_id is not None

    # Refresh keeps the granted scopes.
    refreshed = client.post(
        "/api/v1/mcp/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": body["refresh_token"],
            "client_id": cid,
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["scope"] == "sayvors:read sayvors:draft"

    _use_csrf(client)
    connections = client.get("/api/v1/mcp/oauth/connections").json()
    assert [conn["scopes"] for conn in connections] == [
        ["sayvors:read", "sayvors:draft"]
    ]

    # An unsupported scope is still rejected with an OAuth error redirect.
    _no_csrf(client)
    bad = {**params, "scope": "sayvors:read sayvors:admin"}
    r = client.get(
        "/api/v1/mcp/oauth/authorize", params=bad, follow_redirects=False
    )
    assert r.status_code == 302
    qs = parse_qs(urlsplit(r.headers["location"]).query)
    assert qs["error"] == ["invalid_scope"]


async def test_refresh_rotation_is_atomic_compare_and_set(db, user_id):
    """A concurrent loser cannot overwrite the winner's rotated token."""
    from datetime import datetime, timedelta, timezone

    from app.modules.mcp_server import oauth
    from app.modules.mcp_server.models import McpOAuthConnection

    now = datetime.now(timezone.utc)
    old_raw = "svo_rt_old-token-for-cas"
    winner_raw = "svo_rt_winner-token-for-cas"
    loser_raw = "svo_rt_loser-token-for-cas"
    conn = McpOAuthConnection(
        id="oauth-cas-conn",
        client_id="cas-client",
        tenant_id=user_id,
        user_id=user_id,
        scopes="sayvors:read",
        resource=f"{_base()}/api/v1/mcp",
        refresh_token_hash=oauth._hash(old_raw),
        refresh_expires_at=now + timedelta(days=30),
        created_at=now,
    )
    db.add(conn)
    await db.commit()
    conn_id = conn.id

    # Both requests present the same old token. The winner's CAS succeeds.
    assert await oauth._cas_rotate_refresh_token(
        db,
        connection_id=conn_id,
        client_id="cas-client",
        old_hash=oauth._hash(old_raw),
        new_hash=oauth._hash(winner_raw),
        now=now,
    ) is True
    await db.commit()

    # The loser already read the old row; its CAS must match zero rows and
    # must not overwrite the winner's stored token.
    assert await oauth._cas_rotate_refresh_token(
        db,
        connection_id=conn_id,
        client_id="cas-client",
        old_hash=oauth._hash(old_raw),
        new_hash=oauth._hash(loser_raw),
        now=now,
    ) is False
    await db.rollback()
    db.expire_all()
    stored = await db.get(McpOAuthConnection, conn_id)
    await db.refresh(stored)
    assert stored.refresh_token_hash == oauth._hash(winner_raw)

    # Revoked or wrong-client rows cannot rotate either.
    assert await oauth._cas_rotate_refresh_token(
        db,
        connection_id=conn_id,
        client_id="other-client",
        old_hash=oauth._hash(winner_raw),
        new_hash=oauth._hash(loser_raw),
        now=now,
    ) is False
