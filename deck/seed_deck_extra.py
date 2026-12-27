"""Deck extras: Gulf-dialect Arabic review + draft (first in queue), competitor
reviews for Benchmark compare, one MCP approval request, and two tickets.

Sample data only. Idempotent.
"""
import asyncio, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"

AR_REVIEWER = "نورة العتيبي"
AR_REVIEW = (
    "طلبت الساعة ٨ ووصل الطلب بعد ساعة ونص، والأكل كله بارد. "
    "حاولت أتواصل مع المطعم ولا أحد رد علي. صراحة تجربة محبطة وما تنعاد."
)
AR_DRAFT = (
    "هلا نورة، نعتذر منك على التأخير ووصول الطلب بارد، وفعلاً قصّرنا في الرد عليك — "
    "هذي مو مستوى الخدمة اللي نبي نوصل له. كلامك وصل فريق فرع النخيل والحين نشتغل عليه، "
    "ويسعدنا نعوّضك في طلبك الجاي. تواصلي معنا مباشرة ونصلحها لك."
)

COMPETITOR_PLACE_ID = "ChIJdeckpeer000001"
COMPETITOR_REVIEWS = [
    (5, "Great food and fast service.", 2), (5, "Best in the area.", 4),
    (5, "Friendly staff, clean place.", 6), (4, "Good but a bit pricey.", 8),
    (5, "Loved the atmosphere.", 10), (5, "Excellent quality.", 12),
    (4, "Nice staff, quick service.", 14), (5, "Will come back.", 16),
    (5, "Great value.", 18), (5, "Highly recommend.", 20),
    (4, "Tasty food.", 22), (5, "Amazing experience.", 24),
    (5, "Very good service.", 26), (3, "Average, a bit slow.", 27),
    (2, "Waited too long.", 28), (5, "Delicious!", 29),
]

APPROVAL_TITLE = "Reply to Aisha on WhatsApp"
APPROVAL_TEXT = (
    "Yes, we do! The chicken burger combo is available all day — it comes with fries and a drink. "
    "Would you like to order it for pickup or delivery?"
)

TICKETS = [
    ("critical", "Wrong order twice + no phone answer",
     "Very disappointed. My order was wrong twice and nobody answered the phone. Won't order again.",
     8),
    ("high", "Dirty table and cold fries",
     "Dirty table and cold fries. Asked for ketchup twice.", 4),
    ("medium", "Late delivery and cold food",
     "The order arrived more than an hour late and the food was cold.", 20),
]


def now():
    return datetime.now(timezone.utc)


