"""Arabic sample content for the Arabic deck captures (J8).

Run after the English seed scripts and before the Arabic captures, so Home,
Needs attention (the five drafted replies), tickets and the scheduled post
show Arabic sample content. Sample data only. Idempotent.

Usage:
    python deck/seed_arabic_demo.py --backup before_ar.json
    python deck/seed_arabic_demo.py --restore before_ar.json
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"

# English review snippet -> (Arabic review, Arabic draft reply, Arabic name)
REVIEW_MAP = {
    "Terrible. Never coming back. Manager was rude.": (
        "فظيع. لن أعود. المدير كان غير لطيف.",
        "نعتذر بشدة عن تجربتك، جود. أن يكون المدير غير لطيف تجاه ضيف غير مقبول، وقد تحدثنا مع فريقنا في فرع الكورنيش. تواصل معنا مباشرة لتصحيح الأمر.",
        "جود ن.",
    ),
    "Dirty table and cold fries. Asked for ketchup twice.": (
        "طاولة متسخة وبطاطس باردة. طلبت كاتشب مرتين.",
        "نعتذر عن الطاولة المتسخة والبطاطس الباردة، نور — وعن اضطرارك لطلب الكاتشب مرتين. هذا ليس معيارنا؛ شاركنا ذلك مع فريق فرع الكورنيش ونود تصحيح الأمر.",
        "نور ب.",
    ),
    "Table was dirty and the floor was sticky. Health inspection should visit this place.": (
        "الطاولة كانت متسخة والأرضية لزجة. يجب أن تزور هيئة التفتيش الصحية هذا المكان.",
        "نعتذر لأنك وجدت منطقة تناول الطعام غير نظيفة، فهد — هذا ليس المعيار الذي نلتزم به. أبلغنا طاقم التنظيف ونرحب بفرصة استعادة ثقتك.",
        "فهد ل.",
    ),
    "Fries were cold and the order took forever. Staff apologised but the service needs work.": (
        "كانت البطاطس باردة والطلب استغرق وقتاً طويلاً. اعتذر الموظفون لكن الخدمة تحتاج إلى تحسين.",
        "نعتذر لأن البطاطس وصلت باردة والطلب استغرق وقتاً طويلاً، رامي. هذه ليست التجربة التي نريدها لك — أبلغنا المطبخ ونود أن نصحح الأمر في طلبك القادم.",
        "رامي ل.",
    ),
    "Best pizza in the neighbourhood": (
        "أفضل بيتزا في الحي! سريعة ونظيفة.",
        "شكراً ياسمين! يسعدنا أنك استمتعت بالبيتزا ووجدتنا سريعين ونظيفين. نأمل أن نراك مجدداً في فرع الكورنيش!",
        "ياسمين س.",
    ),
    "Best chicken burger in the city": (
        "أفضل برجر دجاج في المدينة — طري ومتبّل بشكل مثالي، والطاقم ودود فعلاً.",
        "شكراً عائشة! يسعدنا أن البرجر نال إعجابك وأن فريقنا رحّب بك. نأمل أن نراك مجدداً في فرعنا في وسط المدينة قريباً!",
        "عائشة ك.",
    ),
    "Absolutely loved the chicken burger": (
        "أحببت برجر الدجاج كثيراً — طري ومتبّل بشكل مثالي، والطاقم كان ودوداً للغاية.",
        "شكراً هناء! يسعدنا أنك أحببت برجر الدجاج وأن فريقنا كان ودوداً. نأمل أن نراك مجدداً في فرع النخيل قريباً!",
        "هناء م.",
    ),
    "Lovely evening out": (
        "أمسية جميلة — البرجر كان مثالياً والخدمة دافئة ومهتمة.",
        "شكراً هناء! يسعدنا أن الأمسية كانت جميلة وأن الخدمة كانت دافئة. نأمل أن نرحّب بك مجدداً قريباً.",
        "هناء م.",
    ),
}

TICKET_MAP = {
    "deck-demo-ticket-overdue": (
        "طلب خاطئ مرتين + لا رد على الهاتف",
        "خيبة أمل كبيرة — الطلب كان خاطئاً مرتين ولم يرد أحد على الهاتف. لن أطلب مرة أخرى.",
    ),
    "deck-demo-ticket-ontime": (
        "طاولة متسخة وبطاطس باردة",
        "طاولة متسخة وبطاطس باردة. طلبت كاتشب مرتين.",
    ),
}

POST_MAP = {
    "Weekend brunch is here": (
        "برانش نهاية الأسبوع هنا",
        "شاكشوكة طازجة وعصائر موسمية كل جمعة وسبت من 10 صباحاً.",
    ),
    "20% off family platters this week": (
        "خصم 20% على أطباق العائلة هذا الأسبوع",
        "من الاثنين إلى الخميس، خصم 20% على جميع أطباق العائلة. داخل المطعم أو سفري.",
    ),
    "Try our new saffron ice cream": (
        "جرّب آيس كريم الزعفران الجديد",
        "مصنوع في المطعم، متوفر يومياً في جميع الفروع حتى نفاد الكمية.",
    ),
    "Our new outdoor seating is open": (
        "جلساتنا الخارجية الجديدة مفتوحة",
        "مساحة إضافية للاستمتاع بأطباقكم المفضلة. مفتوحة الآن في الكورنيش ووسط المدينة.",
    ),
}


async def apply_arabic(db, u, backup_path: str | None) -> None:
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import ReviewReply
    from app.modules.channels.service import encrypt_message_content
    from app.modules.posts.models import LocationPost
    from app.modules.tickets.models import Ticket
    from sqlalchemy import select

    backup = {"insights": [], "replies": [], "tickets": [], "posts": []}

    insights = (await db.execute(select(ReviewInsight).where(ReviewInsight.user_id == u.id))).scalars().all()
    for row in insights:
        for key, (ar_review, ar_reply, ar_name) in REVIEW_MAP.items():
            if key in (row.review_text or ""):
                backup["insights"].append({
                    "id": row.id, "review_text": row.review_text,
                    "reviewer_name": row.reviewer_name,
                })
                row.review_text = ar_review
                row.reviewer_name = ar_name
                break

    # Only demo-tenant reply rows are touched (channels belonging to the demo
    # tenant's insights above); reply rows repeat the same English review text.
    demo_channel_ids = {r.channel_id for r in insights}
    demo_reply_rows = (await db.execute(
        select(ReviewReply).where(
            ReviewReply.channel_id.in_(demo_channel_ids),
            ReviewReply.review_text.isnot(None),
        )
    )).scalars().all()
    for row in demo_reply_rows:
        for key, (ar_review, ar_reply, ar_name) in REVIEW_MAP.items():
            if key in (row.review_text or ""):
                backup["replies"].append({
                    "id": row.id, "review_text": row.review_text,
                    "reply_text": row.reply_text, "reviewer_name": row.reviewer_name,
                })
                row.review_text = ar_review
                row.reply_text = ar_reply
                row.reviewer_name = ar_name
                break

    for ref, (subject, body) in TICKET_MAP.items():
        rows = (await db.execute(
            select(Ticket).where(Ticket.tenant_id == u.id, Ticket.source_ref == ref)
        )).scalars().all()
        for row in rows:
            backup["tickets"].append({
                "id": row.id, "subject": row.subject, "body": row.body,
            })
            row.subject = subject
            row.body = encrypt_message_content(body) or body

    posts = (await db.execute(select(LocationPost).where(LocationPost.user_id == u.id))).scalars().all()
    for row in posts:
        if row.title in POST_MAP:
            backup["posts"].append({
                "id": row.id, "title": row.title, "description": row.description,
            })
            row.title, row.description = POST_MAP[row.title]

    await db.commit()
    if backup_path:
        Path(backup_path).write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        "Arabic demo content applied:",
        len(backup["insights"]), "insights,", len(backup["replies"]), "replies,",
        len(backup["tickets"]), "tickets,", len(backup["posts"]), "posts",
    )


async def restore(db, u, restore_path: str) -> None:
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import ReviewReply
    from app.modules.posts.models import LocationPost
    from app.modules.tickets.models import Ticket

    backup = json.loads(Path(restore_path).read_text(encoding="utf-8"))
    for item in backup.get("insights", []):
        row = await db.get(ReviewInsight, item["id"])
        if row is not None:
            row.review_text = item["review_text"]
            row.reviewer_name = item["reviewer_name"]
    for item in backup.get("replies", []):
        row = await db.get(ReviewReply, item["id"])
        if row is not None:
            row.review_text = item["review_text"]
            row.reply_text = item["reply_text"]
            row.reviewer_name = item["reviewer_name"]
    for item in backup.get("tickets", []):
        row = await db.get(Ticket, item["id"])
        if row is not None:
            row.subject = item["subject"]
            row.body = item["body"]
    for item in backup.get("posts", []):
        row = await db.get(LocationPost, item["id"])
        if row is not None:
            row.title = item["title"]
            row.description = item["description"]
    await db.commit()
    print("English demo content restored")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backup", default=None)
    parser.add_argument("--restore", default=None)
    args = parser.parse_args()

    from app.database import async_session
    from app.modules.users.models import User
    from sqlalchemy import select

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
        if args.restore:
            await restore(db, u, args.restore)
        else:
            await apply_arabic(db, u, args.backup)


if __name__ == "__main__":
    asyncio.run(main())
