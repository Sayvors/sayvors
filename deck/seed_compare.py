"""Make the demo branches distinct + verified so the compare screen is meaningful."""
import asyncio, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

DEMO_EMAIL = "deck.demo@sayvors.com"

# Distinct profiles per branch: (rating, text, reviewer)
PROFILES = {
    "Downtown": [
        (5, "Absolutely loved the chicken burger — juicy, perfectly seasoned, and the staff were super friendly.", "Aisha K."),
        (5, "Great food, quick service and a lovely atmosphere. The milkshake was amazing too!", "Omar R."),
        (5, "Clean place, welcoming team and the fries were perfectly crispy. Will definitely come back.", "Layla H."),
        (5, "Best spot in town — fast delivery, hot food, and friendly staff.", "Faisal N."),
        (5, "Ordered delivery — arrived hot and on time. The beef burger was delicious. Highly recommend!", "Mona A."),
        (4, "Really good burgers and friendly service. Prices are a bit high but the quality makes up for it.", "Tariq J."),
        (4, "Tasty food and nice location with easy parking. The wait was slightly long on a busy night, but worth it.", "Salma D."),
        (2, "Fries were cold and the order took forever. Staff apologised but the service needs work.", "Rami L."),
    ],
    "Al Nakheel": [
        (5, "Absolutely loved the chicken burger — juicy, perfectly seasoned, and the staff were super friendly.", "Aisha K."),
        (5, "Great food, quick service and a lovely atmosphere. The milkshake was amazing too!", "Omar R."),
        (4, "Really good burgers and friendly service. Prices are a bit high but the quality makes up for it.", "Layla H."),
        (4, "Tasty food and nice location with easy parking. The wait was slightly long on a busy night, but worth it.", "Faisal N."),
        (3, "Food was okay but we waited almost 30 minutes even though the place wasn't full.", "Mona A."),
        (2, "Disappointed — wrong drink in the order and nobody answered the phone when I called to fix it.", "Tariq J."),
        (1, "Very disappointed. My order was wrong twice and nobody answered the phone. Won't order again.", "Salma D."),
        (1, "Waited 40 minutes on a Friday evening while the place was understaffed.", "Rami L."),
    ],
    "Corniche": [
        (5, "Best pizza in the neighbourhood! Fast and clean.", "Aisha K."),
        (4, "Good pizza but slow on busy nights.", "Omar R."),
        (4, "Clean place and friendly team, would come again.", "Layla H."),
        (3, "Average experience. The burger was fine but lukewarm when it arrived.", "Faisal N."),
        (2, "Dirty table and cold fries. Asked for ketchup twice.", "Mona A."),
        (2, "Fries were cold and the order took forever.", "Tariq J."),
        (1, "Terrible. Never coming back. Manager was rude.", "Salma D."),
        (1, "Table was dirty and the floor was sticky.", "Rami L."),
    ],
}

REPLY = {
    5: "Thank you so much for the wonderful review! We're thrilled you enjoyed your visit — hope to see you again soon!",
    4: "Thank you for the kind words and honest feedback! We hope your next visit is a five-star one.",
    3: "Thanks for the honest feedback. We're actively working on the areas you mentioned and would love to welcome you back.",
    2: "We're truly sorry about your experience — that's not the standard we aim for. Please reach out to us directly.",
    1: "We sincerely apologise for your experience. This is not acceptable and we're addressing it with the team immediately.",
}


async def main():
    from app.database import async_session
    from app.modules.channels.models import Channel, ReviewReply, VerificationRecord
    from app.modules.analytics.models import ReviewInsight
    from app.modules.users.models import User
    from sqlalchemy import select, delete

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == DEMO_EMAIL))).scalar_one()
        chans = (await db.execute(
            select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
        )).scalars().all()
        now = datetime.now(timezone.utc)
        for c in chans:
            branch = None
            for key in PROFILES:
                if key in (c.display_name or ""):
                    branch = key
                    break
            if branch is None:
                continue
            # wipe existing reviews + replies for this channel
            await db.execute(delete(ReviewReply).where(ReviewReply.channel_id == c.id))
            await db.execute(delete(ReviewInsight).where(ReviewInsight.channel_id == c.id))
            for i, (rating, text, reviewer) in enumerate(PROFILES[branch]):
                created = now - timedelta(days=(i * 4) + 1, hours=i)
                rid = f"accounts/demo-acc-{branch}/locations/{c.listing_key}/reviews/{uuid.uuid4().hex[:12]}"
                db.add(ReviewInsight(
                    id=str(uuid.uuid4()), user_id=u.id, channel_id=c.id, review_id=rid,
                    rating=rating, review_text=text, reviewer_name=reviewer,
                    sentiment="positive" if rating >= 4 else ("neutral" if rating == 3 else "negative"),
                    sentiment_score=0.9 if rating >= 4 else (0.0 if rating == 3 else -0.7),
                    topics=[{"name": "quality", "sentiment": "positive" if rating >= 4 else "negative"}],
                    products=[], problems=[] if rating >= 4 else [{"name": "service", "severity": "high"}],
                    enrichment_status="done", replied=rating >= 3,
                    replied_at=created + timedelta(hours=3) if rating >= 3 else None,
                    review_updated_at=created, created_at=created, updated_at=created,
                ))
                if rating >= 3:
                    db.add(ReviewReply(
                        id=str(uuid.uuid4()), channel_id=c.id, review_id=rid, rating=rating,
                        review_text=text, reviewer_name=reviewer, reply_text=REPLY[rating],
                        status="posted", created_at=created + timedelta(hours=3),
                    ))
                else:
                    db.add(ReviewReply(
                        id=str(uuid.uuid4()), channel_id=c.id, review_id=rid, rating=rating,
                        review_text=text, reviewer_name=reviewer, reply_text=REPLY[rating],
                        status="pending_approval", created_at=created + timedelta(minutes=30),
                    ))
            # mark verified
            ver = (await db.execute(
                select(VerificationRecord).where(VerificationRecord.channel_id == c.id)
            )).scalar_one_or_none()
            if ver is None:
                db.add(VerificationRecord(
                    id=str(uuid.uuid4()), channel_id=c.id, status="verified",
                    method="phone", verified_at=now - timedelta(days=20),
                    created_at=now, updated_at=now,
                ))
            else:
                ver.status = "verified"
                ver.verified_at = ver.verified_at or (now - timedelta(days=20))
            print(f"{branch}: {len(PROFILES[branch])} reviews, verified")
        await db.commit()
    print("compare seed done")


if __name__ == "__main__":
    asyncio.run(main())