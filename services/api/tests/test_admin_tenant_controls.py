"""Admin tenant lifecycle: suspend, export, purge, and their guards."""
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.admin.router import (
    PurgeTenantRequest,
    SuspendTenantRequest,
    admin_export_tenant,
    admin_purge_tenant,
    admin_reactivate_tenant,
    admin_suspend_tenant,
)
from app.modules.auth.models import RefreshToken
from app.modules.channels.models import Channel, ChannelMessage
from app.modules.users.models import User
from app.modules.users.status import suspension_message

pytestmark = pytest.mark.asyncio


async def _seed(db, user_id: str) -> None:
    db.add(User(
        id=user_id,
        email="tenant@example.com",
        first_name="Tenant",
        last_name="Owner",
        password_hash="hashed-secret",
        onboarded=True,
        email_verified=True,
    ))
    db.add(Channel(
        id="tenant-channel-0000-0000-000000000001",
        user_id=user_id,
        platform="whatsapp",
        platform_user_id="wa-1",
        display_name="Main line",
        status="active",
    ))
    db.add(ChannelMessage(
        id="tenant-message-0000-0000-000000000001",
        channel_id="tenant-channel-0000-0000-000000000001",
        direction="inbound",
        content="hello from a customer",
    ))
    db.add(RefreshToken(
        user_id=user_id,
        token_hash="hash-1",
        fingerprint="fp",
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    ))
    await db.commit()


async def _seed_rag(db, user_id: str) -> None:
    from app.modules.rag.models import (
        CrawlPage,
        CrawlSource,
        Databank,
        Document,
        DocumentChunk,
        IngestJob,
    )

    db.add_all([
        Databank(id="rag-bank", user_id=user_id, name="Knowledge"),
        Document(
            id="rag-doc",
            databank_id="rag-bank",
            user_id=user_id,
            filename="faq.txt",
            source_type="upload",
            file_type="txt",
        ),
        DocumentChunk(
            id="rag-chunk",
            document_id="rag-doc",
            databank_id="rag-bank",
            content="Customer evidence",
        ),
        IngestJob(
            id="rag-ingest",
            user_id=user_id,
            databank_id="rag-bank",
            document_id="rag-doc",
            job_type="upload",
            status="queued",
        ),
        CrawlSource(
            id="rag-source",
            user_id=user_id,
            databank_id="rag-bank",
            start_url="https://example.com",
        ),
        CrawlPage(
            id="rag-page",
            source_id="rag-source",
            url="https://example.com/faq",
            document_id="rag-doc",
        ),
    ])
    await db.commit()


async def _seed_ai_visibility(db, user_id: str) -> None:
    from app.modules.ai_visibility.models import (
        AiVisibilityAttempt,
        AiVisibilityPrompt,
        AiVisibilityQuerySet,
        AiVisibilityQuestion,
        AiVisibilityRun,
        AiVisibilitySource,
    )

    prompt = AiVisibilityPrompt(
        id="ai-prompt",
        tenant_id=user_id,
        channel_id="tenant-channel-0000-0000-000000000001",
        title="Coffee",
        prompt_text="Best coffee",
        normalized_prompt_hash="a" * 64,
        intent="discovery",
        created_by=user_id,
    )
    query_set = AiVisibilityQuerySet(
        id="ai-query-set",
        tenant_id=user_id,
        channel_id=prompt.channel_id,
        version=1,
        status="completed",
        depth="quick",
    )
    db.add_all([prompt, query_set])
    await db.flush()
    question = AiVisibilityQuestion(
        id="ai-question",
        query_set_id=query_set.id,
        tenant_id=user_id,
        channel_id=prompt.channel_id,
        question_key="q001",
        question_text="Best coffee",
        normalized_question_hash="a" * 64,
        language="en",
        customer_intent="discovery",
        industry_relevance=90,
        service_relevance=95,
        business_relevance_score=92,
        research_priority="P1",
        prompt_id=prompt.id,
        run_id="ai-run",
        status="completed",
        position=0,
    )
    db.add(question)
    await db.flush()
    run = AiVisibilityRun(
        id="ai-run",
        tenant_id=user_id,
        channel_id=prompt.channel_id,
        prompt_id=prompt.id,
        query_set_id=query_set.id,
        question_id=question.id,
        prompt_snapshot=prompt.prompt_text,
        locale="en",
        status="completed",
    )
    db.add(run)
    await db.flush()
    db.add_all([
        AiVisibilitySource(
            id="ai-source",
            run_id=run.id,
            position=0,
            url="https://example.com/coffee",
            canonical_url="https://example.com/coffee",
            excerpt="Coffee evidence",
        ),
        AiVisibilityAttempt(
            id="ai-attempt",
            tenant_id=user_id,
            prompt_id=prompt.id,
            run_id=run.id,
        ),
    ])
    await db.commit()


