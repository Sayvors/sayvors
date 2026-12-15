"""The Sayvors MCP connector: bearer gate, read-only catalog, tenant scoping."""
import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio


async def _token(db, user_id: str) -> str:
    from app.modules.mcp_server.auth import new_token
    from app.modules.mcp_server.models import McpToken

    raw, prefix, digest = new_token()
    db.add(McpToken(
        id="tok-1", tenant_id=user_id, name="Test client",
        prefix=prefix, token_hash=digest,
    ))
    await db.commit()
    return raw


async def test_without_a_token_it_is_401(client):
    res = client.post(
        "/api/v1/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )

    assert res.status_code == 401
    assert res.headers.get("www-authenticate", "").startswith("Bearer")


async def test_a_revoked_token_is_refused(client, db, user_id, monkeypatch):
    from datetime import datetime, timezone

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    raw = await _token(db, user_id)
    from app.modules.mcp_server.models import McpToken

    row = await db.get(McpToken, "tok-1")
    row.revoked_at = datetime.now(timezone.utc)
    await db.commit()

    res = client.post(
        "/api/v1/mcp/",
        headers={"Authorization": f"Bearer {raw}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )

    assert res.status_code == 401


async def test_the_catalog_is_read_only():
    """No write tool may ever exist on the Sayvors connector."""
    from app.modules.mcp_server.server import mcp

    tools = await mcp.list_tools()
    names = {getattr(t, "name", str(t)) for t in tools}

    assert {
        "sayvors_business_facts",
        "sayvors_list_locations",
        "sayvors_list_reviews",
        "sayvors_reviews_summary",
        "sayvors_list_tickets",
        "sayvors_list_reports",
    } <= names
    assert not any(
        word in name
        for name in names
        for word in ("create", "update", "delete", "send", "publish")
    )
    for tool in tools:
        description = getattr(tool, "description", "") or ""
        assert description.strip(), f"{getattr(tool, 'name', tool)} has no description"


async def test_a_tool_reads_only_its_tenant(db, user_id, other_user_id, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.modules.channels.models import Channel
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.server import sayvors_list_locations

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    db.add_all([
        Channel(id="mcp-own", user_id=user_id, platform="google_reviews", platform_user_id="a", listing_key="mcp-own", status="active", display_name="Mine"),
        Channel(id="mcp-other", user_id=other_user_id, platform="google_reviews", platform_user_id="b", listing_key="mcp-other", status="active", display_name="Theirs"),
    ])
    await db.commit()

    token = auth._current_tenant.set(user_id)
    try:
        out = await sayvors_list_locations()
    finally:
        auth._current_tenant.reset(token)

    assert "Mine" in out
    assert "Theirs" not in out


async def test_a_tool_without_a_tenant_context_is_refused():
    from app.modules.mcp_server.server import sayvors_list_locations

    with pytest.raises(RuntimeError):
        await sayvors_list_locations()


async def test_the_token_api_shows_the_value_once(client):
    created = client.post("/api/v1/mcp/tokens", json={"name": "ChatGPT"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["token"].startswith("svm_")
    assert body["mcp_url"].endswith("/api/v1/mcp")

    listed = client.get("/api/v1/mcp/tokens")
    assert listed.status_code == 200
    row = listed.json()[0]
    assert "token" not in row  # never again
    assert row["prefix"] == body["token"][:12]

    assert client.delete(f"/api/v1/mcp/tokens/{body['id']}").status_code == 204
    again = client.get("/api/v1/mcp/tokens").json()[0]
    assert again["revoked_at"] is not None