async def main():
    from app.database import async_session
    from app.modules.users.models import User
    from app.modules.channels.models import Channel, ReviewReply
    from app.modules.analytics.models import ReviewInsight
    from app.modules.benchmark.models import BenchmarkPlace, BenchmarkSnapshot
    from app.modules.mcp_server import approvals as mcp_approvals
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.tickets import service as tickets_service
    from sqlalchemy import select, delete

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
        chans = (await db.execute(
            select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
        )).scalars().all()
        ak = next((c for c in chans if "Al Nakheel" in (c.display_name or "")), None)

        # ── 1. Gulf-dialect Arabic review + draft, newest in the queue ──
        if ak is not None:
            old = (await db.execute(
                select(ReviewInsight).where(
                    ReviewInsight.channel_id == ak.id,
                    ReviewInsight.reviewer_name == AR_REVIEWER,
                )
            )).scalars().all()
            for row in old:
                await db.execute(delete(ReviewReply).where(ReviewReply.review_id == row.review_id))
                await db.execute(delete(ReviewInsight).where(ReviewInsight.id == row.id))
            created = now() - timedelta(minutes=50)
            rid = f"accounts/demo-acc-AlNakheel/locations/{ak.listing_key}/reviews/{uuid.uuid4().hex[:12]}"
            db.add(ReviewInsight(
                id=str(uuid.uuid4()), user_id=u.id, channel_id=ak.id, review_id=rid,
                rating=1, review_text=AR_REVIEW, reviewer_name=AR_REVIEWER,
                sentiment="negative", sentiment_score=-0.9,
                topics=[{"name": "delivery", "sentiment": "negative"},
                        {"name": "communication", "sentiment": "negative"}],
                products=[], problems=[{"name": "late delivery", "severity": "high"},
                                         {"name": "no answer on phone", "severity": "high"}],
                enrichment_status="done", replied=False,
                review_updated_at=created, created_at=created, updated_at=created,
            ))
            db.add(ReviewReply(
                id=str(uuid.uuid4()), channel_id=ak.id, review_id=rid,
                rating=1, review_text=AR_REVIEW, reviewer_name=AR_REVIEWER,
                reply_text=AR_DRAFT, status="pending_approval",
                created_at=now() - timedelta(minutes=40),
            ))
            print("Gulf-dialect Arabic review + draft ensured (newest)")

        # ── 2. Competitor reviews for Benchmark compare (A2) ──
        peer = (await db.execute(
            select(BenchmarkPlace).where(
                BenchmarkPlace.tenant_id == u.id,
                BenchmarkPlace.place_id == COMPETITOR_PLACE_ID,
            )
        )).scalar_one_or_none()
        if peer is not None:
            base = now() - timedelta(days=1)
            peer.reviews = [
                {
                    "rating": r,
                    "publish_time": (base - timedelta(days=d)).isoformat(),
                    "text": text,
                    "reviewer": f"Guest {i + 1}",
                }
                for i, (r, text, d) in enumerate(COMPETITOR_REVIEWS)
            ]
            peer.reviews_per_score = {"1": 20, "2": 25, "3": 50, "4": 160, "5": 357}
            peer.rating = 4.1
            peer.review_count = 612
            peer.fetched_at = now() - timedelta(hours=2)
            # Baseline snapshot 40 days ago so "reviews added" = 612 - 592.
            old_snap = (await db.execute(
                select(BenchmarkSnapshot).where(
                    BenchmarkSnapshot.place_id == peer.id,
                    BenchmarkSnapshot.fetched_at <= now() - timedelta(days=30),
                )
            )).scalars().first()
            if old_snap is None:
                db.add(BenchmarkSnapshot(
                    id=str(uuid.uuid4()), place_id=peer.id, tenant_id=u.id,
                    rating=4.0, review_count=592, reviews=[],
                    fetched_at=now() - timedelta(days=40),
                ))
            print("competitor reviews + baseline seeded")

        # ── 3. One MCP approval request waiting in Approvals (A7) ──
        existing_ap = (await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == u.id,
                McpApprovalRequest.kind == "dm_reply",
                McpApprovalRequest.status == "pending",
            )
        )).scalars().first()
        if existing_ap is None:
            wa = (await db.execute(
                select(Channel).where(Channel.user_id == u.id, Channel.platform == "whatsapp")
            )).scalars().first()
            await mcp_approvals.create_request(
                db,
                tenant_id=u.id,
                kind="dm_reply",
                target={"channel_id": wa.id if wa else None},
                payload={
                    "title": APPROVAL_TITLE,
                    "text": APPROVAL_TEXT,
                    "citations": [],
                    "warnings": [],
                    "reviewer_note": "Drafted by your AI assistant via MCP (Muse).",
                },
                idempotency_key="deck-demo-approval-1",
                actor_kind="mcp",
                actor_client_id="muse",
            )
            print("MCP approval request seeded")
        else:
            print("MCP approval already exists")

        # ── 4. Tickets (E8 capture) ──
        for i, (sev, subject, body, hours_ago) in enumerate(TICKETS):
            ref = f"deck-demo-ticket-{i}"
            row = await tickets_service.open_ticket(
                db, u.id, source="review", source_ref=ref,
                subject=subject, body=body, severity=sev, channel_id=None,
            )
            if row is not None:
                row.created_at = now() - timedelta(hours=hours_ago)
                row.sla_due_at = row.created_at + timedelta(
                    minutes=tickets_service.SEVERITY_SLA_MINUTES[sev]
                )
                # First one stays open, second acknowledged, third resolved.
                if i == 1:
                    row.status = "acknowledged"
                    row.first_response_at = row.created_at + timedelta(minutes=25)
                elif i == 2:
                    row.status = "resolved"
                    row.first_response_at = row.created_at + timedelta(minutes=18)
                    row.resolved_at = row.created_at + timedelta(hours=2)
                    row.resolution_note = "Contacted customer and offered a replacement order."
                print("ticket seeded:", subject)
            else:
                print("ticket exists:", subject)

        await db.commit()
    print("deck extras seed done")


if __name__ == "__main__":
    asyncio.run(main())
