"""Add one Arabic review (+ Arabic AI draft) to a demo branch.

So the 'Needs attention' deck screens show a realistic mix of Arabic and
English reviews for a Saudi business, not an all-English list.
Idempotent.
"""
import asyncio, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"
BRANCH = "Al Nakheel"          # which branch the Arabic review belongs to
REVIEWER = "نورة العتيبي"
REVIEW_TEXT = (
    "الطلب وصل متأخر أكثر من ساعة والأكل كان بارد. "
    "حاولت أتواصل مع المطعم ولا أحد رد عليّ. تجربة محبطة ولن أكررها."
)
DRAFT_REPLY = (
    "نعتذر بصدق يا نورة عن تأخّر الطلب ووصول الأكل باردًا، وعن عدم ردّنا على "
    "اتصالك — هذا ليس المستوى الذي نطمح إليه. وصلت ملاحظتك إلى فريق فرع النخيل "
    "ونعمل عليها الآن، ونودّ تعويضك في طلبك القادم. يسعدنا تواصلك معنا مباشرة "
    "لنصلح الأمر."
)


def now():
    return datetime.now(timezone.utc)


async def main():
    from app.database import async_session
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import Channel, ReviewReply
    from app.modules.users.models import User
    from sqlalchemy import select

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
        chans = (await db.execute(
            select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
        )).scalars().all()
        ch = next((c for c in chans if BRANCH in (c.display_name or "")), None)
        if ch is None:
            print("branch not found:", BRANCH)
            return

        existing = (await db.execute(
            select(ReviewInsight).where(
                ReviewInsight.channel_id == ch.id,
                ReviewInsight.reviewer_name == REVIEWER,
            )
        )).scalar_one_or_none()
        if existing is not None:
            print("Arabic review already present")
            return

        import uuid as _uuid
        created = now() - timedelta(minutes=40)   # newest -> tops the queue
        rid = f"accounts/demo-acc-{BRANCH}/locations/{ch.listing_key}/reviews/{_uuid.uuid4().hex[:12]}"
        db.add(ReviewInsight(
            id=str(uuid.uuid4()),
            user_id=u.id,
            channel_id=ch.id,
            review_id=rid,
            rating=1,
            review_text=REVIEW_TEXT,
            reviewer_name=REVIEWER,
            sentiment="negative",
            sentiment_score=-0.9,
            topics=[{"name": "delivery", "sentiment": "negative"},
                    {"name": "communication", "sentiment": "negative"}],
            products=[],
            problems=[{"name": "late delivery", "severity": "high"},
                      {"name": "no answer on phone", "severity": "high"}],
            enrichment_status="done",
            replied=False,
            review_updated_at=created,
            created_at=created,
            updated_at=created,
        ))
        db.add(ReviewReply(
            id=str(uuid.uuid4()),
            channel_id=ch.id,
            review_id=rid,
            rating=1,
            review_text=REVIEW_TEXT,
            reviewer_name=REVIEWER,
            reply_text=DRAFT_REPLY,
            status="pending_approval",
            created_at=created + timedelta(minutes=10),
        ))
        await db.commit()
        print(f"Added Arabic review + Arabic draft to {ch.display_name}")


if __name__ == "__main__":
    asyncio.run(main())
