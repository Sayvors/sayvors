"""Healthy sales-demo data: most branches >4★, one branch dips so the alert
still shows, plus a few leads and scheduled posts. Sample data only.

Idempotent: removes the demo account's existing demo reviews/replies, leads
and posts for the seeded branches, then writes the healthier set.
"""
import asyncio, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"

# Branch -> list of (rating, reviewer, review_text, draft_reply, status)
# status: "posted" (replied) or "pending_approval" (drafted, awaiting approval)
BRANCH_DATA = {
    "Downtown": {
        "reviews": [
            (5, "Aisha K.", "Best chicken burger in the city — juicy, perfectly seasoned, and the staff were genuinely friendly.",
             "Thank you, Aisha! We're so glad the chicken burger hit the spot and that our team made you feel welcome. Hope to see you back at our Downtown branch soon!", "posted"),
            (5, "Omar R.", "Great food, quick service and a lovely atmosphere. The milkshake was amazing too!",
             "Thanks so much, Omar! Delighted you enjoyed the milkshake and the atmosphere — we'll pass your kind words on to the team.", "posted"),
            (5, "Layla H.", "Clean place, welcoming team and the fries were perfectly crispy. Will definitely come back.",
             "We really appreciate the review, Layla! Glad the fries were crispy and the team made you feel at home. Looking forward to your next visit.", "posted"),
            (5, "Faisal N.", "Ordered delivery — arrived hot and on time. The beef burger was delicious. Highly recommend!",
             "Thanks, Faisal! Happy your delivery arrived hot and on time, and that the beef burger lived up to it. See you again soon.", "posted"),
            (5, "Mona A.", "Food was fantastic and the team made us feel at home. Five stars all the way.",
             "Thank you for the five stars, Mona! It means a lot to hear our team made you feel at home. We'll share this with everyone at Downtown.", "posted"),
            (5, "Hana M.", "Lovely evening out — the burger was perfect and the service was warm and attentive.",
             "Thank you, Hana! We're so glad the evening was a good one and that the service felt warm. Hope to welcome you back soon.", "posted"),
            (5, "Khalid Z.", "Quick lunch, great quality, fair price. This is my regular spot now.",
             "We love hearing that, Khalid! Thanks for making us your regular spot — see you at your next lunch.", "posted"),
            (5, "Nora S.", "Everything came out hot and fresh, and the staff checked on us without hovering. Excellent.",
             "Thanks, Nora! Delighted the food was hot and fresh and the service hit the right balance. We'll share this with the Downtown team.", "posted"),
            (4, "Tariq J.", "Really good burgers and friendly service. Prices are a bit high but the quality makes up for it.",
             "Thanks for the honest feedback, Tariq! Glad the burgers and service won you over — we're always reviewing our pricing to keep the value strong.", "posted"),
            (4, "Salma D.", "Tasty food and nice location with easy parking. The wait was slightly long on a busy night, but worth it.",
             "Appreciate you taking the time, Salma! Sorry for the wait on a busy night — we're adding staff at peak hours. Glad it was still worth it.", "posted"),
        ],
    },
    "Corniche": {
        "reviews": [
            (5, "Yasmin S.", "Best pizza in the neighbourhood! Fast and clean.",
             "Thank you, Yasmin! Thrilled you enjoyed the pizza and found us fast and clean. Hope to see you again at Corniche!", "posted"),
            (5, "Hassan A.", "Good pizza and friendly staff — our table was ready quickly.",
             "Thanks, Hassan! Glad your table was ready quickly and the pizza hit the mark. Hope to see you again soon.", "posted"),
            (5, "Reem K.", "Clean place and friendly team, would come again.",
             "Appreciate the kind words, Reem! Glad our team made you feel welcome and the place was spotless. We'd love to see you again.", "posted"),
            (5, "Majed T.", "Loved the crust and the fresh toppings. Great value for the price.",
             "Thank you, Majed! We're glad the crust and fresh toppings hit the mark and that you felt it was great value. Come back soon!", "posted"),
            (5, "Jood N.", "Warm welcome and delicious food. Our new favourite on the Corniche.",
             "Thanks so much, Jood! Being your new favourite on the Corniche made our day — we'll share this with the team.", "posted"),
            (5, "Saad M.", "Ordered for the family and everything arrived hot and complete.",
             "Thank you, Saad! Happy the family order arrived hot and complete. We appreciate you choosing us.", "posted"),
            (5, "Fahad L.", "Friendly staff, fast service and great pizza. Five stars.",
             "Thank you for the five stars, Fahad! Glad the service was fast and the team made you feel welcome.", "posted"),
            (5, "Noor B.", "Lovely little spot, clean and welcoming. The margherita was excellent.",
             "Thanks, Noor! Delighted the margherita was excellent and the spot felt clean and welcoming. See you again soon.", "posted"),
            (5, "Lina W.", "Everything was fresh and tasty, and the team was so polite.",
             "Thank you, Lina! We're happy everything was fresh and tasty and that the team took good care of you.", "posted"),
            (4, "Abdullah K.", "Good food, slightly slow on a Friday evening but worth it.",
             "Thanks for the feedback, Abdullah! We're working on speeding up Friday peak service. Glad it was still worth it.", "posted"),
            (4, "Maha S.", "Tasty and well presented. Parking can be tricky but the food makes up for it.",
             "Thanks, Maha! Appreciate the honest note about parking — we're looking into nearby options. Glad the food made up for it.", "posted"),
            (5, "Rakan A.", "Great experience — we'll be back with friends.",
             "Thank you, Rakan! We'd love to welcome you and your friends back anytime.", "posted"),
        ],
    },
    "Al Nakheel": {
        "reviews": [
            # Al Nakheel dips: strong recent day but a bigger run of weak
            # reviews outside the 30-day window so the rating trend shows a
            # dip this month, while the branch still feels mostly positive.
            (5, "Hana M.", "Absolutely loved the chicken burger — juicy and perfectly seasoned. The staff were super friendly.",
             "Thank you, Hana! So glad you loved the chicken burger and that our team was friendly. We hope to see you back at Al Nakheel soon!", "posted"),
            (5, "Yusuf B.", "Great meal and quick service. The milkshake was amazing too!",
             "Thanks, Yusuf! Happy to hear the meal and service were quick — and that the milkshake was a highlight. Come back soon!", "posted"),
            (5, "Lara T.", "Fresh food and friendly staff — a really pleasant lunch.",
             "Thank you, Lara! Delighted your lunch was pleasant and the team took good care of you.", "posted"),
            (5, "Omar S.", "Ordered delivery and it arrived hot and on time. Great experience.",
             "Thanks, Omar! Glad your delivery arrived hot and on time. We appreciate you ordering with us.", "posted"),
            (4, "Fatima A.", "Good burgers and friendly service. Slightly pricey but tasty.",
             "Thanks for the honest feedback, Fatima! Glad the burgers and service worked out. We're always looking at value.", "posted"),
            (4, "Nasser M.", "Nice atmosphere and clean tables. Food came out quickly.",
             "Appreciate the review, Nasser! Glad the atmosphere was nice and the food came out quickly.", "posted"),
            # Older weak reviews (beyond 30 days) that drag the lifetime rating
            # down so the trend still reads as a dip in the recent window.
            (2, "Dana F.", "Disappointed — wrong drink in the order and nobody answered the phone when I called to fix it.",
             "We're sorry about the wrong drink and that no one picked up when you called, Dana. That's frustrating — please message us directly and we'll make it right.", "posted"),
            (1, "Ziad H.", "Very disappointed. My order was wrong twice and nobody answered the phone. Won't order again.",
             "We're very sorry, Ziad. Getting your order wrong twice and not answering your call is not what we want for any guest. We'd like to make this right — please message us directly and we'll sort it out right away.", "posted"),
            (1, "Lina W.", "Waited 40 minutes on a Friday evening while the place was understaffed. Rude response when we asked about our food.",
             "We apologise, Lina — a 40-minute wait and a rude reply when you asked about your food is not acceptable. We're reviewing staffing that Friday and would love the chance to get it right for you.", "posted"),
        ],
    },
}

