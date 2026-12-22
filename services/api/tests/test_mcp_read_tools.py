"""MCP Phase 1 read tools: seeded happy paths, filters, bounds, tenant isolation."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(db.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


def _allow_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)


@contextmanager
def _mcp_context(tenant: str):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    try:
        yield
    finally:
        auth._current_tenant.reset(tenant_token)


async def _seed(db, user_id: str, other_user_id: str):
    from app.modules.ai_visibility.models import (
        AiVisibilityPrompt,
        AiVisibilityQuerySet,
        AiVisibilityRun,
    )
    from app.modules.analytics.models import (
        ChannelDailyMetric,
        LocationDailyMetric,
        ReviewCampaign,
        ReviewInsight,
        ReviewRequest,
        SearchKeywordStat,
    )
    from app.modules.benchmark.models import (
        BenchmarkConfig,
        BenchmarkPlace,
        BenchmarkPlaceMonthlySummary,
    )
    from app.modules.catalog.models import CatalogItem
    from app.modules.channels.meta.credentials import encrypt_credential
    from app.modules.channels.meta.models import MetaAsset, MetaConnection
    from app.modules.channels.models import (
        AutoReplyConfig,
        Channel,
        ChannelComment,
        ChannelMessage,
        ChannelThread,
        ConversationContext,
        FacebookAutomationSettings,
        InstagramAutomationSettings,
        Lead,
        ReviewIssue,
        ReviewReply,
        VerificationRecord,
        XAutomationSettings,
        XMention,
    )
    from app.modules.channels.service import (
        encrypt_message_content,
        hash_contact_phone,
    )
    from app.modules.integrations.foodics.models import (
        PosBranchLink,
        PosConnection,
        PosOrder,
        PosProductLink,
    )
    from app.modules.notifications.models import Notification
    from app.modules.posts.models import LocationPost
    from app.modules.profile.models import TenantFacts
    from app.modules.reports.models import LocationReport
    from app.modules.team.models import TeamMember, TeamMemberChannel, TeamRole
    from app.modules.tickets.models import Ticket
    from app.modules.users.models import User
    from app.modules.whatsapp_templates.models import WhatsAppTemplate

    now = datetime.now(timezone.utc)
    today = now.date()

    db.add(
        User(
            id=user_id,
            email="owner@example.com",
            first_name="Owner",
            last_name="User",
            password_hash="x",
            tenant_id=user_id,
        )
    )
    db.add(
        TenantFacts(
            tenant_id=user_id,
            facts={
                "business": {"name": "Test Burgers", "type": "restaurant"},
                "services": {"offered": ["delivery", "dine-in"], "not_offered": []},
                "contact": {"phone": "+966500000000", "website": "https://test.example"},
            },
            updated_at=now,
        )
    )
    db.add_all(
        [
            Channel(
                id="loc-ch-1",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="google-acct-1",
                listing_key="loc-1",
                display_name="Main Branch",
                status="active",
                metadata_json='{"location_id": "loc-1"}',
            ),
            Channel(
                id="loc-ch-2",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="google-acct-2",
                listing_key="loc-2",
                display_name="Unmapped Branch",
                status="active",
                metadata_json='{"location_id": "loc-2"}',
            ),
            Channel(
                id="ig-ch-1",
                user_id=user_id,
                platform="instagram",
                platform_user_id="ig-1",
                display_name="Test Insta",
                status="active",
            ),
            Channel(
                id="fb-ch-1",
                user_id=user_id,
                platform="facebook",
                platform_user_id="page-1",
                display_name="Test Page",
                status="active",
            ),
            Channel(
                id="wa-ch-1",
                user_id=user_id,
                platform="whatsapp",
                platform_user_id="wa-1",
                display_name="Test WhatsApp",
                status="active",
            ),
            Channel(
                id="x-ch-1",
                user_id=user_id,
                platform="x",
                platform_user_id="x-1",
                display_name="Test X",
                status="active",
            ),
            Channel(
                id="other-ch",
                user_id=other_user_id,
                platform="google_reviews",
                platform_user_id="other-acct",
                listing_key="other-loc",
                display_name="Other Secret Branch",
                status="active",
                metadata_json='{"location_id": "other-loc"}',
            ),
        ]
    )
    db.add_all(
        [
            ReviewInsight(
                id="rev-1",
                user_id=user_id,
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r1",
                rating=2,
                review_text="Cold food and slow service on Friday.",
                reviewer_name="Sara",
                sentiment="negative",
                sentiment_score=-0.8,
                topics=[{"name": "food", "sentiment": "negative"}],
                problems=[{"name": "cold food", "severity": "high"}],
                products=[{"name": "Chicken Burger", "sentiment": "negative"}],
                replied=False,
                created_at=now - timedelta(hours=2),
                review_url="https://g.page/r/test/review",
                media=[{"url": "/media-files/x", "kind": "photo"}],
            ),
            ReviewInsight(
                id="rev-2",
                user_id=user_id,
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r2",
                rating=5,
                review_text="Great burger and friendly staff.",
                reviewer_name="Omar",
                sentiment="positive",
                sentiment_score=0.9,
                topics=[{"name": "food", "sentiment": "positive"}],
                replied=True,
                created_at=now - timedelta(days=2),
            ),
            ReviewInsight(
                id="rev-other",
                user_id=other_user_id,
                channel_id="other-ch",
                review_id="accounts/g/locations/other/reviews/x1",
                rating=1,
                review_text="Other tenant secret review text",
                reviewer_name="Leak",
                sentiment="negative",
                replied=False,
                created_at=now - timedelta(hours=1),
            ),
        ]
    )
    db.add_all(
        [
            ReviewReply(
                id="rr-1",
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r1",
                rating=2,
                reviewer_name="Sara",
                review_text="Cold food and slow service on Friday.",
                reply_text="Sorry about the cold food, Sara. We would love to fix this.",
                status="pending_approval",
                generation_attempt=1,
                created_at=now - timedelta(minutes=30),
            ),
            ReviewIssue(
                id="ri-1",
                tenant_id=user_id,
                channel_id="loc-ch-1",
                review_id="accounts/g/locations/loc-1/reviews/r1",
                rating=2,
                primary_category="product_service",
                subcategory="food quality",
                intent="complaint",
                sentiment="negative",
                priority="high",
                needs_attention=True,
                summary="Cold food complaint",
                status="open",
                ticket_number="RI-100",
                handoff_code="ABC123",
                handoff_code_expires_at=now + timedelta(hours=12),
                reviewer_name="Sara",
                review_text="Cold food and slow service on Friday.",
                created_at=now - timedelta(hours=1),
            ),
        ]
    )
    db.add_all(
        [
            ReviewCampaign(
                id="camp-1",
                tenant_id=user_id,
                name="Autumn asks",
                from_date=date(2026, 12, 1),
                to_date=date(2026, 12, 31),
                status="active",
                recipient_count=10,
                sent_count=5,
                clicked_count=2,
                reviewed_count=1,
            ),
            ReviewRequest(
                id="req-1",
                user_id=user_id,
                channel_id="loc-ch-1",
                campaign_id="camp-1",
                contact="+966500000001",
                contact_name="Customer One",
                channel="whatsapp",
                trigger="after_visit",
                status="reviewed",
                sent_at=now - timedelta(days=1),
                clicked_at=now - timedelta(hours=20),
                reviewed_at=now - timedelta(hours=18),
                review_id="accounts/g/locations/loc-1/reviews/r2",
                token="tok123",
                review_url="https://g.page/r/test/review",
            ),
        ]
    )
    db.add_all(
        [
            Ticket(
                id="tk-1",
                tenant_id=user_id,
                channel_id="loc-ch-1",
                source="review",
                source_ref="r1",
                subject="Cold order complaint",
                body=encrypt_message_content("My order arrived cold and late.") or "",
                severity="high",
                status="open",
                sla_minutes=240,
                sla_due_at=now + timedelta(hours=2),
                created_at=now - timedelta(hours=1),
            )
        ]
    )
    contact = "966500000002"
    contact_hash = hash_contact_phone(contact)
    db.add_all(
        [
            ChannelThread(
                id="th-1",
                channel_id="ig-ch-1",
                contact_phone=contact,
                contact_phone_hash=contact_hash,
                contact_name="Nora",
                last_message_at=now - timedelta(minutes=10),
                last_direction="inbound",
                last_message_preview="Where is my order?",
                total_count=1,
                unread_count=1,
                category="complaint",
                priority="high",
                conversation_mode="ai",
            ),
            ChannelThread(
                id="th-2",
                channel_id="fb-ch-1",
                contact_phone="966500000003",
                contact_phone_hash=hash_contact_phone("966500000003"),
                contact_name="Ali",
                last_message_at=now - timedelta(hours=2),
                last_direction="inbound",
                last_message_preview="Do you deliver?",
                total_count=1,
                unread_count=1,
                category="inquiry",
                priority="normal",
                conversation_mode="human",
            ),
            ConversationContext(
                id="ctx-1",
                tenant_id=user_id,
                channel_id="ig-ch-1",
                contact_phone=contact,
                contact_phone_hash=contact_hash,
                summary=encrypt_message_content("Customer asked about a late order.") or "",
                message_count=1,
                reason="manual",
                created_at=now - timedelta(minutes=15),
            ),
            Lead(
                id="lead-1",
                tenant_id=user_id,
                channel_id="ig-ch-1",
                platform="instagram",
                contact_id=contact,
                contact_name="Nora",
                stage="qualified",
                category="retail",
                request="Catering order",
                summary="Wants catering",
                priority="important",
                ticket_status="open",
                ticket_number="WA-100",
                assigned_to=user_id,
                next_action_at=now + timedelta(hours=1),
                created_at=now - timedelta(hours=2),
            ),
            ChannelComment(
                id="cm-1",
                channel_id="ig-ch-1",
                platform_comment_id="c-1",
                media_id="m-1",
                direction="inbound",
                content=encrypt_message_content("Is this halal?") or "",
                author_id="ig-user-1",
                author_name="nora",
                like_count=2,
                hidden=False,
                status="received",
                decision="reply",
                decision_reason="question",
                decision_confidence=0.9,
                action_status="done",
                sentiment="positive",
                created_at=now - timedelta(hours=1),
            ),
            XMention(
                id="xm-1",
                channel_id="x-ch-1",
                post_id="x-post-1",
                author_id="u1",
                author_username="someone",
                text="Loved the burger @sayvors",
                kind="mention",
                created_at=now - timedelta(hours=2),
                status="new",
                decision="reply",
                action_status="done",
                draft_text="Thanks so much!",
            ),
            Notification(
                id="notif-1",
                user_id=user_id,
                type="review_pulled",
                title="New 5-star review",
                body="Omar left a 5-star review",
                href="/dashboard/reviews",
                created_at=now - timedelta(hours=1),
            ),
        ]
    )
    db.add_all(
        [
            ChannelDailyMetric(
                id="cdm-ig",
                user_id=user_id,
                channel_id="ig-ch-1",
                date=today,
                messages_in=12,
                messages_out=8,
                conversations_in=5,
                conversations_replied=4,
                median_first_response_seconds=300,
                p90_first_response_seconds=600,
                frt_samples=[120.0, 300.0, 600.0],
                unanswered_open=1,
                comments_in=3,
                comments_replied=2,
                ai_handled_out=5,
                human_handled_out=2,
                contacts_new=1,
                followers_count=1500,
                computed_at=now,
            ),
            ChannelDailyMetric(
                id="cdm-wa",
                user_id=user_id,
                channel_id="wa-ch-1",
                date=(today - timedelta(days=1)),
                messages_in=4,
                messages_out=3,
                conversations_in=2,
                conversations_replied=2,
                unanswered_open=0,
                followers_count=None,
                computed_at=now,
            ),
            ChannelDailyMetric(
                id="cdm-other",
                user_id=other_user_id,
                channel_id="other-ch",
                date=today,
                messages_in=999,
                followers_count=9999,
                computed_at=now,
            ),
        ]
    )
    db.add_all(
        [
            TeamRole(
                id="role-1",
                tenant_id=user_id,
                name="Agent",
                permissions=["inbox.view", "inbox.reply"],
            ),
            TeamMember(
                id="tm-1",
                tenant_id=user_id,
                email="staff@example.com",
                role_id="role-1",
                status="active",
                accepted_at=now,
            ),
            TeamMemberChannel(
                id="tmc-1",
                member_id="tm-1",
                channel_id="loc-ch-1",
                level="edit",
            ),
            AutoReplyConfig(
                id="cfg-1",
                channel_id="loc-ch-1",
                enabled=True,
                approval_mode="approval",
                min_rating_auto=4,
                reply_language="match",
                dialect="auto",
                handoff_link_enabled=True,
                last_polled_at=now - timedelta(minutes=5),
            ),
            VerificationRecord(
                id="ver-1",
                channel_id="loc-ch-1",
                status="verified",
                method="phone",
                attempts=1,
                requested_at=now - timedelta(days=2),
                verified_at=now - timedelta(days=1),
            ),
            InstagramAutomationSettings(
                id="ig-cfg-1",
                channel_id="ig-ch-1",
                enabled=True,
                auto_reply=True,
                auto_hide=True,
                dry_run=False,
                min_confidence=0.75,
                daily_action_cap=20,
            ),
            FacebookAutomationSettings(
                id="fb-cfg-1",
                channel_id="fb-ch-1",
                enabled=False,
                auto_reply=True,
                auto_hide=True,
                dry_run=True,
                min_confidence=0.8,
                daily_action_cap=10,
            ),
            XAutomationSettings(
                id="x-cfg-1",
                channel_id="x-ch-1",
                enabled=True,
                auto_reply=True,
                auto_like=False,
                dry_run=False,
                min_confidence=0.75,
                daily_action_cap=15,
            ),
            LocationPost(
                id="post-1",
                user_id=user_id,
                listing_id="loc-1",
                location_name="Main Branch",
                business_name="Test Burgers",
                title="Weekend burger offer",
                post_type="offer",
                description="Try our weekend burger",
                status="published",
                scheduled_on=now - timedelta(days=2),
                published_at=now - timedelta(days=2),
                views=42,
                cta_clicks=3,
                created_at=now - timedelta(days=2),
            ),
            LocationPost(
                id="post-failed",
                user_id=user_id,
                listing_id="loc-1",
                business_name="Test Burgers",
                title="Failed promo",
                post_type="update",
                description="Broken",
                status="failed",
                error="Google rejected image",
                created_at=now - timedelta(days=1),
            ),
        ]
    )
    db.add_all(
        [
            LocationDailyMetric(
                id="ldm-cur",
                user_id=user_id,
                channel_id="loc-ch-1",
                date=today,
                impressions_maps_desktop=100,
                impressions_maps_mobile=50,
                website_clicks=10,
                call_clicks=4,
                direction_requests=6,
            ),
            LocationDailyMetric(
                id="ldm-prev",
                user_id=user_id,
                channel_id="loc-ch-1",
                date=today - timedelta(days=35),
                impressions_maps_desktop=80,
                impressions_maps_mobile=40,
                website_clicks=12,
                call_clicks=2,
                direction_requests=4,
            ),
            SearchKeywordStat(
                id="sk-1",
                user_id=user_id,
                channel_id="loc-ch-1",
                keyword="burger",
                date=today,
                impressions=25,
            ),
        ]
    )
    db.add(
        BenchmarkConfig(
            id="default",
            review_window_days=90,
            place_cache_enabled=False,
        )
    )
    db.add_all(
        [
            BenchmarkPlace(
                id="bp-1",
                tenant_id=user_id,
                place_id="place-peer-1",
                label="Peer Burger",
                in_bench_set=True,
                name="Peer Burger",
                rating=4.3,
                review_count=120,
                fetched_at=now,
            ),
            BenchmarkPlaceMonthlySummary(
                id="bps-1",
                place_id="bp-1",
                tenant_id=user_id,
                month_start=date(2026, 12, 1),
                month_end=date(2026, 12, 31),
                review_count=10,
                avg_rating=4.1,
                positive_count=7,
                neutral_count=2,
                negative_count=1,
                replied_count=8,
                response_rate=0.8,
            ),
        ]
    )
    db.add(
        AiVisibilityPrompt(
            id="avp-1",
            tenant_id=user_id,
            channel_id="loc-ch-1",
            title="Best burger",
            prompt_text="best burger in town",
            normalized_prompt_hash="a" * 64,
            intent="custom",
            is_active=True,
            created_by=user_id,
        )
    )
    db.add_all(
        [
            AiVisibilityQuerySet(
                id="avq-1",
                tenant_id=user_id,
                channel_id="loc-ch-1",
                version=1,
                status="completed",
                depth="quick",
                total_questions=3,
                completed_questions=3,
                failed_questions=0,
                created_at=now - timedelta(hours=2),
            ),
            AiVisibilityRun(
                id="avr-1",
                tenant_id=user_id,
                channel_id="loc-ch-1",
                prompt_id="avp-1",
                prompt_snapshot="best burger in town",
                locale="en",
                research_depth="quick",
                status="completed",
                mentioned=True,
                cited=True,
                recommended=True,
                incorrect=False,
                validation_status="validated",
                source_count=3,
                validated_claim_count=2,
                created_at=now - timedelta(hours=1),
                completed_at=now - timedelta(minutes=50),
            ),
        ]
    )
    db.add(
        LocationReport(
            id="rep-1",
            tenant_id=user_id,
            channel_id="loc-ch-1",
            month=date(2026, 12, 1),
            version=1,
            status="ready",
            size_bytes=2048,
            metrics={
                "branch": {"name": "Main Branch"},
                "health": {"score": 78, "grade": "B"},
                "reviews": {"count": 12, "avg_rating": 4.2},
                "messaging": {"messages_in": 30},
                "next_steps": [{"fix": "Add weekend hours"}],
            },
            created_at=now,
        )
    )
    db.add(
        MetaConnection(
            id="mc-1",
            tenant_id=user_id,
            provider="instagram",
            status="active",
            access_token_encrypted=encrypt_credential("meta-token"),
            token_expires_at=now + timedelta(days=30),
            last_validated_at=now,
            scopes=["instagram_basic"],
        )
    )
    db.add(
        MetaAsset(
            id="ma-1",
            tenant_id=user_id,
            connection_id="mc-1",
            provider="instagram",
            asset_type="ig_account",
            external_asset_id="ig-1",
            name="Test Insta",
            username="test_insta",
            active=True,
            status="connected",
            asset_metadata={},
        )
    )
    db.add(
        PosConnection(
            id="pos-1",
            tenant_id=user_id,
            provider="foodics",
            business_id="biz-1",
            business_name="Test Burgers POS",
            access_token="token",
            scopes=[],
            status="active",
            last_sync_at=now,
            metadata_json={},
        )
    )
    db.add_all(
        [
            PosBranchLink(
                id="pbl-1",
                connection_id="pos-1",
                foodics_branch_id="br-1",
                foodics_branch_name="Main Branch",
                channel_id="loc-ch-1",
            ),
            PosBranchLink(
                id="pbl-2",
                connection_id="pos-1",
                foodics_branch_id="br-2",
                foodics_branch_name="Second Branch",
                channel_id=None,
            ),
        ]
    )
    db.add(
        CatalogItem(
            id="cat-1",
            tenant_id=user_id,
            name="Chicken Burger",
            price=20.0,
            currency="SAR",
            in_stock=True,
            active=True,
        )
    )
    db.add(
        PosProductLink(
            id="ppl-1",
            connection_id="pos-1",
            foodics_product_id="prod-1",
            catalog_item_id="cat-1",
            foodics_category="Burgers",
        )
    )
    db.add(
        PosOrder(
            id="po-1",
            connection_id="pos-1",
            foodics_order_id="ord-1",
            reference="REF-1",
            number="101",
            branch_id="br-1",
            branch_name="Main Branch",
            status="closed",
            delivery_status="delivered",
            total_price=55.5,
            business_date=today.isoformat(),
            customer_id="cust-1",
            customer_phone_hash=contact_hash,
            items=[
                {"name": "Chicken Burger", "quantity": 2, "total_price": 40.0},
                {"name": "Fries", "quantity": 1, "total_price": 15.5},
            ],
            opened_at=now.isoformat(),
            closed_at=(now + timedelta(minutes=30)).isoformat(),
        )
    )
    db.add(
        WhatsAppTemplate(
            id="wht-1",
            tenant_id=user_id,
            name="review_ask",
            language="en",
            category="utility",
            status="approved",
            body="Thanks for visiting! Please leave a review.",
            variables=0,
            last_synced_at=now,
        )
    )
    await db.commit()
    # Core insert bypasses the ChannelMessage ORM after_insert listener that
    # would upsert a twin ChannelThread for the seeded th-1 row.
    await db.execute(
        ChannelMessage.__table__.insert().values(
            id="msg-1",
            channel_id="ig-ch-1",
            platform_message_id="wamid-1",
            direction="inbound",
            contact_phone=contact,
            contact_phone_hash=contact_hash,
            contact_name="Nora",
            content=encrypt_message_content("Where is my order?") or "",
            content_type="text",
            status="delivered",
            handled_by="unknown",
            created_at=now - timedelta(minutes=20),
        )
    )
    await db.commit()


@pytest_asyncio.fixture
async def seeded(db, user_id, other_user_id):
    await _seed(db, user_id, other_user_id)
    return db


async def test_locations_integrations_team_alerts_and_brief(
    seeded, user_id, monkeypatch
):
    from app.modules.mcp_server.tools.locations import (
        sayvors_get_location_context,
        sayvors_list_alerts,
        sayvors_list_automations,
        sayvors_list_integrations,
        sayvors_list_team,
        sayvors_location_health,
        sayvors_today_brief,
    )
    from app.modules.mcp_server.tools.overview import sayvors_list_locations

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)

    async def _fake_cached_sections(channel, listing_id):
        return {
            "hours.regular": {"stage": "pending"},
            "name": {"stage": "rejected"},
        }

    monkeypatch.setattr(
        "app.modules.locations.google_status.cached_sections",
        _fake_cached_sections,
    )
    with _mcp_context(user_id):
        integrations = await sayvors_list_integrations()
        assert "Main Branch" in integrations
        assert "Test Insta" in integrations
        assert "Foodics POS" in integrations
        assert "Test Burgers POS" in integrations
        assert "Other Secret Branch" not in integrations
        only_ig = await sayvors_list_integrations(platform="instagram")
        assert "Test Insta" in only_ig and "Main Branch" not in only_ig
        assert "Foodics POS" not in only_ig

        from app.modules.analytics.review_requests import review_share_link

        expected_link = review_share_link(
            "loc-ch-1", user_id, "Main Branch"
        )
        assert expected_link and "/review/" in expected_link

        locations = await sayvors_list_locations()
        assert "Main Branch" in locations and "loc-1" in locations
        assert "br-1" in locations
        assert "Public review link" in locations
        assert expected_link in locations
        assert "/review/main-branch~" in locations
        assert "Other Secret Branch" not in locations
        assert "## Connected channels" in locations

        context = await sayvors_get_location_context("loc-1")
        assert "Main Branch" in context
        assert "verified" in context.lower()
        assert "br-1" in context
        assert expected_link in context
        assert "Recent review themes" in context
        assert "food" in context
        assert "Other Secret Branch" not in context
        assert "No location" in await sayvors_get_location_context("other-loc")

        health = await sayvors_location_health()
        assert "Main Branch" in health and "verified" in health.lower()
        assert "Google rejected image" in health
        assert "pending on Google review: hours.regular" in health
        assert "rejected by Google: name" in health
        assert "No location" in await sayvors_location_health("other-loc")

        alerts = await sayvors_list_alerts()
        assert "New 5-star review" in alerts
        unread = await sayvors_list_alerts(unread_only=True)
        assert "New 5-star review" in unread

        team = await sayvors_list_team()
        assert "Agent" in team
        assert "st***@example.com" in team
        assert "staff@example.com" not in team
        assert "Owner" in team
        assert f"assignee_id: {user_id}" in team
        assert "Assignee id" in team

        automations = await sayvors_list_automations()
        assert "approval=approval" in automations
        assert "Test Insta" in automations
        assert "dry_run=yes" in automations  # Facebook row
        fb_only = await sayvors_list_automations(location_id="loc-1")
        assert "Main Branch" in fb_only and "Test Insta" not in fb_only

        brief = await sayvors_today_brief()
        assert "Low-rating" in brief
        assert "Cold food" in brief
        assert "pending approval" in brief
        assert "Open tickets: 1 (0 overdue)" in brief
        assert "Cold order complaint" in brief
        assert "Review complaints needing attention: 1" in brief
        assert "Conversations waiting for a reply: 2" in brief
        assert "Where is my order?" in brief
        assert "Unread alerts: 1" in brief
        assert "Other Secret" not in brief


async def test_business_facts_default_is_grounded_and_dated(
    seeded, user_id, monkeypatch
):
    from app.modules.mcp_server.tools.overview import sayvors_business_facts

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _mcp_context(user_id):
        facts = await sayvors_business_facts()
        assert facts.startswith("# Business facts")
        assert "_As of " in facts
        assert "Test Burgers" in facts
        assert "Phone: +966500000000" in facts
        assert "Services offered: delivery, dine-in" in facts
        sliced = await sayvors_business_facts(topic="contact")
        assert "Phone: +966500000000" in sliced and "_As of " in sliced
        missing = await sayvors_business_facts(topic="hours")
        assert "No 'hours' facts are stored" in missing


async def test_review_read_tools(seeded, user_id, monkeypatch):
    from app.modules.mcp_server.tools.overview import (
        sayvors_list_reviews,
        sayvors_reviews_summary,
    )
    from app.modules.mcp_server.tools.reviews import (
        sayvors_get_review,
        sayvors_list_review_issues,
        sayvors_list_review_replies,
        sayvors_list_review_requests,
        sayvors_review_growth,
        sayvors_review_topics,
    )

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _mcp_context(user_id):
        reviews = await sayvors_list_reviews(limit=1)
        assert "Cold food" in reviews
        assert "next_cursor:" in reviews
        node = [line for line in reviews.splitlines() if "next_cursor:" in line][0]
        cursor = node.split("next_cursor:")[1].strip()
        page2 = await sayvors_list_reviews(limit=1, cursor=cursor)
        assert "Great burger" in page2 and "Cold food" not in page2
        assert "Invalid cursor" in await sayvors_list_reviews(cursor="bad!!")
        assert "Other tenant secret" not in await sayvors_list_reviews()
        low = await sayvors_list_reviews(max_rating=2)
        assert "Cold food" in low and "Great burger" not in low
        high = await sayvors_list_reviews(min_rating=5)
        assert "Great burger" in high and "Cold food" not in high
        replied = await sayvors_list_reviews(replied=True)
        assert "Great burger" in replied and "Cold food" not in replied
        negative = await sayvors_list_reviews(sentiment="negative")
        assert "Cold food" in negative and "Great burger" not in negative
        topic = await sayvors_list_reviews(topic="food")
        assert "Cold food" in topic and "Great burger" in topic
        search = await sayvors_list_reviews(query="burger")
        assert "Great burger" in search and "Cold food" not in search
        recent = await sayvors_list_reviews(days=1)
        assert "Cold food" in recent and "Great burger" not in recent
        assert "No reviews" in await sayvors_list_reviews(max_rating=1)
        assert "No reviews match" in await sayvors_list_reviews(location_id="loc-2")
        assert "No location" in await sayvors_list_reviews(location_id="other-loc")

        detail = await sayvors_get_review("rev-1")
        assert "Cold food and slow service" in detail
        assert "pending_approval" in detail
        assert "RI-100" in detail
        assert "Handoff code: active" in detail
        assert "Chicken Burger" in detail
        # Google resource id resolves to the same review
        by_google = await sayvors_get_review(
            "accounts/g/locations/loc-1/reviews/r1"
        )
        assert "Cold food" in by_google
        assert "not found" in await sayvors_get_review("missing-review")
        assert "not found" in await sayvors_get_review(
            "accounts/g/locations/other/reviews/x1"
        )

        summary = await sayvors_reviews_summary(days=30)
        assert "Reviews: 2" in summary and "Average rating: 3.50" in summary
        assert "Vs prior 30 days" in summary
        assert "Top problems" in summary and "cold food" in summary
        assert "Average rating:" in await sayvors_reviews_summary(days=1)
        assert "No location" in await sayvors_reviews_summary(location_id="nope")
        assert "No reviews" in await sayvors_reviews_summary(days=1, location_id="loc-2")

        topics = await sayvors_review_topics(days=30)
        assert "Reviews analysed: 2" in topics
        assert "food" in topics
        assert "cold food" in topics
        assert "Δ vs prior" in topics
        assert "No location" in await sayvors_review_topics(location_id="nope")

        replies = await sayvors_list_review_replies()
        assert "rr-1" in replies and "pending_approval" in replies
        assert "Sorry about the cold food" in replies
        failed = await sayvors_list_review_replies(status="failed")
        assert "No review replies match" in failed
        assert "status must be one of" in await sayvors_list_review_replies(status="weird")
        assert "Invalid cursor" in await sayvors_list_review_replies(cursor="bad!!")

        growth = await sayvors_review_growth(days=30)
        assert "Requests recorded: 1" in growth
        assert "reviewed 1 (100.0%)" in growth
        assert "Autumn asks" in growth
        assert "By channel" in growth and "By trigger" in growth and "By location" in growth
        assert "Main Branch" in growth
        assert "No review requests" in await sayvors_review_growth(location_id="loc-2")
        assert "No location" in await sayvors_review_growth(location_id="nope")

        requests = await sayvors_list_review_requests(days=30)
        assert "***0001" in requests and "+966500000001" not in requests
        assert "Autumn asks" in requests and "reviewed" in requests
        assert "No review requests match" in await sayvors_list_review_requests(
            status="failed"
        )
        assert "Invalid cursor" in await sayvors_list_review_requests(cursor="bad")

        issues = await sayvors_list_review_issues()
        assert "RI-100" in issues and "Cold food complaint" in issues
        assert "Handoff" in issues and "active" in issues
        assert "No review issues" in await sayvors_list_review_issues(status="resolved")
        assert "status must be" in await sayvors_list_review_issues(status="bad")
        assert "Invalid cursor" in await sayvors_list_review_issues(cursor="bad")


async def test_inbox_lead_template_and_ticket_tools(seeded, user_id, monkeypatch):
    from app.modules.mcp_server.tools.inbox import (
        sayvors_get_conversation,
        sayvors_get_ticket,
        sayvors_inbox_summary,
        sayvors_list_conversations,
        sayvors_list_leads,
        sayvors_list_message_templates,
    )
    from app.modules.mcp_server.tools.overview import sayvors_list_tickets

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _mcp_context(user_id):
        inbox = await sayvors_inbox_summary(days=7)
        assert "Messages: 16 in · 11 out" in inbox
        assert "AI handled: 5 outbound" in inbox
        assert "Mentions: 1 in window" in inbox
        assert "Leads pipeline:" in inbox
        assert "Test Insta" in inbox and "1500" in inbox
        assert "9999" not in inbox and "Other Secret Branch" not in inbox
        only_ig = await sayvors_inbox_summary(channel_id="ig-ch-1")
        assert "Test Insta" in only_ig and "Test WhatsApp" not in only_ig
        assert "No channel" in await sayvors_inbox_summary(channel_id="nope")
        assert "No messaging channels match" in await sayvors_inbox_summary(platform="linkedin")

        conversations = await sayvors_list_conversations(limit=1)
        assert "th-1" in conversations
        assert "966500000002" not in conversations
        assert "next_cursor:" in conversations
        cursor = conversations.split("next_cursor:")[1].strip().splitlines()[0]
        page2 = await sayvors_list_conversations(limit=1, cursor=cursor)
        assert "th-2" in page2 and "th-1" not in page2
        assert "Invalid cursor" in await sayvors_list_conversations(cursor="bad")
        ig_threads = await sayvors_list_conversations(platform="instagram")
        assert "instagram" in ig_threads and "th-1" in ig_threads
        assert "th-2" not in ig_threads and "facebook" not in ig_threads
        human = await sayvors_list_conversations(mode="human")
        assert "th-2" in human and "th-1" not in human
        assert "th-1" in await sayvors_list_conversations(unread_only=True)
        assert "th-1" in await sayvors_list_conversations(category="complaint")
        assert "th-1" in await sayvors_list_conversations(priority="high")

        convo = await sayvors_get_conversation(thread_id="th-1")
        assert "Where is my order?" in convo
        assert "Customer asked about a late order." in convo
        assert "WA-100" in convo
        assert "24h reply window: open" in convo
        assert "Nora" in convo
        assert "933" not in convo  # raw phone digits do not appear
        assert "Where is my order?" in await sayvors_get_conversation(
            channel_id="ig-ch-1", contact="966500000002"
        )
        assert "not found" in await sayvors_get_conversation(thread_id="nope")
        assert "not found" in await sayvors_get_conversation(
            channel_id="fb-ch-1", contact="966500000002"
        )
        assert "no lead" in (await sayvors_get_conversation(thread_id="th-2")).lower()

        leads = await sayvors_list_leads()
        assert "WA-100" in leads and "qualified" in leads
        assert "***0002" in leads and "966500000002" not in leads
        assert "Wants catering" in leads
        assert "No leads match" in await sayvors_list_leads(stage="lost")
        assert "No leads match" in await sayvors_list_leads(priority="normal")
        assert "WA-100" in await sayvors_list_leads(priority="important")
        assert "WA-100" in await sayvors_list_leads(
            due_before=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        )
        assert "due_before must be" in await sayvors_list_leads(due_before="not-a-date")

        templates = await sayvors_list_message_templates()
        assert "review_ask" in templates and "approved" in templates
        assert "No WhatsApp templates" in await sayvors_list_message_templates(
            status="rejected"
        )

        ticket = await sayvors_get_ticket("tk-1")
        assert "Cold order complaint" in ticket
        assert "My order arrived cold and late." in ticket
        assert "Overdue: no" in ticket
        assert "not found" in await sayvors_get_ticket("missing")

        tickets = await sayvors_list_tickets()
        assert "Cold order complaint" in tickets and "tk-1" in tickets
        assert "Main Branch" in tickets
        assert "No tickets (open)" in await sayvors_list_tickets(severity="low")
        assert "Cold order complaint" in await sayvors_list_tickets(
            channel_id="loc-ch-1", severity="high", overdue_only=False
        )
        assert "No tickets (open)" in await sayvors_list_tickets(overdue_only=True)
        assert "Invalid cursor" in await sayvors_list_tickets(cursor="bad")


async def test_social_insights_and_report_tools(seeded, user_id, monkeypatch):
    from app.modules.mcp_server.tools.insights import (
        sayvors_ai_visibility,
        sayvors_compare_benchmark,
        sayvors_get_report,
        sayvors_google_performance,
    )
    from app.modules.mcp_server.tools.overview import sayvors_list_reports
    from app.modules.mcp_server.tools.social import (
        sayvors_list_comments,
        sayvors_list_mentions,
        sayvors_list_posts,
        sayvors_social_overview,
    )

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)

    class _FakeIgAdapter:
        async def get_recent_posts(self, ig_id, token, limit=12, comment_limit=20):
            assert ig_id == "ig-1"
            assert token == "meta-token"
            return [
                {
                    "id": "ig-media-1",
                    "caption": "Fresh burger today",
                    "media_type": "IMAGE",
                    "like_count": 7,
                    "comments_count": 2,
                    "permalink": "https://instagram.com/p/abc",
                    "timestamp": "2026-12-17T10:00:00+0000",
                }
            ]

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter",
        lambda provider: _FakeIgAdapter(),
    )

    with _mcp_context(user_id):
        social = await sayvors_social_overview(days=30)
        assert "Test Insta" in social and "1500" in social
        assert "Mentions" in social and "Test X" in social
        assert "9999" not in social and "Other Secret Branch" not in social
        ig_social = await sayvors_social_overview(platform="instagram")
        assert "Test Insta" in ig_social and "Test X" not in ig_social
        assert "No social/messaging accounts match" in await sayvors_social_overview(
            platform="linkedin"
        )
        assert "No channel" in await sayvors_social_overview(channel_id="nope")

        google_posts = await sayvors_list_posts(platform="google")
        assert "Weekend burger offer" in google_posts and "42" in google_posts
        assert "Failed promo" in google_posts
        filtered_posts = await sayvors_list_posts(platform="google", status="failed")
        assert "Failed promo" in filtered_posts and "Weekend burger offer" not in filtered_posts
        loc_posts = await sayvors_list_posts(platform="google", location_id="loc-1")
        assert "Weekend burger offer" in loc_posts
        assert "No Google posts match" in await sayvors_list_posts(
            platform="google", location_id="loc-2"
        )
        assert "No Google posts match" in await sayvors_list_posts(
            platform="google", status="draft"
        )
        assert "No location" in await sayvors_list_posts(
            platform="google", location_id="nope"
        )
        assert "No Google posts match" in await sayvors_list_posts(
            platform="google", days=1, status="draft"
        )
        ig_posts = await sayvors_list_posts(
            platform="instagram", channel_id="ig-ch-1"
        )
        assert "Fresh burger today" in ig_posts and "ig-media-1" in ig_posts
        assert "No instagram channel" in await sayvors_list_posts(
            platform="instagram", channel_id="fb-ch-1"
        )
        x_posts = await sayvors_list_posts(platform="x")
        assert "paid" in x_posts and "sayvors_list_mentions" in x_posts
        assert "platform must be" in await sayvors_list_posts(platform="tiktok")

        comments = await sayvors_list_comments()
        assert "Is this halal?" in comments
        assert "cm-1" in comments and "reply/done" in comments
        assert "No comments match" in await sayvors_list_comments(direction="outbound")
        assert "No comments match" in await sayvors_list_comments(hidden=True)
        assert "Is this halal?" in await sayvors_list_comments(platform="instagram")
        assert "No comments match" in await sayvors_list_comments(platform="x")
        assert "Invalid cursor" in await sayvors_list_comments(cursor="bad")

        mentions = await sayvors_list_mentions()
        assert "Loved the burger @sayvors" in mentions
        assert "Thanks so much!" in mentions and "xm-1" in mentions
        assert "No X mentions match" in await sayvors_list_mentions(status="sent")
        assert "Loved the burger" in await sayvors_list_mentions(decision="reply")
        assert "No X mentions match" in await sayvors_list_mentions(decision="like")
        assert "Invalid cursor" in await sayvors_list_mentions(cursor="bad")

        perf = await sayvors_google_performance(location_id="loc-1", days=30)
        assert "Maps impressions (desktop)" in perf
        assert "100" in perf and "50" in perf and "10" in perf
        assert "burger" in perf and "25" in perf
        assert "+25.0%" in perf  # desktop 80 -> 100
        assert "No location" in await sayvors_google_performance(location_id="nope")

        bench = await sayvors_compare_benchmark()
        assert "Main Branch" in bench and "Peer Burger" in bench
        assert "saved peer" in bench and "monthly rollup 2026-12-01" in bench
        assert "4.30" in bench and "80.0%" in bench
        assert "No saved competitors" not in bench
        assert "Main Branch" in await sayvors_compare_benchmark(location_id="loc-1")
        assert "No location" in await sayvors_compare_benchmark(location_id="nope")

        ai = await sayvors_ai_visibility("loc-1", days=30)
        assert "does NOT measure direct" in ai
        assert "Mention rate: 100.0%" in ai
        assert "Citation rate: 100.0%" in ai
        assert "Recommendation rate: 100.0%" in ai
        assert "Version 1" in ai and "best burger in town" in ai
        assert "No location" in await sayvors_ai_visibility("nope")
        # A non-Google channel id is not a valid location reference
        assert "No location" in await sayvors_ai_visibility("ig-ch-1")

        reports = await sayvors_list_reports()
        assert "2026-12" in reports and "Main Branch" in reports
        assert "rep-1" in reports
        assert "All locations" not in reports
        by_loc = await sayvors_list_reports(location_id="loc-1")
        assert "rep-1" in by_loc and "Main Branch" in by_loc
        by_month = await sayvors_list_reports(month="2026-12")
        assert "rep-1" in by_month
        assert "No monthly reports yet" in await sayvors_list_reports(month="2020-01")
        assert "month must be" in await sayvors_list_reports(month="December")
        assert "No location" in await sayvors_list_reports(location_id="nope")

        report = await sayvors_get_report("rep-1")
        assert "Monthly report — 2026-12" in report
        assert "Profile health" in report and "78" in report
        assert "Add weekend hours" in report
        assert "not found" in await sayvors_get_report("missing")


async def test_foodics_read_tools(seeded, user_id, monkeypatch):
    from app.modules.mcp_server.tools.foodics import (
        sayvors_foodics_branches,
        sayvors_foodics_menu,
        sayvors_foodics_summary,
        sayvors_order_context,
        sayvors_order_lookup,
    )

    _factory(seeded, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _mcp_context(user_id):
        summary = await sayvors_foodics_summary(days=7)
        assert "Today: 1 orders" in summary
        assert "Live queue (unclosed orders): 0" in summary
        assert "Chicken Burger" in summary and "Fries" in summary
        assert "Scope: workspace-wide" in summary
        branch_summary = await sayvors_foodics_summary(location_id="loc-1")
        assert "branch-mapped to Main Branch" in branch_summary
        assert "Today: 1 orders" in branch_summary
        assert "no Foodics branch mapping" in await sayvors_foodics_summary(
            location_id="loc-2"
        )
        assert "No location" in await sayvors_foodics_summary(location_id="nope")

        menu = await sayvors_foodics_menu()
        assert "Chicken Burger" in menu and "Burgers" in menu
        assert "20.00" in menu and "SAR" in menu
        filtered = await sayvors_foodics_menu(query="Chicken")
        assert "Chicken Burger" in filtered
        assert "No synced menu products" in await sayvors_foodics_menu(query="zzz")
        assert "No location" in await sayvors_foodics_menu(location_id="nope")

        branches = await sayvors_foodics_branches()
        assert "br-1" in branches and "Main Branch" in branches
        assert "loc-ch-1" in branches and "br-2" in branches and "Second Branch" in branches

        order = await sayvors_order_lookup("ord-1")
        assert "REF-1" in order and "55.50" in order
        assert "2x Chicken Burger" in order and "1x Fries" in order
        assert "Status: closed · Delivery: delivered" in order
        assert "cust-1" not in order
        assert "Order 'REF-1' not found" not in order
        assert "REF-1" in await sayvors_order_lookup("REF-1")
        assert "not found" in await sayvors_order_lookup("missing-order")

        context = await sayvors_order_context(review_id="rev-1")
        assert "Chicken Burger" in context
        assert "not confirmed customer identity" in context
        assert "Cold food and slow service" not in context  # order context only
        assert "not found" in await sayvors_order_context(review_id="missing")
        ticket_ctx = await sayvors_order_context(ticket_id="tk-1")
        assert "Chicken Burger" in ticket_ctx
        assert "not found" in await sayvors_order_context(ticket_id="missing")
        contact_ctx = await sayvors_order_context(
            channel_id="ig-ch-1", contact="966500000002"
        )
        assert "hash" in contact_ctx.lower()
        assert "Chicken Burger" in contact_ctx
        assert "cust-1" not in contact_ctx
        assert "at least 6 digits" in await sayvors_order_context(
            channel_id="ig-ch-1", contact="abc"
        )
        loc_ctx = await sayvors_order_context(location_id="loc-1", days=7)
        assert "Chicken Burger" in loc_ctx
        assert "no Foodics branch mapping" in await sayvors_order_context(
            location_id="loc-2"
        )
        assert "No location" in await sayvors_order_context(location_id="nope")
        assert "Provide one hint" in await sayvors_order_context()


async def test_foodics_not_connected_state(db, user_id, monkeypatch):
    from app.modules.mcp_server.tools.foodics import (
        sayvors_foodics_branches,
        sayvors_foodics_menu,
        sayvors_foodics_summary,
        sayvors_order_context,
        sayvors_order_lookup,
    )

    _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    with _mcp_context(user_id):
        for call in (
            sayvors_foodics_summary(),
            sayvors_foodics_menu(),
            sayvors_foodics_branches(),
            sayvors_order_lookup("ord-1"),
            sayvors_order_context(review_id="rev-1"),
        ):
            out = await call
            assert "Foodics is not connected" in out