async def _seed_mcp(db, user_id: str) -> None:
    from app.modules.mcp_server.models import (
        McpApprovalEvent,
        McpApprovalRequest,
        McpToken,
        McpToolCall,
    )

    db.add_all(
        [
            McpToken(
                id="mcp-token-1",
                tenant_id=user_id,
                name="Muse",
                prefix="svm_test",
                token_hash="c" * 64,
                scopes="sayvors:read",
            ),
            McpToolCall(
                id="mcp-call-1",
                tenant_id=user_id,
                credential_kind="pat",
                credential_id="mcp-token-1",
                tool_name="sayvors_guard_status",
                scope_used="sayvors:read",
                args={"location_id": "tenant-channel-0000-0000-000000000001"},
                status="ok",
                duration_ms=42,
            ),
        ]
    )
    await db.flush()
    request = McpApprovalRequest(
        id="mcp-request-1",
        tenant_id=user_id,
        kind="review_reply",
        target={"review_id": "review-1"},
        payload_encrypted="encrypted-draft-body",
        status="pending",
        scope_required="sayvors:draft",
    )
    db.add(request)
    await db.flush()
    db.add(
        McpApprovalEvent(
            id="mcp-event-1",
            request_id=request.id,
            tenant_id=user_id,
            action="created",
            actor_kind="mcp",
        )
    )
    await db.commit()


async def _call(fn, user_id, db, **kwargs):
    return await fn(
        user_id=user_id,
        _admin={"username": "test-operator"},
        _rate_limit=None,
        db=db,
        **kwargs,
    )


async def test_suspend_blocks_members_and_revokes_sessions(db, user_id):
    await _seed(db, user_id)

    detail = await _call(admin_suspend_tenant, user_id, db, body=SuspendTenantRequest(reason="chargeback"))

    assert detail.suspended_at
    assert detail.suspension_reason == "chargeback"
    user = await db.get(User, user_id)
    await db.refresh(user)
    assert user.suspended_at is not None
    assert user.token_version == 1
    token = (await db.execute(__import__("sqlalchemy").select(RefreshToken))).scalar_one()
    assert token.revoked is True
    assert await suspension_message(db, user) == "chargeback"


async def test_reactivate_clears_the_block(db, user_id):
    await _seed(db, user_id)
    await _call(admin_suspend_tenant, user_id, db, body=SuspendTenantRequest(reason=None))

    detail = await _call(admin_reactivate_tenant, user_id, db)

    assert detail.suspended_at is None
    assert detail.suspension_reason is None
    user = await db.get(User, user_id)
    await db.refresh(user)
    assert user.suspended_at is None


async def test_member_is_suspended_through_the_owner(db, user_id, other_user_id):
    """Employees inherit the owner's suspension without their own flag."""
    await _seed(db, user_id)
    member = User(
        id=other_user_id,
        email="member@example.com",
        first_name="Team",
        last_name="Member",
        password_hash="x",
        tenant_id=user_id,
    )
    db.add(member)
    await db.commit()
    await _call(admin_suspend_tenant, user_id, db, body=SuspendTenantRequest(reason="owner suspended"))

    assert await suspension_message(db, member) == "owner suspended"


async def test_export_contains_tenant_rows_without_secrets(db, user_id):
    await _seed(db, user_id)

    response = await _call(admin_export_tenant, user_id, db)

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    bundle = __import__("json").loads(response.body)
    assert bundle["tenant"]["email"] == "tenant@example.com"
    assert bundle["counts"]["channel_messages"] == 1
    assert "hello from a customer" in str(bundle["tables"]["channel_messages"])
    # Hashes must never leave in an export.
    assert "hashed-secret" not in str(bundle)
    assert "password_hash" not in str(bundle)


async def test_purge_requires_the_exact_email(db, user_id):
    await _seed(db, user_id)

    with pytest.raises(Exception) as exc:
        await _call(admin_purge_tenant, user_id, db, body=PurgeTenantRequest(confirm="wrong@example.com"))
    assert "does not match" in str(exc.value)

    # Nothing was deleted by the refused attempt.
    assert await db.get(User, user_id) is not None