# Healthy-branch weak/neutral reviews (should stay as they are, pending drafts).
HEALTHY_REVIEWS = {
    "Downtown": [
        (1, "Fahad L.", "Table was dirty and the floor was sticky. Health inspection should visit this place.",
         "We're sorry you found the dining area unclean, Fahad — that's not the standard we hold ourselves to. We've passed this straight to our cleaning crew and would welcome the chance to earn back your trust.", "pending_approval"),
        (2, "Rami L.", "Fries were cold and the order took forever. Staff apologised but the service needs work.",
         "We're sorry your fries arrived cold and the order took so long, Rami. That's not the experience we want for you — we've flagged it with the kitchen and would love to make it right on your next order.", "pending_approval"),
    ],
    "Corniche": [
        (1, "Jood N.", "Terrible. Never coming back. Manager was rude.",
         "We're truly sorry for your experience, Jood. Being rude to a guest is never acceptable, and we've addressed it with our Corniche team. Please contact us directly so we can make this right.", "pending_approval"),
        (2, "Noor B.", "Dirty table and cold fries. Asked for ketchup twice.",
         "We're sorry about the dirty table and cold fries, Noor — and for having to ask twice for ketchup. That's not our standard; we've shared this with the Corniche team and would love to make it right.", "pending_approval"),
    ],
    "Al Nakheel": [
        (1, "نورة العتيبي", "الطلب وصل متأخر أكثر من ساعة والأكل كان بارد. حاولت أتواصل مع المطعم ولا أحد رد عليّ. تجربة محبطة ولن أكررها.",
         "نعتذر بصدق يا نورة عن تأخّر الطلب ووصول الأكل باردًا، وعن عدم ردّنا على اتصالك — هذا ليس المستوى الذي نطمح إليه. وصلت ملاحظتك إلى فريق فرع النخيل ونعمل عليها الآن، ونودّ تعويضك في طلبك القادم. يسعدنا تواصلك معنا مباشرة لنصلح الأمر.", "pending_approval"),
    ],
}

