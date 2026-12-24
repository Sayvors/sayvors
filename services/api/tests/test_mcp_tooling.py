"""MCP tool wrapper policy: scopes, audit, rate limits, bounds, PAT scopes."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


@contextmanager
def _mcp_context(tenant: str, scopes=None, credential=None):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    scopes_token = auth._current_scopes.set(
        frozenset(scopes) if scopes is not None else None
    )
    credential_token = auth._current_credential.set(credential)
    try:
        yield
    finally:
        auth._current_credential.reset(credential_token)
        auth._current_scopes.reset(scopes_token)
        auth._current_tenant.reset(tenant_token)


def _allow_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr(
        "app.modules.mcp_server.tooling.rate_limit", _allow
    )


async def test_read_tools_are_annotated_read_only():
    from app.modules.mcp_server.server import mcp

    tools = await mcp.list_tools()
    names = {getattr(tool, "name", str(tool)) for tool in tools}
    assert {
        "sayvors_business_overview",
        "sayvors_business_facts",
        "sayvors_list_locations",
        "sayvors_list_services",
        "sayvors_list_reviews",
        "sayvors_reviews_summary",
        "sayvors_list_tickets",
        "sayvors_list_reports",
        "sayvors_google_profile",
        "sayvors_google_attributes",
        "sayvors_google_verification",
        "sayvors_google_pending_edits",
        "sayvors_search_google_categories",
        "sayvors_list_google_media",
        "sayvors_google_service_items",
        "sayvors_list_google_posts_live",
        "sayvors_google_performance_live",
        "sayvors_guard_performance_history",
        "sayvors_guard_brand_status",
        "sayvors_guard_brand_profile",
        "sayvors_guard_brand_alerts",
        "sayvors_guard_brand_scans",
        "sayvors_guard_brand_scan",
        "sayvors_guard_alert_report_guide",
        "sayvors_list_competitor_changes",
        "sayvors_local_rank_latest",
        "sayvors_list_local_rank_runs",
        "sayvors_list_ai_visibility_runs",
        "sayvors_get_ai_visibility_run",
    } <= names
    draft_names = {
        "sayvors_draft_review_reply",
        "sayvors_draft_dm_reply",
        "sayvors_draft_comment_reply",
        "sayvors_draft_mention_reply",
        "sayvors_draft_review_request",
        "sayvors_draft_content_calendar",
        "sayvors_draft_campaign_pack",
    }
    write_names = {
        "sayvors_open_ticket",
        "sayvors_assign_ticket",
        "sayvors_resolve_ticket",
        "sayvors_cancel_draft",
        "sayvors_monitor_location",
        "sayvors_check_guard_now",
        "sayvors_acknowledge_guard_changes",
        "sayvors_run_guard_brand_scan",
        "sayvors_update_guard_alert_status",
        "sayvors_whitelist_guard_alert",
        "sayvors_update_guard_brand_profile",
        "sayvors_add_guard_brand_keyword",
        "sayvors_remove_guard_brand_keyword",
    }
    publish_names = {
        "sayvors_request_review_reply_publish",
        "sayvors_request_comment_reply_publish",
        "sayvors_request_comment_moderation",
        "sayvors_request_mention_reply_publish",
        "sayvors_request_dm_reply_publish",
        "sayvors_request_post_publish",
        "sayvors_request_review_request_send",
        "sayvors_trigger_report",
        "sayvors_request_hours_update",
        "sayvors_request_location_details_update",
        "sayvors_request_services_update",
        "sayvors_request_guard_restore",
        "sayvors_request_google_media_add",
        "sayvors_request_google_media_delete",
        "sayvors_request_google_post_update",
        "sayvors_request_google_post_delete",
        "sayvors_request_competitor_refresh",
        "sayvors_request_review_reply_edit",
        "sayvors_request_review_reply_delete",
        "sayvors_request_batch_review_replies",
        "sayvors_request_google_action_link_create",
        "sayvors_request_google_action_link_update",
        "sayvors_request_google_action_link_delete",
        "sayvors_request_google_open_override",
        "sayvors_request_local_rank_scan",
        "sayvors_request_ai_visibility_scan",
    }
    assert draft_names <= names and write_names <= names and publish_names <= names
    assert len(names) == 113
    for tool in tools:
        annotations = getattr(tool, "annotations", None)
        assert annotations is not None, tool.name
        if tool.name in draft_names:
            assert annotations.read_only_hint is False, tool.name
            assert annotations.destructive_hint is False, tool.name
            assert annotations.idempotent_hint is True, tool.name
        elif tool.name in write_names:
            assert annotations.read_only_hint is False, tool.name
            assert annotations.destructive_hint is True, tool.name
            assert annotations.idempotent_hint is True, tool.name
        elif tool.name in publish_names:
            assert annotations.read_only_hint is False, tool.name
            assert annotations.destructive_hint is True, tool.name
            assert annotations.idempotent_hint is True, tool.name
            assert annotations.open_world_hint is True, tool.name
        else:
            assert annotations.read_only_hint is True, tool.name
            assert annotations.destructive_hint is not True, tool.name


async def test_read_tool_call_audits_arguments_status_and_credential(
    db, user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.channels.models import Channel
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.models import McpToolCall
    from app.modules.mcp_server.server import sayvors_list_locations

    factory = _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    db.add(
        Channel(
            id="audit-loc-1",
            user_id=user_id,
            platform="google_reviews",
            platform_user_id="acct-audit",
            listing_key="loc-audit",
            status="active",
            display_name="Audit Branch",
        )
    )
    await db.commit()

    with _mcp_context(
        user_id,
        credential=auth.McpCredential(kind="pat", credential_id="tok-audit"),
    ):
        output = await sayvors_list_locations(limit=10)
    assert "Audit Branch" in output

    async with factory() as check:
        rows = (
            await check.execute(
                select(McpToolCall).where(McpToolCall.tenant_id == user_id)
            )
        ).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.tool_name == "sayvors_list_locations"
    assert row.scope_used == "sayvors:read"
    assert row.status == "ok"
    assert row.credential_kind == "pat"
    assert row.credential_id == "tok-audit"
    assert row.args == {"limit": 10, "include_channels": True}
    assert row.result_chars == len(output)
    assert row.duration_ms >= 0
    assert row.error_code is None


async def test_scope_denial_blocks_tool_and_is_audited(
    db, user_id, monkeypatch
):
    from mcp.server.mcpserver.exceptions import ToolError
    from sqlalchemy import select

    from app.modules.mcp_server.models import McpToolCall
    from app.modules.mcp_server.tooling import guarded

    factory = _factory(db, monkeypatch)
    called = False

    async def draft_secret() -> str:
        nonlocal called
        called = True
        return "should never be returned"

    async def _rate_limit_must_not_run(*args, **kwargs):
        raise AssertionError("rate limit must not run after scope denial")

    monkeypatch.setattr(
        "app.modules.mcp_server.tooling.rate_limit", _rate_limit_must_not_run
    )
    wrapped = guarded(
        draft_secret,
        required_scope="sayvors:draft",
        read_only=False,
        idempotent=True,
    )

    with _mcp_context(user_id, scopes={"sayvors:read"}):
        with pytest.raises(ToolError) as excinfo:
            await wrapped()
    assert "sayvors:draft" in str(excinfo.value)
    assert "should never be returned" not in str(excinfo.value)
    assert called is False

    async with factory() as check:
        row = (
            await check.execute(
                select(McpToolCall).where(McpToolCall.tenant_id == user_id)
            )
        ).scalar_one()
    assert row.tool_name == "draft_secret"
    assert row.status == "denied"
    assert row.error_code == "scope_denied"
    assert row.scope_used == "sayvors:draft"
    assert row.result_chars == 0


async def test_broader_scope_runs_when_granted(db, user_id, monkeypatch):
    from sqlalchemy import select

    from app.modules.mcp_server.models import McpToolCall
    from app.modules.mcp_server.tooling import guarded

    factory = _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)

    async def draft_ok() -> str:
        return "draft-ok"

    wrapped = guarded(
        draft_ok,
        required_scope="sayvors:draft",
        read_only=False,
        idempotent=True,
    )
    with _mcp_context(user_id, scopes={"sayvors:read", "sayvors:draft"}):
        assert await wrapped() == "draft-ok"

    async with factory() as check:
        row = (
            await check.execute(
                select(McpToolCall).where(McpToolCall.tenant_id == user_id)
            )
        ).scalar_one()
    assert row.status == "ok"
    assert row.scope_used == "sayvors:draft"


async def test_rate_limit_refusal_is_audited(db, user_id, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    from sqlalchemy import select

    from app.modules.mcp_server.models import McpToolCall
    from app.modules.mcp_server.tooling import guarded

    factory = _factory(db, monkeypatch)
    called = False

    async def read_tool() -> str:
        nonlocal called
        called = True
        return "data"

    async def _deny(*args, **kwargs):
        return False

    monkeypatch.setattr(
        "app.modules.mcp_server.tooling.rate_limit", _deny
    )
    wrapped = guarded(read_tool, required_scope="sayvors:read", read_only=True)

    with _mcp_context(user_id):
        with pytest.raises(ToolError) as excinfo:
            await wrapped()
    assert "Rate limit exceeded" in str(excinfo.value)
    assert called is False

    async with factory() as check:
        row = (
            await check.execute(
                select(McpToolCall).where(McpToolCall.tenant_id == user_id)
            )
        ).scalar_one()
    assert row.status == "denied"
    assert row.error_code == "rate_limited"


async def test_rate_limit_fail_closed_policy_differs_by_scope(
    db, user_id, monkeypatch
):
    from app.modules.mcp_server.tooling import guarded

    _factory(db, monkeypatch)
    seen: list[tuple[str, int, int, bool | None]] = []

    async def _spy(key, max_requests, window, *, fail_closed=None):
        seen.append((key, max_requests, window, fail_closed))
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _spy)

    async def read_tool() -> str:
        return "ok"

    async def draft_tool() -> str:
        return "ok"

    read_wrapped = guarded(read_tool, required_scope="sayvors:read", read_only=True)
    draft_wrapped = guarded(
        draft_tool,
        required_scope="sayvors:draft",
        read_only=False,
        idempotent=True,
    )
    with _mcp_context(user_id, scopes={"sayvors:read"}):
        await read_wrapped()
    with _mcp_context(user_id, scopes={"sayvors:read", "sayvors:draft"}):
        await draft_wrapped()

    read_checks = [entry for entry in seen if entry[0].startswith("mcp:rl:read:")]
    draft_checks = [entry for entry in seen if entry[0].startswith("mcp:rl:sayvors:draft:")]
    assert len(read_checks) == 2  # minute + hour windows
    assert all(entry[3] is False for entry in read_checks)
    assert len(draft_checks) == 1
    assert draft_checks[0][3] is True
    assert all(f"direct:{user_id}" in entry[0] for entry in seen)


async def test_output_is_truncated_with_explicit_note(
    db, user_id, monkeypatch
):
    from sqlalchemy import select

    from app.modules.mcp_server import tooling
    from app.modules.mcp_server.models import McpToolCall
    from app.modules.mcp_server.tooling import guarded

    factory = _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    monkeypatch.setattr(tooling, "MAX_TOOL_OUTPUT_CHARS", 200)

    async def long_tool() -> str:
        return "x" * 1000

    wrapped = guarded(long_tool, required_scope="sayvors:read", read_only=True)
    with _mcp_context(user_id):
        output = await wrapped()
    assert len(output) == 200
    assert "truncated: 800 of 1,000 characters omitted" in output
    assert "narrow the filters and retry" in output

    async with factory() as check:
        row = (
            await check.execute(
                select(McpToolCall).where(McpToolCall.tenant_id == user_id)
            )
        ).scalar_one()
    assert row.result_chars == 200


async def test_audit_store_failure_does_not_break_read_tool(
    db, user_id, monkeypatch
):
    from app.modules.mcp_server.tooling import guarded

    _allow_rate_limit(monkeypatch)

    def _broken():
        raise RuntimeError("audit database down")

    monkeypatch.setattr("app.database.async_session", _broken)

    async def read_tool() -> str:
        return "still-works"

    wrapped = guarded(read_tool, required_scope="sayvors:read", read_only=True)
    with _mcp_context(user_id):
        assert await wrapped() == "still-works"


async def test_no_tenant_context_still_raises_runtime_error():
    from app.modules.mcp_server.tooling import guarded

    async def read_tool() -> str:
        return "x"

    wrapped = guarded(read_tool, required_scope="sayvors:read", read_only=True)
    with pytest.raises(RuntimeError):
        await wrapped()


async def test_escape_cell_strips_controls_and_table_separators():
    from app.modules.mcp_server.tooling import escape_cell

    assert escape_cell("a|b\nc\x00d") == "a/b c d"
    assert escape_cell(None) == ""
    assert escape_cell("  spaced\tvalue  ") == "spaced value"


async def test_cursor_round_trip_and_rejects_tampering():
    import base64

    from app.modules.mcp_server.tooling import decode_cursor, encode_cursor

    payload = {"created_at": "2026-12-17T10:00:00+00:00", "id": "rev-1"}
    encoded = encode_cursor(payload)
    assert len(encoded) <= 512
    assert decode_cursor(encoded) == payload

    for bad in ("", "not-a-cursor!!", "x" * 600):
        with pytest.raises(ValueError):
            decode_cursor(bad)
    list_cursor = base64.urlsafe_b64encode(b"[]").decode().rstrip("=")
    with pytest.raises(ValueError):
        decode_cursor(list_cursor)


async def test_pat_scopes_default_read_and_validate(client, db, user_id, monkeypatch):
    from sqlalchemy import select

    from app.modules.mcp_server import auth
    from app.modules.mcp_server.models import McpToken

    factory = _factory(db, monkeypatch)

    default_res = client.post("/api/v1/mcp/tokens", json={"name": "Read only"})
    assert default_res.status_code == 201, default_res.text
    default_body = default_res.json()
    assert default_body["scopes"] == ["sayvors:read"]

    multi_res = client.post(
        "/api/v1/mcp/tokens",
        json={"name": "Draft client", "scopes": ["sayvors:draft", "sayvors:read"]},
    )
    assert multi_res.status_code == 201, multi_res.text
    multi_body = multi_res.json()
    assert multi_body["scopes"] == ["sayvors:read", "sayvors:draft"]

    bad_res = client.post(
        "/api/v1/mcp/tokens",
        json={"name": "Bad", "scopes": ["sayvors:admin"]},
    )
    assert bad_res.status_code == 400
    assert "Unsupported scope" in bad_res.json()["detail"]

    listed = client.get("/api/v1/mcp/tokens")
    assert listed.status_code == 200
    by_name = {row["name"]: row for row in listed.json()}
    assert by_name["Read only"]["scopes"] == ["sayvors:read"]
    assert by_name["Draft client"]["scopes"] == ["sayvors:read", "sayvors:draft"]
    assert "Bad" not in by_name

    default_identity = await auth.resolve_auth(default_body["token"])
    assert default_identity is not None
    assert default_identity.tenant_id == user_id
    assert default_identity.kind == "pat"
    assert default_identity.scopes == frozenset({"sayvors:read"})
    assert default_identity.credential_id is not None

    multi_identity = await auth.resolve_auth(multi_body["token"])
    assert multi_identity is not None
    assert multi_identity.scopes == frozenset({"sayvors:read", "sayvors:draft"})

    async with factory() as check:
        rows = (
            await check.execute(select(McpToken).where(McpToken.tenant_id == user_id))
        ).scalars().all()
        stored = {row.id: row.scopes for row in rows}
    assert stored[default_body["id"]] == "sayvors:read"
    assert stored[multi_body["id"]] == "sayvors:read sayvors:draft"


async def test_pat_create_with_auto_pilot_grants_all_scopes_and_enables_autopilot(
    client, db, user_id, monkeypatch
):
    from app.modules.users.models import User

    if await db.get(User, user_id) is None:
        db.add(
            User(
                id=user_id,
                email="owner-guard@example.com",
                first_name="Owner",
                last_name="User",
                password_hash="x",
                tenant_id=user_id,
            )
        )
        await db.commit()

    created = client.post(
        "/api/v1/mcp/tokens",
        json={"name": "Everything", "auto_pilot": True},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["auto_pilot"] is True
    assert body["scopes"] == [
        "sayvors:read",
        "sayvors:draft",
        "sayvors:write",
        "sayvors:publish",
    ]
    settings_out = client.get("/api/v1/mcp/settings")
    assert settings_out.status_code == 200
    settings_body = settings_out.json()
    assert settings_body["auto_approve_actions"] is True
    assert len(settings_body["auto_approve_features"]) == 10
    # Reset workspace autopilot for isolation.
    client.put("/api/v1/mcp/settings", json={"auto_approve_actions": False})


async def test_stored_unknown_scopes_do_not_escalate(db, user_id, monkeypatch):
    from app.modules.mcp_server import auth
    from app.modules.mcp_server.models import McpToken

    _factory(db, monkeypatch)
    raw_bogus = "svm_legacy-bogus-scope-token"
    raw_empty = "svm_legacy-empty-scope-token"
    db.add_all(
        [
            McpToken(
                id="tok-legacy-bogus",
                tenant_id=user_id,
                name="Legacy bogus",
                prefix=raw_bogus[:12],
                token_hash=auth.hash_token(raw_bogus),
                scopes="sayvors:read sayvors:bogus",
            ),
            McpToken(
                id="tok-legacy-empty",
                tenant_id=user_id,
                name="Legacy empty",
                prefix=raw_empty[:12],
                token_hash=auth.hash_token(raw_empty),
                scopes="",
            ),
        ]
    )
    await db.commit()

    bogus_identity = await auth.resolve_auth(raw_bogus)
    empty_identity = await auth.resolve_auth(raw_empty)
    assert bogus_identity is not None
    assert bogus_identity.scopes == frozenset({"sayvors:read"})
    assert empty_identity is not None
    assert empty_identity.scopes == frozenset({"sayvors:read"})


async def test_old_mcp_audit_rows_are_pruned(db, user_id, monkeypatch):
    from sqlalchemy import select

    from app.modules import retention
    from app.modules.mcp_server.models import McpToolCall

    factory = _factory(db, monkeypatch)
    monkeypatch.setattr("app.modules.retention.async_session", factory)
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            McpToolCall(
                id="call-old",
                tenant_id=user_id,
                tool_name="sayvors_list_locations",
                scope_used="sayvors:read",
                args={},
                created_at=now - timedelta(days=91),
            ),
            McpToolCall(
                id="call-new",
                tenant_id=user_id,
                tool_name="sayvors_list_locations",
                scope_used="sayvors:read",
                args={},
                created_at=now - timedelta(days=5),
            ),
        ]
    )
    await db.commit()

    deleted = await retention.cleanup_mcp_tool_calls()
    assert deleted == 1

    async with factory() as check:
        ids = (
            await check.execute(select(McpToolCall.id))
        ).scalars().all()
    assert list(ids) == ["call-new"]