async def test_export_contains_rag_children_without_secrets(db, user_id):
    await _seed(db, user_id)
    await _seed_rag(db, user_id)

    response = await _call(admin_export_tenant, user_id, db)
    bundle = __import__("json").loads(response.body)

    assert bundle["counts"]["documents"] == 1
    assert bundle["counts"]["document_chunks"] == 1
    assert bundle["counts"]["ingest_jobs"] == 1
    assert bundle["counts"]["crawl_sources"] == 1
    assert bundle["counts"]["crawl_pages"] == 1
    assert "Customer evidence" in str(bundle["tables"]["document_chunks"])
    assert "hashed-secret" not in str(bundle)


async def test_purge_removes_rag_children_before_documents(db, user_id):
    from sqlalchemy import select

    from app.modules.rag.models import (
        CrawlPage,
        CrawlSource,
        Databank,
        Document,
        DocumentChunk,
        IngestJob,
    )

    await _seed(db, user_id)
    await _seed_rag(db, user_id)

    result = await _call(
        admin_purge_tenant, user_id, db, body=PurgeTenantRequest(confirm="TENANT@example.com")
    )

    assert result["deleted"]["document_chunks"] == 1
    assert result["deleted"]["documents"] == 1
    for model in (DocumentChunk, IngestJob, CrawlPage, CrawlSource, Document, Databank):
        assert (await db.execute(select(model))).scalars().all() == []


async def test_export_and_purge_include_ai_visibility_children(db, user_id):
    from sqlalchemy import select

    from app.modules.ai_visibility.models import (
        AiVisibilityAttempt,
        AiVisibilityPrompt,
        AiVisibilityQuerySet,
        AiVisibilityQuestion,
        AiVisibilityRun,
        AiVisibilitySource,
    )

    await _seed(db, user_id)
    await _seed_ai_visibility(db, user_id)

    response = await _call(admin_export_tenant, user_id, db)
    bundle = __import__("json").loads(response.body)
    assert bundle["counts"]["ai_visibility_prompts"] == 1
    assert bundle["counts"]["ai_visibility_query_sets"] == 1
    assert bundle["counts"]["ai_visibility_questions"] == 1
    assert bundle["counts"]["ai_visibility_runs"] == 1
    assert bundle["counts"]["ai_visibility_sources"] == 1
    assert bundle["counts"]["ai_visibility_attempts"] == 1
    assert "Coffee evidence" in str(bundle["tables"]["ai_visibility_sources"])

    await _call(
        admin_purge_tenant, user_id, db, body=PurgeTenantRequest(confirm="TENANT@example.com")
    )
    for model in (
        AiVisibilityAttempt,
        AiVisibilitySource,
        AiVisibilityRun,
        AiVisibilityQuestion,
        AiVisibilityQuerySet,
        AiVisibilityPrompt,
    ):
        assert (await db.execute(select(model))).scalars().all() == []


async def test_export_and_purge_include_mcp_tables(db, user_id):
    from sqlalchemy import select

    from app.modules.mcp_server.models import (
        McpApprovalEvent,
        McpApprovalRequest,
        McpToken,
        McpToolCall,
    )

    await _seed(db, user_id)
    await _seed_mcp(db, user_id)

    response = await _call(admin_export_tenant, user_id, db)
    bundle = __import__("json").loads(response.body)
    assert bundle["counts"]["mcp_tokens"] == 1
    assert bundle["counts"]["mcp_tool_calls"] == 1
    assert bundle["counts"]["mcp_approval_requests"] == 1
    assert bundle["counts"]["mcp_approval_events"] == 1
    assert "sayvors_guard_status" in str(bundle["tables"]["mcp_tool_calls"])
    # Token hashes and encrypted draft payloads must never leave.
    assert "c" * 64 not in str(bundle["tables"]["mcp_tokens"])
    assert "encrypted-draft-body" not in str(bundle["tables"]["mcp_approval_requests"])

    await _call(
        admin_purge_tenant, user_id, db, body=PurgeTenantRequest(confirm="TENANT@example.com")
    )
    for model in (McpToolCall, McpToken, McpApprovalEvent, McpApprovalRequest):
        assert (await db.execute(select(model))).scalars().all() == []


async def test_purge_removes_the_whole_tenant(db, user_id):
    from sqlalchemy import select

    await _seed(db, user_id)

    result = await _call(
        admin_purge_tenant, user_id, db, body=PurgeTenantRequest(confirm="TENANT@example.com")
    )

    assert result["total_rows"] >= 3
    assert await db.get(User, user_id) is None
    remaining_channels = (await db.execute(select(Channel))).scalars().all()
    assert remaining_channels == []
    remaining_messages = (await db.execute(select(ChannelMessage))).scalars().all()
    assert remaining_messages == []
    remaining_tokens = (await db.execute(select(RefreshToken))).scalars().all()
    assert remaining_tokens == []