# ── Leads (sample, no real names) ──
LEADS = [
    ("retail", "Aisha K.", "New", "+966 50 000 0001", "new", "Reservation for 4 on Friday evening"),
    ("booking", "Omar R.", "Qualified", "+966 50 000 0002", "qualified", "Catering quote for a 20-person office lunch"),
    ("quote", "Layla H.", "Follow-up", "+966 50 000 0003", "follow_up", "Birthday party booking for next weekend"),
    ("retail", "Faisal N.", "Converted", "+966 50 000 0004", "converted", "Large takeaway order, confirmed for pickup"),
]

# ── Scheduled posts (sample) ──
POSTS = [
    ("update", "Weekend brunch is here", "Fresh shakshuka and seasonal juices every Friday and Saturday from 10am.",
     "scheduled", 1),
    ("offer", "20% off family platters this week", "Monday to Thursday, 20% off all family platters. Dine-in and takeaway.",
     "scheduled", 2),
    ("update", "Try our new saffron ice cream", "Made in-house, available daily at all branches while it lasts.",
     "published", 0),
    ("update", "Our new outdoor seating is open", "More space to enjoy your favourites. Now open at Corniche and Downtown.",
     "published", 0),
]


async def main():
    from app.database import async_session
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import Channel, Lead, ReviewReply
    from app.modules.posts.models import LocationPost
    from app.modules.users.models import User
    from sqlalchemy import select, delete

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
        chans = (await db.execute(
            select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
        )).scalars().all()
        now = datetime.now(timezone.utc)
        wa = (await db.execute(
            select(Channel).where(Channel.user_id == u.id, Channel.platform == "whatsapp")
        )).scalars().first()

        for c in chans:
            branch = next((k for k in BRANCH_DATA if k in (c.display_name or "")), None)
            if branch is None:
                continue
            await db.execute(delete(ReviewReply).where(ReviewReply.channel_id == c.id))
            await db.execute(delete(ReviewInsight).where(ReviewInsight.channel_id == c.id))
            rows = BRANCH_DATA[branch]["reviews"] + HEALTHY_REVIEWS.get(branch, [])
            _n = len(rows)
            for i, (rating, reviewer, text, draft, status) in enumerate(rows):
                # For Al Nakheel, put the old weak reviews beyond 30 days so
                # the current window average is healthier and the trend "dips".
                if branch == "Al Nakheel" and rating <= 2:
                    created = now - timedelta(days=45 + (i % 5) * 7, hours=3)
                else:
                    created = now - timedelta(days=max(1, (i + 1) * 2), hours=i % 5)
                sent = "positive" if rating >= 4 else ("neutral" if rating == 3 else "negative")
                score = 0.9 if rating >= 4 else (0.0 if rating == 3 else -0.7)
                rid = f"accounts/demo-acc-{branch}/locations/{c.listing_key}/reviews/{uuid.uuid4().hex[:12]}"
                db.add(ReviewInsight(
                    id=str(uuid.uuid4()), user_id=u.id, channel_id=c.id, review_id=rid,
                    rating=rating, review_text=text, reviewer_name=reviewer,
                    sentiment=sent, sentiment_score=score,
                    topics=[{"name": "quality", "sentiment": sent}],
                    products=[], problems=[] if rating >= 4 else [{"name": "service", "severity": "high"}],
                    enrichment_status="done", replied=(status == "posted"),
                    replied_at=created + timedelta(hours=3) if status == "posted" else None,
                    review_updated_at=created, created_at=created, updated_at=created,
                ))
                db.add(ReviewReply(
                    id=str(uuid.uuid4()), channel_id=c.id, review_id=rid,
                    rating=rating, review_text=text, reviewer_name=reviewer,
                    reply_text=draft, status=status,
                    created_at=created + timedelta(minutes=25 if status == "pending_approval" else 180),
                ))
            print(f"{branch}: {len(rows)} reviews seeded")

        # Historic 5-star reviews 31-58 days ago: they lift the PRIOR 30-day
        # window so the current window reads as a modest dip (the alert has
        # something real to show) while the branches themselves look healthy.
        for c in chans:
            branch = next((k for k in BRANCH_DATA if k in (c.display_name or "")), None)
            if branch is None:
                continue
            for h in range(10):
                age = 32 + (h % 26)
                created = now - timedelta(days=age, hours=h % 6)
                rid = f"accounts/demo-acc-hist-{branch}/locations/{c.listing_key}/reviews/{uuid.uuid4().hex[:12]}"
                text = "Great visit — friendly team and tasty food, we'll be back."
                db.add(ReviewInsight(
                    id=str(uuid.uuid4()), user_id=u.id, channel_id=c.id, review_id=rid,
                    rating=5, review_text=text, reviewer_name=f"Guest {h + 1}",
                    sentiment="positive", sentiment_score=0.9,
                    topics=[{"name": "quality", "sentiment": "positive"}],
                    products=[], problems=[], enrichment_status="done",
                    replied=True, replied_at=created + timedelta(hours=2),
                    review_updated_at=created, created_at=created, updated_at=created,
                ))
                db.add(ReviewReply(
                    id=str(uuid.uuid4()), channel_id=c.id, review_id=rid,
                    rating=5, review_text=text, reviewer_name=f"Guest {h + 1}",
                    reply_text="Thank you so much for the kind words — we're delighted you enjoyed your visit!",
                    status="posted", created_at=created + timedelta(hours=2),
                ))

        # Leads on the WhatsApp channel
        if wa is not None:
            await db.execute(delete(Lead).where(Lead.tenant_id == u.id))
            for i, (category, name, intent, phone, stage, request) in enumerate(LEADS):
                created = now - timedelta(hours=6 - i)
                db.add(Lead(
                    id=str(uuid.uuid4()),
                    tenant_id=u.id,
                    channel_id=wa.id,
                    platform="whatsapp",
                    contact_id=f"lead-demo-{i}",
                    contact_name=name,
                    language="en",
                    intent="buying" if category == "retail" else intent.lower() if False else "buying",
                    request=request,
                    summary=request,
                    stage=stage,
                    ticket_number=f"D-{100 + i}",
                    ticket_status="new",
                    ticket_kind="whatsapp_sales",
                    phone_number=phone,
                    phone_status="stated",
                    category=category,
                    priority="normal",
                    last_message_at=created,
                    created_at=created,
                    updated_at=created,
                ))
            print("leads seeded")

        # Scheduled + published posts on the demo branches
        listing_ids = [c.listing_key or c.id for c in chans if "in" in (c.display_name or "").lower() or "l" in (c.display_name or "").lower()]
        # Use every google branch listing so a post shows on each.
        listings = [(c.listing_key or c.id, c.display_name) for c in chans]
        await db.execute(delete(LocationPost).where(LocationPost.user_id == u.id))
        for i, (post_type, title, desc, status, days_ahead) in enumerate(POSTS):
            lid, lname = listings[i % len(listings)] if listings else ("demo-loc-100", "Saffron & Co.")
            scheduled = now + timedelta(days=days_ahead, hours=2) if status == "scheduled" else None
            published = now - timedelta(days=3 + i) if status == "published" else None
            db.add(LocationPost(
                id=str(uuid.uuid4()),
                user_id=u.id,
                listing_id=lid,
                location_name=lname,
                business_name="Saffron & Co.",
                title=title,
                post_type=post_type,
                description=desc,
                tags=[], keywords=[], image_urls=[],
                status=status,
                scheduled_on=scheduled,
                published_at=published,
                attempts=0,
                created_at=published or now,
                updated_at=now,
            ))
        print("posts seeded")

        await db.commit()
    print("healthy demo seed done")


if __name__ == "__main__":
    asyncio.run(main())
