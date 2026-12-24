"""MCP chart visualization: renderer, curated datasets, artifacts, wire content."""
from __future__ import annotations

import base64
import io
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image
from sqlalchemy import select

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
def _mcp_ctx(tenant: str, *, scopes=None, channel_scope=None):
    from app.modules.mcp_server import auth

    tenant_token = auth._current_tenant.set(tenant)
    scopes_token = auth._current_scopes.set(
        frozenset(scopes) if scopes is not None else None
    )
    scope_token = auth._current_channel_scope.set(
        frozenset(channel_scope) if channel_scope is not None else None
    )
    credential_token = auth._current_credential.set(
        auth.McpCredential(kind="pat", credential_id="tok-chart-test")
    )
    try:
        yield
    finally:
        auth._current_credential.reset(credential_token)
        auth._current_channel_scope.reset(scope_token)
        auth._current_scopes.reset(scopes_token)
        auth._current_tenant.reset(tenant_token)


async def _seed_charts(db, user_id: str):
    from app.modules.analytics.models import LocationDailyMetric, ReviewInsight
    from app.modules.channels.models import Channel
    from app.modules.local_rank.models import LocalRankRun
    from app.modules.tickets.models import Ticket

    now = datetime.now(UTC)
    today = now.date()
    db.add_all(
        [
            Channel(
                id="chart-ch-a",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="chart-acct-a",
                listing_key="chart-loc-a",
                display_name="Al Malqa",
                status="active",
                metadata_json='{"location_id":"chart-loc-a","place_id":"place-a"}',
            ),
            Channel(
                id="chart-ch-b",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="chart-acct-b",
                listing_key="chart-loc-b",
                display_name="Makkah",
                status="active",
                metadata_json='{"location_id":"chart-loc-b","place_id":"place-b"}',
            ),
            Channel(
                id="chart-ch-c",
                user_id=user_id,
                platform="google_reviews",
                platform_user_id="chart-acct-c",
                listing_key="chart-loc-c",
                display_name="Dammam",
                status="active",
                metadata_json='{"location_id":"chart-loc-c"}',
            ),
            LocationDailyMetric(
                id="chart-metric-a1",
                user_id=user_id,
                channel_id="chart-ch-a",
                date=today - timedelta(days=1),
                reviews_count=2,
                avg_rating=4.5,
                impressions_maps_desktop=10,
                impressions_maps_mobile=20,
                direction_requests=4,
                website_clicks=1,
                call_clicks=1,
            ),
            LocationDailyMetric(
                id="chart-metric-a2",
                user_id=user_id,
                channel_id="chart-ch-a",
                date=today,
                reviews_count=1,
                avg_rating=5.0,
                impressions_maps_desktop=12,
                impressions_maps_mobile=25,
                direction_requests=6,
                website_clicks=2,
                call_clicks=0,
            ),
            LocationDailyMetric(
                id="chart-metric-b1",
                user_id=user_id,
                channel_id="chart-ch-b",
                date=today,
                reviews_count=1,
                avg_rating=4.0,
                impressions_maps_desktop=99,
                impressions_maps_mobile=0,
                direction_requests=99,
                website_clicks=99,
                call_clicks=99,
            ),
            ReviewInsight(
                id="chart-rev-a1",
                user_id=user_id,
                channel_id="chart-ch-a",
                review_id="chart-review-a1",
                rating=5,
                review_text="Great",
                reviewer_name="A",
                sentiment="positive",
            ),
            ReviewInsight(
                id="chart-rev-a2",
                user_id=user_id,
                channel_id="chart-ch-a",
                review_id="chart-review-a2",
                rating=4,
                review_text="Good",
                reviewer_name="B",
                sentiment="positive",
            ),
            ReviewInsight(
                id="chart-rev-a3",
                user_id=user_id,
                channel_id="chart-ch-a",
                review_id="chart-review-a3",
                rating=2,
                review_text="Slow",
                reviewer_name="C",
                sentiment="negative",
            ),
            ReviewInsight(
                id="chart-rev-b1",
                user_id=user_id,
                channel_id="chart-ch-b",
                review_id="chart-review-b1",
                rating=5,
                review_text="Great",
                reviewer_name="D",
                sentiment="positive",
            ),
            Ticket(
                id="chart-ticket-1",
                tenant_id=user_id,
                channel_id="chart-ch-a",
                source="manual",
                source_ref="chart-ticket-ref-1",
                subject="Ticket",
                body="encrypted",
                severity="high",
                status="open",
                sla_due_at=now + timedelta(hours=2),
                created_at=now,
            ),
            Ticket(
                id="chart-ticket-2",
                tenant_id=user_id,
                channel_id="chart-ch-a",
                source="manual",
                source_ref="chart-ticket-ref-2",
                subject="Ticket 2",
                body="encrypted",
                severity="low",
                status="resolved",
                sla_due_at=now,
                created_at=now,
            ),
            LocalRankRun(
                id="chart-rank-1",
                tenant_id=user_id,
                channel_id="chart-ch-a",
                keyword="coffee near me",
                grid_size=3,
                points=[
                    {"row": 0, "col": 0, "rank": 1},
                    {"row": 1, "col": 1, "rank": 3},
                    {"row": 2, "col": 2, "rank": None},
                ],
                created_at=now,
            ),
        ]
    )
    await db.commit()


