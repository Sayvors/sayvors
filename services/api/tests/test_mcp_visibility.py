"""MCP local-rank and AI-visibility tools + approval execution."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.modules.ai_visibility.models import (
    AiVisibilityPrompt,
    AiVisibilityRun,
    AiVisibilitySource,
)
from app.modules.channels.models import Channel
from app.modules.local_rank.models import LocalRankRun
from app.modules.mcp_server.models import McpApprovalRequest
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio

OWN_PLACE = "own-place-1"


@contextmanager
def _mcp_ctx(tenant: str, scopes: set[str]):
    from app.modules.mcp_server import auth

    t = auth._current_tenant.set(tenant)
    s = auth._current_scopes.set(frozenset(scopes))
    try:
        yield
    finally:
        auth._current_scopes.reset(s)
        auth._current_tenant.reset(t)


def _patch_factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


async def _allow_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)


async def _run_mcp_execution_job(factory, tenant_id: str, request_id: str):
    from app.modules.jobs.handlers.mcp_execute_action import (
        handle_mcp_execute_action,
    )
    from app.modules.jobs.models import Job

    async with factory() as session:
        job = (
            await session.execute(
                select(Job).where(
                    Job.tenant_id == tenant_id,
                    Job.idempotency_key == f"mcp-exec:{request_id}",
                )
            )
        ).scalar_one()
        result = await handle_mcp_execute_action(job, session)
        await session.commit()
        return result


async def _owner(db, user_id: str, *, settings: dict | None = None):
    row = await db.get(User, user_id)
    if row is None:
        row = User(
            id=user_id,
            email=f"{user_id}@example.com",
            first_name="Owner",
            last_name="User",
            password_hash="x",
            tenant_id=user_id,
            mcp_settings=settings,
        )
        db.add(row)
    else:
        row.mcp_settings = settings
    await db.commit()
    return row


def _rank_channel(db, user_id: str, channel_id: str = "rank-ch") -> Channel:
    channel = Channel(
        id=channel_id,
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="acct-rank",
        listing_key="loc-rank",
        status="active",
        display_name="Riyadh Branch",
        metadata_json=json.dumps(
            {
                "location_id": "loc-rank",
                "place_id": OWN_PLACE,
                "rank_center": {"lat": 27.0, "lng": 49.65},
                "country": "SA",
            }
        ),
    )
    db.add(channel)
    return channel


async def test_local_rank_reads_and_pending_scan_request(
    db, user_id, other_user_id, monkeypatch
):
    from app.modules.mcp_server.tools.local_rank import (
        sayvors_list_local_rank_runs,
        sayvors_local_rank_latest,
        sayvors_request_local_rank_scan,
    )

    _patch_factory(db, monkeypatch)
    await _allow_rate_limit(monkeypatch)
    await _owner(db, user_id, settings=None)
    _rank_channel(db, user_id)
    _rank_channel(db, other_user_id, "rank-other")
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            LocalRankRun(
                id="rank-run-own",
                tenant_id=user_id,
                channel_id="rank-ch",
                keyword="coffee near me",
                grid_size=3,
                radius_m=3000,
                center_lat=27.0,
                center_lng=49.65,
                place_id=OWN_PLACE,
                avg_rank=2.5,
                top3_share=0.66,
                found_share=0.88,
                points=[
                    {"row": 0, "col": 0, "rank": 1, "found": True},
                    {"row": 0, "col": 1, "rank": 2, "found": True},
                ],
                competitors=[],
                source="places",
                status="done",
                cost_requests=9,
                created_at=now,
            ),
            LocalRankRun(
                id="rank-run-other",
                tenant_id=other_user_id,
                channel_id="rank-other",
                keyword="hidden keyword",
                grid_size=3,
                points=[],
                competitors=[],
                status="done",
                created_at=now,
            ),
        ]
    )
    await db.commit()

    with _mcp_ctx(user_id, {"sayvors:read"}):
        latest = await sayvors_local_rank_latest("rank-ch")
        assert "rank-run-own" in latest
        assert "coffee near me" in latest
        assert "2.50" in latest
        assert "rank-run-other" not in latest
        listed = await sayvors_list_local_rank_runs()
        assert "rank-run-own" in listed
        assert "rank-run-other" not in listed

    with _mcp_ctx(user_id, {"sayvors:publish"}):
        created = await sayvors_request_local_rank_scan(
            "rank-ch", "coffee near me", grid_size=3
        )
        assert "Status: pending" in created
        assert "Run local rank grid" in created
        assert "/dashboard/approvals/" in created
    rows = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "local_rank_scan",
            )
        )
    ).scalars().all()
    assert len(rows) == 1 and rows[0].status == "pending"


async def test_local_rank_scan_autopilot_executes_grid(
    db, user_id, monkeypatch
):
    from app.modules.local_rank import service as local_rank_service
    from app.modules.mcp_server.tools.local_rank import (
        sayvors_request_local_rank_scan,
    )

    factory = _patch_factory(db, monkeypatch)
    await _allow_rate_limit(monkeypatch)
    await _owner(
        db,
        user_id,
        settings={
            "auto_approve_actions": False,
            "auto_approve_features": ["local_rank_scans"],
        },
    )
    _rank_channel(db, user_id)
    await db.commit()

    async def fake_search(lat, lng, keyword, radius_m, country):
        return ["a", "b", OWN_PLACE], "places"

    monkeypatch.setattr(local_rank_service.providers, "search_point", fake_search)

    with _mcp_ctx(user_id, {"sayvors:publish"}):
        out = await sayvors_request_local_rank_scan(
            "rank-ch", "coffee", grid_size=3
        )
    assert "Status: queued" in out
    assert "queued for background execution" in out
    request_id = out.split("Request id: ")[1].split(" ")[0]
    await _run_mcp_execution_job(factory, user_id, request_id)
    runs = (
        await db.execute(
            select(LocalRankRun).where(LocalRankRun.tenant_id == user_id)
        )
    ).scalars().all()
    assert len(runs) == 1
    assert runs[0].keyword == "coffee"
    assert runs[0].grid_size == 3
    assert runs[0].avg_rank == 3.0
    req = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "local_rank_scan",
            )
        )
    ).scalar_one()
    assert req.status == "executed"
    assert req.result_ref["run_id"] == runs[0].id


async def test_ai_visibility_reads_and_autopilot_scan_request(
    db, user_id, other_user_id, monkeypatch
):
    from app.modules.ai_visibility import service as visibility_service
    from app.modules.mcp_server.tools.ai_visibility import (
        sayvors_get_ai_visibility_run,
        sayvors_list_ai_visibility_runs,
        sayvors_request_ai_visibility_scan,
    )

    factory = _patch_factory(db, monkeypatch)
    await _allow_rate_limit(monkeypatch)
    await _owner(
        db,
        user_id,
        settings={
            "auto_approve_actions": False,
            "auto_approve_features": ["ai_visibility_scans"],
        },
    )
    _rank_channel(db, user_id)
    now = datetime.now(timezone.utc)
    prompt = AiVisibilityPrompt(
        id="vis-prompt-1",
        tenant_id=user_id,
        channel_id="rank-ch",
        title="Best coffee in Riyadh",
        prompt_text="best coffee in riyadh",
        normalized_prompt_hash="p" * 64,
        intent="discovery",
        created_by=user_id,
    )
    run = AiVisibilityRun(
        id="vis-run-1",
        tenant_id=user_id,
        channel_id="rank-ch",
        prompt_id="vis-prompt-1",
        prompt_snapshot="best coffee in riyadh",
        locale="en",
        research_depth="quick",
        status="completed",
        mentioned=True,
        cited=True,
        recommended=False,
        incorrect=False,
        validation_status="passed",
        source_count=2,
        validated_claim_count=2,
        unsupported_claim_count=0,
        answer_text="Riyadh Branch is mentioned for coffee.",
        evidence_coverage={"supported_claims": 2},
        competitor_mentions=[
            {"name": "Rival Coffee", "quote": "Rival is nearby", "source_ids": ["S1"]}
        ],
        claims_json=[
            {
                "claim": "Riyadh Branch is open.",
                "quote": "Riyadh Branch is open",
                "source_ids": ["S1"],
                "status": "supported",
            }
        ],
        actions_json=[
            {
                "title": "Add hours post",
                "rationale": "Clarify hours online.",
                "source_ids": ["S2"],
            }
        ],
        created_at=now,
        completed_at=now + timedelta(minutes=1),
    )
    source_rows = [
        AiVisibilitySource(
            id="vis-src-1",
            run_id="vis-run-1",
            position=0,
            url="https://example.com/a",
            canonical_url="https://example.com/a",
            title="Directory A",
            snippet="Riyadh Branch listed",
        ),
        AiVisibilitySource(
            id="vis-src-2",
            run_id="vis-run-1",
            position=1,
            url="https://example.com/b",
            canonical_url="https://example.com/b",
            title="Directory B",
            snippet="Best coffee list",
        ),
    ]
    other_prompt = AiVisibilityPrompt(
        id="vis-prompt-other",
        tenant_id=other_user_id,
        channel_id="rank-other",
        title="Hidden prompt",
        prompt_text="hidden prompt",
        normalized_prompt_hash="o" * 64,
        intent="discovery",
        created_by=other_user_id,
    )
    other_channel = Channel(
        id="rank-other",
        user_id=other_user_id,
        platform="google_reviews",
        platform_user_id="other",
        listing_key="loc-other",
        status="active",
    )
    db.add_all(
        [
            _rank_channel(db, other_user_id, "rank-other-placeholder"),
            prompt,
            run,
            *source_rows,
            other_channel,
            other_prompt,
        ]
    )
    await db.commit()
    db.add(
        AiVisibilityRun(
            id="vis-run-other",
            tenant_id=other_user_id,
            channel_id="rank-other",
            prompt_id="vis-prompt-other",
            prompt_snapshot="hidden prompt",
            locale="en",
            status="completed",
            created_at=now,
        )
    )
    await db.commit()

    with _mcp_ctx(user_id, {"sayvors:read"}):
        listed = await sayvors_list_ai_visibility_runs("rank-ch")
        assert "vis-run-1" in listed
        assert "Best coffee in Riyadh" in listed
        assert "vis-run-other" not in listed
        detail = await sayvors_get_ai_visibility_run("vis-run-1")
        assert "Riyadh Branch is mentioned" in detail
        assert "Rival Coffee" in detail
        assert "Riyadh Branch is open." in detail
        assert "Add hours post" in detail
        assert "https://example.com/a" in detail
        assert "not a direct measurement" in detail
        missing = await sayvors_get_ai_visibility_run("vis-run-other")
        assert "No AI visibility run" in missing

    async def _balance(_tenant_id):
        return 1000

    async def _fake_create_run(*args, **kwargs):
        return SimpleNamespace(
            id="vis-run-queued",
            prompt_id="vis-prompt-1",
            status="queued",
            research_depth="quick",
            locale="en",
        )

    monkeypatch.setattr(visibility_service, "get_balance", _balance)
    monkeypatch.setattr(
        visibility_service, "create_run_with_quota", _fake_create_run
    )

    with _mcp_ctx(user_id, {"sayvors:publish"}):
        out = await sayvors_request_ai_visibility_scan(
            "rank-ch", prompt_id="vis-prompt-1", depth="quick"
        )
    assert "Status: queued" in out
    assert "queued for background execution" in out
    request_id = out.split("Request id: ")[1].split(" ")[0]
    await _run_mcp_execution_job(factory, user_id, request_id)
    req = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == user_id,
                McpApprovalRequest.kind == "ai_visibility_scan",
            )
        )
    ).scalar_one()
    assert req.status == "executed"
    assert req.result_ref["run_id"] == "vis-run-queued"

    async def _zero(_tenant_id):
        return 0

    monkeypatch.setattr(visibility_service, "get_balance", _zero)
    with _mcp_ctx(user_id, {"sayvors:publish"}):
        denied = await sayvors_request_ai_visibility_scan(
            "rank-ch", prompt="new question for local visibility"
        )
    assert "insufficient AI credits" in denied


async def test_autopilot_feature_map_covers_every_executable_kind():
    from app.modules.mcp_server.approvals import EXECUTABLE_KINDS
    from app.modules.mcp_server.autopilot import (
        AUTOPILOT_FEATURE_KEYS,
        FEATURE_BY_KIND,
    )

    assert set(EXECUTABLE_KINDS) == set(FEATURE_BY_KIND)
    assert set(FEATURE_BY_KIND.values()) <= set(AUTOPILOT_FEATURE_KEYS)
