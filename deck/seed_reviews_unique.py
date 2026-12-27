"""Re-seed the 3 demo branches with UNIQUE reviews + UNIQUE human-sounding AI drafts.

Each branch gets distinct reviewers, distinct review text and a varied,
review-specific draft reply — no repeated template per star rating.
"""
import asyncio, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

DEMO_EMAIL = "deck.demo@sayvors.com"

# branch -> list of dicts(rating, text, reviewer, draft, status)
# status: "posted" (replied=True) or "pending_approval" (replied=False)
PROFILES = {
    "Downtown": [
        dict(rating=5, reviewer="Aisha K.",
             text="Best chicken burger in the city — juicy, perfectly seasoned, and the staff were genuinely friendly.",
             draft="Thank you, Aisha! We're so glad the chicken burger hit the spot and that our team made you feel welcome. Hope to see you back at our Downtown branch soon!",
             status="posted"),
        dict(rating=5, reviewer="Omar R.",
             text="Great food, quick service and a lovely atmosphere. The milkshake was amazing too!",
             draft="Thanks so much, Omar! Delighted you enjoyed the milkshake and the atmosphere — we'll pass your kind words on to the team.",
             status="posted"),
        dict(rating=5, reviewer="Layla H.",
             text="Clean place, welcoming team and the fries were perfectly crispy. Will definitely come back.",
             draft="We really appreciate the review, Layla! Glad the fries were crispy and the team made you feel at home. Looking forward to your next visit.",
             status="posted"),
        dict(rating=5, reviewer="Faisal N.",
             text="Ordered delivery — arrived hot and on time. The beef burger was delicious. Highly recommend!",
             draft="Thanks, Faisal! Happy your delivery arrived hot and on time, and that the beef burger lived up to it. See you again soon.",
             status="posted"),
        dict(rating=5, reviewer="Mona A.",
             text="Food was fantastic and the team made us feel at home. Five stars all the way.",
             draft="Thank you for the five stars, Mona! It means a lot to hear our team made you feel at home. We'll share this with everyone at Downtown.",
             status="posted"),
        dict(rating=4, reviewer="Tariq J.",
             text="Really good burgers and friendly service. Prices are a bit high but the quality makes up for it.",
             draft="Thanks for the honest feedback, Tariq! Glad the burgers and service won you over — we're always reviewing our pricing to keep the value strong.",
             status="posted"),
        dict(rating=4, reviewer="Salma D.",
             text="Tasty food and nice location with easy parking. The wait was slightly long on a busy night, but worth it.",
             draft="Appreciate you taking the time, Salma! Sorry for the wait on a busy night — we're adding staff at peak hours. Glad it was still worth it.",
             status="posted"),
        dict(rating=2, reviewer="Rami L.",
             text="Fries were cold and the order took forever. Staff apologised but the service needs work.",
             draft="We're sorry your fries arrived cold and the order took so long, Rami. That's not the experience we want for you — we've flagged it with the kitchen and would love to make it right on your next order.",
             status="pending_approval"),
    ],
    "Al Nakheel": [
        dict(rating=5, reviewer="Hana M.",
             text="Absolutely loved the chicken burger — juicy and perfectly seasoned. The staff were super friendly.",
             draft="Thank you, Hana! So glad you loved the chicken burger and that our team was friendly. We hope to see you back at Al Nakheel soon!",
             status="posted"),
        dict(rating=5, reviewer="Yusuf B.",
             text="Great meal and quick service. The milkshake was amazing too!",
             draft="Thanks, Yusuf! Happy to hear the meal and service were quick — and that the milkshake was a highlight. Come back soon!",
             status="posted"),
        dict(rating=4, reviewer="Nora S.",
             text="Really good burgers and friendly service. Prices are a bit high but the quality makes up for it.",
             draft="Thank you for the feedback, Nora! Glad the burgers and our team delivered. We hear you on price and are always looking at ways to keep the value strong.",
             status="posted"),
        dict(rating=4, reviewer="Khalid Z.",
             text="Tasty food and easy parking. The wait was slightly long on a busy night, but worth it.",
             draft="Appreciate the review, Khalid! Sorry for the wait on that busy night — we're working on speeding up peak service. Glad the food made it worth it.",
             status="posted"),
        dict(rating=3, reviewer="Bilal Q.",
             text="Food was okay but we waited almost 30 minutes even though the place wasn't full.",
             draft="Thanks for being candid, Bilal. A 30-minute wait on a quiet night isn't okay — we're reviewing how orders are triaged at Al Nakheel. We'd love to give you a better visit.",
             status="posted"),
        dict(rating=2, reviewer="Dana F.",
             text="Disappointed — wrong drink in the order and nobody answered the phone when I called to fix it.",
             draft="We're sorry about the wrong drink and that no one picked up when you called, Dana. That's frustrating — please message us directly and we'll make it right.",
             status="posted"),
        dict(rating=1, reviewer="Ziad H.",
             text="Very disappointed. My order was wrong twice and nobody answered the phone. Won't order again.",
             draft="We're very sorry, Ziad. Getting your order wrong twice and not answering your call is not what we want for any guest. We'd like to make this right — please message us directly and we'll sort it out right away.",
             status="pending_approval"),
        dict(rating=1, reviewer="Lina W.",
             text="Waited 40 minutes on a Friday evening while the place was understaffed. Rude response when we asked about our food.",
             draft="We apologise, Lina — a 40-minute wait and a rude reply when you asked about your food is not acceptable. We're reviewing staffing that Friday and would love the chance to get it right for you.",
             status="pending_approval"),
    ],
    "Corniche": [
        dict(rating=5, reviewer="Yasmin S.",
             text="Best pizza in the neighbourhood! Fast and clean.",
             draft="Thank you, Yasmin! Thrilled you enjoyed the pizza and found us fast and clean. Hope to see you again at Corniche!",
             status="posted"),
        dict(rating=4, reviewer="Hassan A.",
             text="Good pizza but slow on busy nights.",
             draft="Thanks for the feedback, Hassan! Glad the pizza was good — we're adding capacity on busy nights so the wait stays short. Hope to see you again soon.",
             status="posted"),
        dict(rating=4, reviewer="Reem K.",
             text="Clean place and friendly team, would come again.",
             draft="Appreciate the kind words, Reem! Glad our team made you feel welcome and the place was spotless. We'd love to see you again.",
             status="posted"),
        dict(rating=3, reviewer="Majed T.",
             text="Average experience. The burger was fine but lukewarm when it arrived.",
             draft="Thanks for the honest note, Majed. A lukewarm burger shouldn't reach the table — we've raised it with the kitchen at Corniche and hope to give you a hotter, better visit next time.",
             status="posted"),
        dict(rating=2, reviewer="Noor B.",
             text="Dirty table and cold fries. Asked for ketchup twice.",
             draft="We're sorry about the dirty table and cold fries, Noor — and for having to ask twice for ketchup. That's not our standard; we've shared this with the Corniche team and would love to make it right.",
             status="pending_approval"),
        dict(rating=2, reviewer="Saad M.",
             text="Order took forever and the fries were lukewarm.",
             draft="Sorry for the long wait and lukewarm fries, Saad. We know how frustrating that is — we're reviewing our peak-hour workflow at Corniche and would appreciate the chance to do better next time.",
             status="pending_approval"),
        dict(rating=1, reviewer="Jood N.",
             text="Terrible. Never coming back. Manager was rude.",
             draft="We're truly sorry for your experience, Jood. Being rude to a guest is never acceptable, and we've addressed it with our Corniche team. Please contact us directly so we can make this right.",
             status="pending_approval"),
        dict(rating=1, reviewer="Fahad L.",
             text="Table was dirty and the floor was sticky. Health inspection should visit this place.",
             draft="We're sorry you found the dining area unclean, Fahad — that's not the standard we hold ourselves to. We've passed this straight to our cleaning crew at Corniche and would welcome the chance to earn back your trust.",
             status="pending_approval"),
    ],
}