async def test_renderer_all_chart_types_and_auto_selection():
    from app.modules.mcp_server.charts import ChartError, parse_chart_data, render_chart

    as_of = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    cases = [
        ("line", {"labels": ["Nov 1", "Nov 2", "Nov 3"], "series": [{"name": "Views", "values": [1, 3, 2]}]}),
        ("bar", {"labels": ["A", "B"], "series": [{"name": "Reviews", "values": [4, 7]}]}),
        ("stacked_bar", {"labels": ["A", "B"], "series": [{"name": "P", "values": [4, 2]}, {"name": "N", "values": [1, 2]}]}),
        ("area", {"labels": ["Nov 1", "Nov 2"], "series": [{"name": "Calls", "values": [1, 2]}]}),
        ("scatter", {"points": [{"x": 1, "y": 2}, {"x": 2, "y": 4}]}),
        ("donut", {"labels": ["Positive", "Negative"], "series": [{"name": "Reviews", "values": [5, 1]}]}),
        ("heatmap", {"matrix": [[1, 2], [3, 4]], "row_labels": ["R1", "R2"], "col_labels": ["C1", "C2"]}),
        ("kpi", {"labels": ["Total"], "series": [{"name": "Reviews", "values": [13]}]}),
    ]
    for chart_type, data in cases:
        parsed = parse_chart_data(chart_type=chart_type, data=data, title="Test")
        assert parsed.chart_type == chart_type
        png = render_chart(parsed, as_of=as_of)
        assert png.startswith(b"\x89PNG")
        image = Image.open(io.BytesIO(png))
        assert image.size == (1200, 750)
        # Deterministic for identical input + timestamp.
        assert png == render_chart(parsed, as_of=as_of)

    auto_line = parse_chart_data(
        chart_type="auto",
        data={"labels": ["2026-01", "2026-02"], "series": [{"name": "X", "values": [1, 2]}]},
    )
    assert auto_line.chart_type == "line"
    auto_bar = parse_chart_data(
        chart_type="auto",
        data={"labels": ["A", "B"], "series": [{"name": "X", "values": [1, 2]}]},
    )
    assert auto_bar.chart_type == "bar"
    auto_points = parse_chart_data(
        chart_type="auto", data={"points": [{"x": 1, "y": 2}]}
    )
    assert auto_points.chart_type == "scatter"

    with pytest.raises(ChartError):
        parse_chart_data(chart_type="pie", data={"labels": ["A"], "series": [{"name": "X", "values": [-1]}]})
    with pytest.raises(ChartError):
        parse_chart_data(
            chart_type="bar",
            data={"labels": ["A", "B"], "series": [{"name": "X", "values": [1]}]},
        )


