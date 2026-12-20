"""MCP usage dashboard and admin platform usage aggregation."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import settings
from app.modules.mcp_server.models import (
    McpOAuthClient,
    McpOAuthConnection,
    McpToken,
    McpToolCall,
)
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio

TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"
_HOST = {"host": "localhost"}


@pytest.fixture
def admin_headers(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    response = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers=_HOST,
    )
    assert response.status_code == 200, response.text
    return {**_HOST, "X-Requested-With": "XMLHttpRequest"}


def _user(db, user_id: str, email: str):
    db.add(
        User(
            id=user_id,
            email=email,
            first_name="Owner",
            last_name="User",
            password_hash="x",
            tenant_id=user_id,
        )
    )


async def _seed_usage(db, user_id: str, other_user_id: str):
    now = datetime.now(UTC)
    _user(db, user_id, "usage-owner@example.com")
    _user(db, other_user_id, "usage-other@example.com")
    db.add(
        McpToken(
            id="tok-usage-1",
            tenant_id=user_id,
            name="Muse",
            prefix="svm_usage1",
            token_hash="a" * 64,
            scopes="sayvors:read",
            created_at=now - timedelta(days=10),
            last_used_at=now - timedelta(hours=1),
        )
    )
    db.add(
        McpOAuthClient(
            client_id="client-usage",
            client_name="ChatGPT",
            redirect_uris=["https://chatgpt.example/callback"],
            token_endpoint_auth_method="none",
        )
    )
    db.add(
        McpOAuthConnection(
            id="conn-usage-1",
            client_id="client-usage",
            tenant_id=user_id,
            user_id=user_id,
            scopes="sayvors:read sayvors:publish",
            resource="https://api.example/api/v1/mcp",
            refresh_token_hash="b" * 64,
            refresh_expires_at=now + timedelta(days=30),
            created_at=now - timedelta(days=5),
            last_used_at=now - timedelta(hours=3),
        )
    )
    db.add_all(
        [
            McpToolCall(
                id="call-usage-ok",
                tenant_id=user_id,
                credential_kind="pat",
                credential_id="tok-usage-1",
                tool_name="sayvors_guard_status",
                scope_used="sayvors:read",
                status="ok",
                duration_ms=100,
                created_at=now - timedelta(hours=1),
            ),
            McpToolCall(
                id="call-usage-error",
                tenant_id=user_id,
                credential_kind="pat",
                credential_id="tok-usage-1",
                tool_name="sayvors_guard_status",
                scope_used="sayvors:read",
                status="error",
                error_code="RuntimeError",
                duration_ms=200,
                created_at=now - timedelta(hours=2),
            ),
            McpToolCall(
                id="call-usage-denied",
                tenant_id=user_id,
                credential_kind="oauth",
                credential_id="conn-usage-1",
                client_id="client-usage",
                tool_name="sayvors_local_rank_latest",
                scope_used="sayvors:read",
                status="denied",
                error_code="scope_denied",
                duration_ms=10,
                created_at=now - timedelta(hours=3),
            ),
            McpToolCall(
                id="call-usage-old",
                tenant_id=user_id,
                credential_kind="pat",
                credential_id="tok-usage-1",
                tool_name="sayvors_guard_status",
                scope_used="sayvors:read",
                status="ok",
                duration_ms=999,
                created_at=now - timedelta(days=45),
            ),
            McpToolCall(
                id="call-usage-other",
                tenant_id=other_user_id,
                credential_kind="direct",
                credential_id=None,
                tool_name="sayvors_business_overview",
                scope_used="sayvors:read",
                status="ok",
                duration_ms=30,
                created_at=now - timedelta(hours=2),
            ),
        ]
    )
    await db.commit()


async def test_tenant_mcp_usage_aggregates_per_credential(
    client, db, user_id, other_user_id
):
    await _seed_usage(db, user_id, other_user_id)
    response = client.get("/api/v1/mcp/usage?days=30")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["window_days"] == 30
    summary = body["summary"]
    assert summary["calls"] == 3
    assert summary["ok"] == 1
    assert summary["denied"] == 1
    assert summary["errors"] == 1
    assert summary["avg_duration_ms"] == pytest.approx(103.3, abs=0.1)

    credentials = {
        (row["kind"], row["credential_id"]): row for row in body["credentials"]
    }
    muse = credentials[("pat", "tok-usage-1")]
    assert muse["label"] == "Muse"
    assert muse["prefix"] == "svm_usage1"
    assert muse["calls"] == 2
    assert muse["errors"] == 1
    assert muse["avg_duration_ms"] == 150.0
    assert muse["scopes"] == ["sayvors:read"]

    chatgpt = credentials[("oauth", "conn-usage-1")]
    assert chatgpt["label"] == "ChatGPT"
    assert chatgpt["calls"] == 1
    assert chatgpt["denied"] == 1
    assert "sayvors:publish" in chatgpt["scopes"]

    assert body["by_tool"][0]["tool_name"] == "sayvors_guard_status"
    assert body["by_tool"][0]["calls"] == 2
    assert body["by_tool"][0]["failed"] == 1
    assert {row["status"] for row in body["recent_errors"]} == {
        "denied",
        "error",
    }
    # Old (outside window) and other-tenant calls are absent.
    assert "call-usage-old" not in response.text
    assert "usage-other@example.com" not in response.text


async def test_admin_mcp_usage_is_platform_wide(
    client, db, user_id, other_user_id, admin_headers
):
    await _seed_usage(db, user_id, other_user_id)
    response = client.get(
        "/api/v1/admin/mcp/usage?days=30&tenant_limit=10",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["calls"] == 4
    tenants = {row["tenant_id"]: row for row in body["by_tenant"]}
    assert tenants[user_id]["calls"] == 3
    assert tenants[user_id]["failed"] == 2
    assert tenants[user_id]["email"] == "usage-owner@example.com"
    assert tenants[other_user_id]["email"] == "usage-other@example.com"

    credential_labels = {row["label"] for row in body["by_credential"]}
    assert {"Muse", "ChatGPT", "In-process / direct"} <= credential_labels
    assert body["by_credential"][0]["calls"] >= 1
    tools = {row["tool_name"]: row for row in body["by_tool"]}
    assert tools["sayvors_guard_status"]["calls"] == 2
    assert tools["sayvors_guard_status"]["failed"] == 1
    assert tools["sayvors_guard_status"]["avg_duration_ms"] == 150.0
    assert "sayvors_business_overview" in tools
    assert all(row["tenant_id"] for row in body["by_credential"])