def _sentiment(rating: int) -> tuple[str, float]:
    if rating >= 4:
        return "positive", 0.9
    if rating == 3:
        return "neutral", 0.0
    return "negative", -0.7 if rating == 2 else -0.9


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
            branch = next((k for k in PROFILES if k in (c.display_name or "")), None)
            if branch is None:
                continue
            await db.execute(delete(ReviewReply).where(ReviewReply.channel_id == c.id))
            await db.execute(delete(ReviewInsight).where(ReviewInsight.channel_id == c.id))
            rows = PROFILES[branch]
            # Assign times so the newest items (the 1-star criticals) sit at the
            # top of the review queue and "Needs attention" list.
            n = len(rows)
            for i, row in enumerate(rows):
                # pending ones newest; within each, order as listed
                if row["status"] == "pending_approval":
                    created = now - timedelta(hours=(n - i) * 3)
                else:
                    created = now - timedelta(days=(n - i) * 5, hours=2)
                rid = f"accounts/demo-acc-{branch}/locations/{c.listing_key}/reviews/{uuid.uuid4().hex[:12]}"
                sent, score = _sentiment(row["rating"])
                db.add(ReviewInsight(
                    id=str(uuid.uuid4()), user_id=u.id, channel_id=c.id, review_id=rid,
                    rating=row["rating"], review_text=row["text"], reviewer_name=row["reviewer"],
                    sentiment=sent, sentiment_score=score,
                    topics=[{"name": "quality", "sentiment": "positive" if row["rating"] >= 4 else "negative"}],
                    products=[],
                    problems=[] if row["rating"] >= 4 else [{"name": "service", "severity": "high"}],
                    enrichment_status="done",
                    replied=(row["status"] == "posted"),
                    replied_at=created + timedelta(hours=3) if row["status"] == "posted" else None,
                    review_updated_at=created, created_at=created, updated_at=created,
                ))
                db.add(ReviewReply(
                    id=str(uuid.uuid4()), channel_id=c.id, review_id=rid,
                    rating=row["rating"], review_text=row["text"], reviewer_name=row["reviewer"],
                    reply_text=row["draft"], status=row["status"],
                    created_at=created + timedelta(minutes=25 if row["status"] == "pending_approval" else 180),
                ))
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
            print(f"{branch}: {n} unique reviews + unique drafts, verified")
        await db.commit()
    print("unique reviews seed done")


if __name__ == "__main__":
    asyncio.run(main())