async def test_create_chart_custom_data_stores_artifact_and_serves_signed_url(
    client, db, user_id, monkeypatch, tmp_path
):
    from app.config import settings
    from app.modules.mcp_server.models import McpChartArtifact
    from app.modules.mcp_server.server import mcp
    from app.modules.mcp_server.tooling import ImageText

    _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    monkeypatch.setattr("app.core.storage._docs_backend", lambda: "local")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    with _mcp_ctx(user_id):
        from app.modules.mcp_server.tools.charts import sayvors_create_chart

        direct = await sayvors_create_chart(
            chart_type="bar",
            title="Reviews by month",
            subtitle="Al Malqa",
            data={
                "labels": ["Oct", "Nov"],
                "series": [{"name": "Reviews", "values": [4, 7]}],
            },
        )
        assert isinstance(direct, ImageText)
        assert direct.images and direct.images[0][0] == "image/png"
        assert direct.images[0][1].startswith(b"\x89PNG")
        data = direct.structured_content
        assert data["chart_type"] == "bar"
        assert data["has_image"] is True
        assert data["labels"] == ["Oct", "Nov"]
        assert "Reviews by month" in str(direct)
        assert "Oct" in str(direct) and "7" in str(direct)
        assert data["links"]["dashboard"].endswith("/dashboard/analytics")
        assert data["artifact_url"] and "/api/v1/mcp/charts/" in data["artifact_url"]

        row = (
            await db.execute(
                select(McpChartArtifact).where(McpChartArtifact.id == data["chart_id"])
            )
        ).scalar_one()
        assert row.tenant_id == user_id
        assert row.byte_size == len(direct.images[0][1])

        # MCP tool call carries TextContent + ImageContent + structuredContent.
        result = await mcp.call_tool(
            "sayvors_create_chart",
            {
                "chart_type": "line",
                "title": "Wire chart",
                "data": {
                    "labels": ["A", "B"],
                    "series": [{"name": "S", "values": [1, 2]}],
                },
            },
        )
        assert result.is_error is False
        blocks = result.content
        assert any(getattr(block, "type", None) == "text" for block in blocks)
        image_blocks = [block for block in blocks if getattr(block, "type", None) == "image"]
        assert len(image_blocks) == 1
        assert image_blocks[0].mime_type == "image/png"
        raw = base64.b64decode(image_blocks[0].data)
        assert raw.startswith(b"\x89PNG")
        assert result.structured_content["has_image"] is True

        # Signed URL serves the stored PNG; tampering is rejected.
        parsed = urlsplit(data["artifact_url"])
        response = client.get(f"{parsed.path}?{parsed.query}")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/png"
        assert response.content.startswith(b"\x89PNG")
        qs = parse_qs(parsed.query)
        tampered = f"{parsed.path}?exp={qs['exp'][0]}&sig={'0' * len(qs['sig'][0])}"
        assert client.get(tampered).status_code == 403
        assert client.get(f"{parsed.path}?exp={qs['exp'][0]}&sig=bad").status_code == 403

        # Validation errors return readable text, never an image/exception.
        bad = await sayvors_create_chart(
            chart_type="pie",
            data={"labels": ["A"], "series": [{"name": "X", "values": [-1]}]},
        )
        assert isinstance(bad, str)
        assert bad.startswith("Chart not created:")

        # Artifact cap returns the inline image without storing another file.
        monkeypatch.setattr(settings, "MCP_CHART_MAX_PER_TENANT", 1)
        capped = await sayvors_create_chart(
            chart_type="bar",
            data={"labels": ["A"], "series": [{"name": "X", "values": [1]}]},
        )
        assert isinstance(capped, ImageText)
        assert capped.structured_content["artifact_url"] is None
        assert capped.structured_content["has_image"] is True


