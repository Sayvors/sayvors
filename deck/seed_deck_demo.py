"""Seed a sample-only workspace for deck screenshots.

Creates a dedicated demo tenant (deck.demo@sayvors.com) with realistic,
presentable, *sample-only* merchant data — no real client or customer names.
This mirrors the shapes the production pipeline stores, so the dashboards
render exactly as they would with a real connected business.

Safety:
- Only runs when ENVIRONMENT is development/test and the DB host is local.
- Only touches rows owned by the dedicated demo user (deck.demo@sayvors.com).
- It is idempotent: re-running --reset wipes that user's demo rows first.
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

random.seed(2026)

DEMO_EMAIL = "deck.demo@sayvors.com"
DEMO_PASSWORD = "DeckDemo-Pass-2026!"

# Sample brand — clearly fictional.
BRAND_NAME = "Saffron & Co."
BRANDS_EN = ["Saffron & Co. — Downtown", "Saffron & Co. — Al Nakheel", "Saffron & Co. — Corniche"]
BRANDS_AR = ["زعفران وشركاه — وسط البلد", "زعفران وشركاه — النخيل", "زعفران وشركاه — الكورنيش"]

REVIEWER_EN = ["Aisha K.", "Omar R.", "Layla H.", "Faisal N.", "Mona A.", "Tariq J.", "Salma D.", "Rami L."]
REVIEWER_AR = ["عائشة ك.", "عمر ر.", "ليلى ه.", "فيصل ن.", "منى أ.", "طارق ج.", "سلمى د.", "رامي ل."]

POSITIVE_REVIEWS_EN = [
    ("Absolutely loved the chicken burger — juicy, perfectly seasoned, and the staff were super friendly.", 5),
    ("Great food, quick service and a lovely atmosphere. The milkshake was amazing too!", 5),
    ("Ordered delivery — arrived hot and on time. The beef burger was delicious. Highly recommend!", 5),
    ("Clean place, welcoming team and the fries were perfectly crispy. Will definitely come back.", 5),
    ("Really good burgers and friendly service. Prices are a bit high but the quality makes up for it.", 4),
]
NEGATIVE_REVIEWS_EN = [
    ("Fries were cold and the order took forever. Staff apologised but the service needs work.", 2),
    ("Disappointed — wrong drink in the order and nobody answered the phone when I called to fix it.", 2),
    ("Very disappointed. My order was wrong twice and nobody answered the phone. Won't order again.", 1),
]

REPLY_EN = {
    5: "Thank you so much for the wonderful review! We're thrilled you enjoyed your visit — feedback like yours keeps our team motivated. Hope to see you again soon!",
    4: "Thank you for the kind words and honest feedback! We're always working to improve, and we hope your next visit is a five-star one.",
    2: "We're truly sorry about your experience — that's not the standard we aim for. We've shared your feedback with the team and would love to make this right. Please reach out to us directly.",
    1: "We sincerely apologise for your experience. This is not acceptable and we're addressing it with the team immediately. Please contact us directly so we can make this right.",
}

ARABIC_REPLY = {
    5: "شكراً جزيلاً على تقييمكم الرائع! سعداء جداً بأن زيارتكم كانت ممتعة — ملاحظاتكم مثل هذه تحفّز فريقنا على الاستمرار. نتمنى زيارتكم مرة أخرى قريباً!",
    4: "شكراً على كلماتكم اللطيفة وملاحظاتكم الصادقة! نعمل دائماً على التحسين، ونتمنى أن تكون زيارتكم القادمة خمس نجوم.",
    2: "نعتذر بصدق عن تجربتكم — هذا ليس المستوى الذي نطمح إليه. شاركنا ملاحظاتكم مع الفريق ونود إصلاح الأمر. يرجى التواصل معنا مباشرة.",
    1: "نعتذر بصدق عن تجربتكم. هذا غير مقبول ونعالجه مع الفريق فوراً. يرجى التواصل معنا مباشرة لنصلح الأمر.",
}

# Sample WhatsApp conversation (customer -> assistant).
WHATSAPP_THREAD = [
    ("inbound", "Hi, do you have the chicken burger combo available today?"),
    ("outbound", "Yes, we do! The chicken burger combo is available all day — it comes with fries and a drink. Would you like to order it for pickup or delivery?"),
    ("inbound", "Pickup please. What time do you close?"),
    ("outbound", "We close at 11 PM today. You can order anytime before then — pickup is usually ready in about 20 minutes. Shall I place the order for you?"),
]


def _utcnow():
    return datetime.now(timezone.utc)


async def _resolve_models():
    from app.database import async_session
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import (
        AutoReplyConfig,
        Channel,
        ChannelMessage,
        ChannelThread,
        ReviewReply,
    )
    from app.modules.users.models import User
    from app.security import hash_password
    return {
        "async_session": async_session,
        "User": User,
        "Channel": Channel,
        "ChannelMessage": ChannelMessage,
        "ChannelThread": ChannelThread,
        "ReviewInsight": ReviewInsight,
        "ReviewReply": ReviewReply,
        "AutoReplyConfig": AutoReplyConfig,
        "hash_password": hash_password,
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="Wipe the demo user's rows first")
    args = parser.parse_args()

    m = await _resolve_models()

    from app.config import settings

    if settings.ENVIRONMENT not in ("development", "test"):
        print(f"Refusing to seed demo data in ENVIRONMENT={settings.ENVIRONMENT!r}.", file=sys.stderr)
        return 1

    from urllib.parse import urlsplit
    host = (urlsplit(settings.DATABASE_URL).hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        print(f"Refusing to seed demo data: DB host is not local ({host!r}).", file=sys.stderr)
        return 1

    async with m["async_session"]() as db:
        user = (await db.execute(select(m["User"]).where(m["User"].email == DEMO_EMAIL))).scalar_one_or_none()
        if not user:
            user = m["User"](
                first_name="Demo",
                last_name="Merchant",
                email=DEMO_EMAIL,
                password_hash=m["hash_password"](DEMO_PASSWORD),
                email_verified=True,
                onboarded=True,
                business_name=BRAND_NAME,
                business_description=(
                    "Saffron & Co. is a premium casual-dining restaurant group "
                    "serving modern Middle Eastern cuisine across three city branches."
                ),
                vertical_key="restaurant",
                plan="pro",
            )
            db.add(user)
            await db.flush()
            print(f"Created demo user {user.email} (id {user.id})")
        else:
            print(f"Using existing demo user {user.email} (id {user.id})")

        if args.reset:
            # Delete this user's demo-owned rows.
            channels = (await db.execute(select(m["Channel"]).where(m["Channel"].user_id == user.id))).scalars().all()
            channel_ids = [c.id for c in channels]
            await db.execute(delete(m["ReviewReply"]).where(m["ReviewReply"].channel_id.in_(channel_ids)))
            await db.execute(delete(m["ChannelMessage"]).where(m["ChannelMessage"].channel_id.in_(channel_ids)))
            await db.execute(delete(m["ChannelThread"]).where(m["ChannelThread"].channel_id.in_(channel_ids)))
            await db.execute(delete(m["ReviewInsight"]).where(m["ReviewInsight"].channel_id.in_(channel_ids)))
            await db.execute(delete(m["AutoReplyConfig"]).where(m["AutoReplyConfig"].channel_id.in_(channel_ids)))
            await db.execute(delete(m["Channel"]).where(m["Channel"].id.in_(channel_ids)))
            await db.commit()
            print(f"  reset: deleted demo rows for {channel_ids}")

        # 3 Google review branches.
        branch_channel_ids = []
        for i, (name_en, name_ar) in enumerate(zip(BRANDS_EN, BRANDS_AR)):
            listing = f"demo-loc-{100 + i}"
            ch = (await db.execute(
                select(m["Channel"]).where(m["Channel"].user_id == user.id, m["Channel"].listing_key == listing)
            )).scalar_one_or_none()
            if not ch:
                ch = m["Channel"](
                    id=str(uuid.uuid4()),
                    user_id=user.id,
                    platform="google_reviews",
                    platform_user_id=f"demo-acc-{100 + i}",
                    listing_key=listing,
                    display_name=name_en,
                    status="active",
                    metadata_json=f'{{"location_id": "{listing}", "account_id": "demo-acc-{100 + i}"}}',
                    created_at=_utcnow() - timedelta(days=90),
                )
                db.add(ch)
                await db.flush()
                print(f"  created branch channel {name_en}")
            branch_channel_ids.append(ch.id)

        # One WhatsApp channel.
        wa_channel = (await db.execute(
            select(m["Channel"]).where(m["Channel"].user_id == user.id, m["Channel"].platform == "whatsapp")
        )).scalar_one_or_none()
        if not wa_channel:
            wa_channel = m["Channel"](
                id=str(uuid.uuid4()),
                user_id=user.id,
                platform="whatsapp",
                platform_user_id="demo-wa-pn-1",
                display_name="Saffron & Co. — WhatsApp",
                status="active",
                created_at=_utcnow() - timedelta(days=90),
            )
            db.add(wa_channel)
            await db.flush()
            print("  created WhatsApp channel")

        # Reviews per branch + replies (AI-drafted and posted).
        now = _utcnow()
        for bi, ch_id in enumerate(branch_channel_ids):
            # Ensure an auto-reply config.
            cfg = (await db.execute(
                select(m["AutoReplyConfig"]).where(m["AutoReplyConfig"].channel_id == ch_id)
            )).scalar_one_or_none()
            if not cfg:
                db.add(m["AutoReplyConfig"](
                    id=str(uuid.uuid4()),
                    channel_id=ch_id,
                    enabled=True,
                    tone="friendly",
                    min_rating_auto=4,
                    model="openai:gpt-4o-mini",
                ))
            existing = (await db.execute(
                select(m["ReviewInsight"].id).where(m["ReviewInsight"].channel_id == ch_id).limit(1)
            )).scalar_one_or_none()
            if existing:
                print(f"  branch {bi} already has reviews, skipping")
                continue

            reviewers = REVIEWER_EN
            # 5 positive reviews (replied, posted).
            for ri, (text, rating) in enumerate(POSITIVE_REVIEWS_EN):
                created = now - timedelta(days=random.randint(1, 60), hours=random.randint(1, 20))
                review_id = f"accounts/demo-acc-{100 + bi}/locations/demo-loc-{100 + bi}/reviews/{uuid.uuid4().hex[:12]}"
                db.add(m["ReviewInsight"](
                    id=str(uuid.uuid4()),
                    user_id=user.id,
                    channel_id=ch_id,
                    review_id=review_id,
                    rating=rating,
                    review_text=text,
                    reviewer_name=reviewers[ri % len(reviewers)],
                    sentiment="positive" if rating >= 4 else "neutral",
                    sentiment_score=0.9 if rating >= 4 else 0.5,
                    topics=[{"name": "quality", "sentiment": "positive"}],
                    products=[{"name": "Chicken Burger", "sentiment": "positive"}],
                    problems=[],
                    enrichment_status="done",
                    replied=True,
                    replied_at=created + timedelta(hours=3),
                    review_updated_at=created,
                    created_at=created,
                    updated_at=created,
                ))
                db.add(m["ReviewReply"](
                    id=str(uuid.uuid4()),
                    channel_id=ch_id,
                    review_id=review_id,
                    rating=rating,
                    review_text=text,
                    reviewer_name=reviewers[ri % len(reviewers)],
                    reply_text=REPLY_EN[rating],
                    status="posted",
                    created_at=created + timedelta(hours=3),
                ))
            # One critical (1-star) review with an AI-drafted reply PENDING approval
            # — this is the "critical review alert" on the dashboard.
            crit_text, crit_rating = NEGATIVE_REVIEWS_EN[2]
            created = now - timedelta(hours=6)
            review_id = f"accounts/demo-acc-{100 + bi}/locations/demo-loc-{100 + bi}/reviews/{uuid.uuid4().hex[:12]}"
            db.add(m["ReviewInsight"](
                id=str(uuid.uuid4()),
                user_id=user.id,
                channel_id=ch_id,
                review_id=review_id,
                rating=crit_rating,
                review_text=crit_text,
                reviewer_name=reviewers[6 % len(reviewers)],
                sentiment="negative",
                sentiment_score=-0.9,
                topics=[{"name": "service", "sentiment": "negative"}, {"name": "communication", "sentiment": "negative"}],
                products=[],
                problems=[{"name": "wrong order", "severity": "high"}, {"name": "no answer on phone", "severity": "high"}],
                enrichment_status="done",
                replied=False,
                review_updated_at=created,
                created_at=created,
                updated_at=created,
            ))
            db.add(m["ReviewReply"](
                id=str(uuid.uuid4()),
                channel_id=ch_id,
                review_id=review_id,
                rating=crit_rating,
                review_text=crit_text,
                reviewer_name=reviewers[6 % len(reviewers)],
                reply_text=REPLY_EN[crit_rating],
                status="pending_approval",
                created_at=created + timedelta(minutes=15),
            ))
            # Two more negative (2-star) reviews with pending drafts for the review queue.
            for neg_text, neg_rating in NEGATIVE_REVIEWS_EN[:2]:
                created = now - timedelta(days=random.randint(1, 10), hours=random.randint(1, 10))
                review_id = f"accounts/demo-acc-{100 + bi}/locations/demo-loc-{100 + bi}/reviews/{uuid.uuid4().hex[:12]}"
                db.add(m["ReviewInsight"](
                    id=str(uuid.uuid4()),
                    user_id=user.id,
                    channel_id=ch_id,
                    review_id=review_id,
                    rating=neg_rating,
                    review_text=neg_text,
                    reviewer_name=reviewers[(7 + bi) % len(reviewers)],
                    sentiment="negative",
                    sentiment_score=-0.6,
                    topics=[{"name": "service", "sentiment": "negative"}],
                    products=[],
                    problems=[{"name": "slow service", "severity": "high"}],
                    enrichment_status="done",
                    replied=False,
                    review_updated_at=created,
                    created_at=created,
                    updated_at=created,
                ))
                db.add(m["ReviewReply"](
                    id=str(uuid.uuid4()),
                    channel_id=ch_id,
                    review_id=review_id,
                    rating=neg_rating,
                    review_text=neg_text,
                    reviewer_name=reviewers[(7 + bi) % len(reviewers)],
                    reply_text=REPLY_EN[neg_rating],
                    status="pending_approval",
                    created_at=created + timedelta(minutes=20),
                ))
            print(f"  seeded reviews for branch {bi}")

        # WhatsApp conversation.
        wa_existing = (await db.execute(
            select(m["ChannelMessage"].id).where(m["ChannelMessage"].channel_id == wa_channel.id).limit(1)
        )).scalar_one_or_none()
        if not wa_existing:
            # Need hash helper.
            from app.modules.channels.service import hash_contact_phone
            contact = "+966500000001"
            cph = hash_contact_phone(contact)
            t = now - timedelta(minutes=45)
            for i, (direction, text) in enumerate(WHATSAPP_THREAD):
                is_ai = direction == "outbound" and i >= 2
                db.add(m["ChannelMessage"](
                    id=str(uuid.uuid4()),
                    channel_id=wa_channel.id,
                    platform_message_id=f"wa-{i}",
                    direction=direction,
                    content=text,
                    content_type="text",
                    status="delivered",
                    contact_phone=contact,
                    contact_phone_hash=cph,
                    contact_name="Aisha",
                    category="inquiry",
                    priority="normal",
                    is_ai=is_ai,
                    handled_by="ai" if is_ai else "unknown",
                    created_at=t + timedelta(minutes=3 * i),
                ))
            print("  seeded WhatsApp conversation")

        # ── Pro plan (unlocks Benchmark / reports for the deck) ──
        from app.modules.billing.models import Plan, TenantSubscription
        pro = (await db.execute(select(Plan).where(Plan.slug == "pro"))).scalar_one_or_none()
        if pro is not None:
            sub = (await db.execute(
                select(TenantSubscription).where(TenantSubscription.tenant_id == user.id)
            )).scalar_one_or_none()
            if sub is None:
                db.add(TenantSubscription(
                    id=str(uuid.uuid4()),
                    tenant_id=user.id,
                    plan_id=pro.id,
                    status="active",
                    granted_by="deck-seed",
                ))
            else:
                sub.plan_id = pro.id
                sub.status = "active"
                sub.granted_until = None
            user.plan = "pro"
            print("  granted Pro plan")

        await db.commit()

        # ── Guard / Brand protection data ──
        from app.modules.guard import brand_protection
        from app.modules.guard.models import (
            GuardAlert,
            GuardBrand,
            GuardBrandKeyword,
            GuardBrandScan,
            GuardWhitelistLocation,
        )
        brand = await brand_protection.ensure_brand(db, user.id)
        print(f"  guard brand ensured: {brand.name!r}")

        # Brand identity + keywords (EN + AR)
        brand.name = BRAND_NAME
        brand.normalized_name = brand_protection.normalize_name(BRAND_NAME) or BRAND_NAME.lower()
        brand.official_domains = ["saffronco.example"]
        brand.alert_email = DEMO_EMAIL
        brand.scan_enabled = True
        brand.website_scan_enabled = True
        brand.last_scan_at = _utcnow() - timedelta(hours=2)
        brand.next_scan_at = _utcnow() + timedelta(hours=10)
        for kw in ("Saffron & Co.", "Saffron and Co", "زعفران وشركاه"):
            exists = (await db.execute(
                select(GuardBrandKeyword).where(
                    GuardBrandKeyword.brand_id == brand.id,
                    GuardBrandKeyword.keyword == kw,
                )
            )).scalar_one_or_none()
            if not exists:
                db.add(GuardBrandKeyword(
                    id=str(uuid.uuid4()),
                    brand_id=brand.id,
                    keyword=kw,
                    normalized_keyword=brand_protection.normalize_name(kw) or kw.lower(),
                    language="ar" if any("\u0600" <= c <= "\u06FF" for c in kw) else "en",
                    enabled=True,
                ))

        # Scan history record
        scan = GuardBrandScan(
            id=str(uuid.uuid4()),
            tenant_id=user.id,
            brand_id=brand.id,
            source="scheduled",
            status="ok",
            queries=4,
            candidates=12,
            website_queries=3,
            website_candidates=5,
            alerts_created=1,
            alerts=[],
            created_at=_utcnow() - timedelta(hours=2),
        )
        db.add(scan)
        await db.flush()

        # A suspect fake listing alert (OPEN) — the headline brand-protection screen
        existing_alert = (await db.execute(
            select(GuardAlert).where(
                GuardAlert.brand_id == brand.id,
                GuardAlert.alert_type == "FAKE_LISTING",
                GuardAlert.status.in_(("OPEN", "REPORTED")),
            )
        )).scalar_one_or_none()
        if existing_alert is None:
            db.add(GuardAlert(
                id=str(uuid.uuid4()),
                tenant_id=user.id,
                brand_id=brand.id,
                alert_type="FAKE_LISTING",
                status="OPEN",
                place_id="ChIJdeckfake000001",
                listing_name="Saffron & Co. — Delivery (unofficial)",
                address="King Fahd Rd, Riyadh",
                google_maps_uri="https://maps.google.com/?cid=1000000000000000001",
                detected_value={"name": "Saffron & Co. — Delivery", "phone": "+966500009999"},
                expected_value={"name": BRAND_NAME, "domain": "saffronco.example"},
                severity="high",
                confidence=0.92,
                source="scheduled",
                source_keyword="Saffron & Co.",
                scan_id=scan.id,
                first_seen_at=_utcnow() - timedelta(hours=2),
                last_seen_at=_utcnow() - timedelta(hours=2),
                alerted_at=_utcnow() - timedelta(hours=2),
            ))
            print("  seeded FAKE_LISTING alert")

        # Also a lookalike-domain website alert for a fuller brand-protection story
        existing_site = (await db.execute(
            select(GuardAlert).where(
                GuardAlert.brand_id == brand.id,
                GuardAlert.alert_type == "LOOKALIKE_DOMAIN",
                GuardAlert.status.in_(("OPEN", "REPORTED")),
            )
        )).scalar_one_or_none()
        if existing_site is None:
            db.add(GuardAlert(
                id=str(uuid.uuid4()),
                tenant_id=user.id,
                brand_id=brand.id,
                alert_type="LOOKALIKE_DOMAIN",
                status="OPEN",
                place_id="domanialert:saffronco-offers.example",
                listing_name="saffronco-offers.example",
                detected_value={
                    "domain": "saffronco-offers.example",
                    "url": "https://saffronco-offers.example",
                    "severity_band": "high",
                    "rules": ["brand_in_domain", "newly_registered_domain"],
                },
                expected_value={"official_domains": ["saffronco.example"]},
                severity="high",
                confidence=0.88,
                source="scheduled",
                source_keyword="Saffron & Co.",
                scan_id=scan.id,
                first_seen_at=_utcnow() - timedelta(hours=2),
                last_seen_at=_utcnow() - timedelta(hours=2),
                alerted_at=_utcnow() - timedelta(hours=2),
            ))
            print("  seeded LOOKALIKE_DOMAIN alert")

        # Whitelist rows for the three official branches (if not auto-created)
        await db.commit()

        # ── Benchmark peer (one external competitor so compare has a peer) ──
        from app.modules.benchmark.models import BenchmarkPlace
        existing_peer = (await db.execute(
            select(BenchmarkPlace).where(
                BenchmarkPlace.tenant_id == user.id,
                BenchmarkPlace.place_id == "ChIJdeckpeer000001",
            )
        )).scalar_one_or_none()
        if existing_peer is None:
            from app.modules.benchmark.models import BenchmarkSnapshot
            peer = BenchmarkPlace(
                id=str(uuid.uuid4()),
                tenant_id=user.id,
                place_id="ChIJdeckpeer000001",
                label="Dune Grill (competitor)",
                name="Dune Grill",
                address="Olaya St, Riyadh",
                types=["restaurant"],
                rating=4.1,
                review_count=612,
                latitude=24.694,
                longitude=46.685,
                in_heatmap=True,
                in_bench_set=True,
                reviews_per_score={"1": 45, "2": 30, "3": 70, "4": 150, "5": 317},
                review_topics=[{"name": "service", "count": 120}, {"name": "quality", "count": 98}],
                fetched_at=_utcnow() - timedelta(hours=3),
            )
            db.add(peer)
            db.add(BenchmarkSnapshot(
                id=str(uuid.uuid4()),
                place_id=peer.id,
                tenant_id=user.id,
                rating=4.1,
                review_count=612,
                reviews=[],
                fetched_at=_utcnow() - timedelta(hours=3),
            ))
            print("  seeded benchmark peer")

        await db.commit()
        print("Done. Log in as deck.demo@sayvors.com (password: DeckDemo-Pass-2026!)")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))