async def test_curated_datasets_are_tenant_and_channel_scoped(
    db, user_id, monkeypatch, tmp_path
):
    from app.config import settings
    from app.modules.mcp_server.tooling import ImageText
    from app.modules.mcp_server.tools.charts import sayvors_create_chart

    _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    monkeypatch.setattr("app.core.storage._docs_backend", lambda: "local")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    await _seed_charts(db, user_id)

    with _mcp_ctx(user_id):
        performance = await sayvors_create_chart(
            dataset="google_performance", location_id="chart-ch-a", days=7
        )
        assert isinstance(performance, ImageText)
        perf_data = performance.structured_content
        assert perf_data["chart_type"] == "line"
        assert "Al Malqa" in (perf_data["subtitle"] or "")
        impressions = next(
            s for s in perf_data["series"] if s["name"] == "Maps impressions"
        )
        assert impressions["values"][-1] == 37  # 12 + 25 for today
        assert impressions["values"][-2] == 30  # 10 + 20 for yesterday
        assert None in impressions["values"]  # unsynced days are gaps, not zero
        assert 99 not in impressions["values"]  # branch B excluded
        assert "synced through" in perf_data["source"]

        reviews = await sayvors_create_chart(
            dataset="reviews_over_time", location_id="chart-ch-a", days=7
        )
        assert isinstance(reviews, ImageText)
        assert reviews.structured_content["chart_type"] == "line"
        assert sum(reviews.structured_content["series"][0]["values"]) == 3
        assert "live rows" in reviews.structured_content["source"]

        rating = await sayvors_create_chart(
            dataset="reviews_over_time",
            location_id="chart-ch-a",
            days=7,
            metric="rating",
        )
        assert isinstance(rating, ImageText)
        assert rating.structured_content["unit"] == "/ 5"

        sentiment = await sayvors_create_chart(
            dataset="review_sentiment", location_id="chart-ch-a", days=30
        )
        assert isinstance(sentiment, ImageText)
        assert sentiment.structured_content["chart_type"] == "donut"
        assert sentiment.structured_content["series"][0]["values"] == [2, 0, 1]

        tickets = await sayvors_create_chart(
            dataset="tickets_by_status", location_id="chart-ch-a", days=30
        )
        assert isinstance(tickets, ImageText)
        assert tickets.structured_content["chart_type"] == "bar"
        assert set(tickets.structured_content["labels"]) == {"Open", "Resolved"}

        compare = await sayvors_create_chart(dataset="location_comparison", days=30)
        assert isinstance(compare, ImageText)
        rows = dict(
            zip(
                compare.structured_content["labels"],
                compare.structured_content["series"][0]["values"],
            )
        )
        assert rows["Al Malqa"] == 3
        assert rows["Makkah"] == 1
        assert rows["Dammam (unverified)"] == 0
        assert "1 location(s) not verified" in (compare.structured_content["subtitle"] or "")

        rank = await sayvors_create_chart(
            dataset="local_rank_grid", location_id="chart-ch-a"
        )
        assert isinstance(rank, ImageText)
        assert rank.structured_content["chart_type"] == "heatmap"
        assert rank.structured_content["matrix"][0][0] == 1.0

        # An all-empty/partial rank run explains why there is no heatmap.
        from app.modules.local_rank.models import LocalRankRun

        run = await db.get(LocalRankRun, "chart-rank-1")
        run.status = "partial"
        run.keyword = "coffe shop near me"
        run.points = [
            {"row": 0, "col": 0, "rank": None, "error": "provider miss"},
            {"row": 1, "col": 1, "rank": None},
        ]
        await db.commit()
        failed_rank = await sayvors_create_chart(
            dataset="local_rank_grid", location_id="chart-ch-a"
        )
        assert isinstance(failed_rank, str)
        assert failed_rank.startswith("Chart not created:")
        assert "no ranked points" in failed_rank
        assert "coffe shop near me" in failed_rank
        assert "partial" in failed_rank
        assert "failed point" in failed_rank

        # A branch-scoped credential cannot chart another branch or fall back
        # to workspace-wide data.
        with _mcp_ctx(user_id, channel_scope={"chart-ch-b"}):
            denied = await sayvors_create_chart(
                dataset="google_performance", location_id="chart-ch-a", days=7
            )
            assert isinstance(denied, str)
            assert denied.startswith("Chart not created:")
            own = await sayvors_create_chart(dataset="google_performance", days=7)
            assert isinstance(own, ImageText)
            own_impressions = next(
                s for s in own.structured_content["series"] if s["name"] == "Maps impressions"
            )
            assert 99 in own_impressions["values"]
            assert 37 not in own_impressions["values"]


async def test_chart_artifact_retention_cleanup(db, user_id, monkeypatch, tmp_path):
    from app.config import settings
    from app.modules import retention
    from app.modules.mcp_server.chart_store import store_chart_artifact
    from app.modules.mcp_server.models import McpChartArtifact

    factory = _factory(db, monkeypatch)
    monkeypatch.setattr(retention, "async_session", factory)
    monkeypatch.setattr("app.core.storage._docs_backend", lambda: "local")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    artifact, _url = await store_chart_artifact(
        db,
        user_id,
        png=b"\x89PNG\r\n\x1a\ncleanup-test",
        width=1200,
        height=750,
        chart_type="bar",
        title="Cleanup",
    )
    assert artifact is not None
    path = tmp_path / artifact.storage_bucket / artifact.storage_filename
    assert path.exists()
    artifact.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db.commit()

    deleted = await retention.cleanup_mcp_chart_artifacts()
    assert deleted == 1
    remaining = (
        await db.execute(
            select(McpChartArtifact).where(McpChartArtifact.id == artifact.id)
        )
    ).scalar_one_or_none()
    assert remaining is None
    assert not path.exists()


async def test_chart_instructions_and_public_docs_mention_auto_visualization():
    from app.modules.mcp_server.instance import INSTRUCTIONS
    from app.modules.mcp_server.public_content import build_llms_txt
    from app.modules.mcp_server.server import mcp
    from app.modules.mcp_server.skills import SKILLS

    assert "sayvors_create_chart" in INSTRUCTIONS
    assert "automatically" in INSTRUCTIONS.lower()
    assert "sayvors_create_chart" in SKILLS["weekly_business_review"]["body"]
    assert "sayvors_create_chart" in SKILLS["visibility_audit"]["body"]
    assert "sayvors_create_chart" in build_llms_txt("https://api.example")
    tools = {tool.name for tool in await mcp.list_tools()}
    assert "sayvors_create_chart" in tools
    # Tracks the registered MCP catalog (114: 68 read, 7 draft, 13 write,
    # 26 publish-request). Update deliberately when tools are added.
    assert len(tools) == 114
