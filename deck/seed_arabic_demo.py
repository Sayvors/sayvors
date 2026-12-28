"""Arabic sample content for the Arabic deck captures.

Run this after the English seed scripts and before capturing the Arabic
deck, so the Arabic Home, tickets and attention queue show Arabic sample
content instead of the English demo strings.

Sample data only. Idempotent: it rewrites the matching English rows.
"""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"

# Unique English review snippets -> (Arabic review text, Arabic draft reply).
REVIEW_MAP = {
    "Fries were cold and the order took forever": (
        "كانت البطاطس باردة والطلب استغرق وقتاً طويلاً. اعتذر الموظفون لكن الخدمة تحتاج إلى تحسين.",
        "نعتذر لأن البطاطس وصلت باردة والطلب استغرق وقتاً طويلاً. هذا ليس المستوى الذي نسعى إليه — أبلغنا المطبخ ونود أن نصحح الأمر في طلبك القادم.",
    ),
    "Very disappointed. My order was wrong twice": (
        "خيبة أمل كبيرة — الطلب كان خاطئاً مرتين ولم يرد أحد على الهاتف عندما اتصلت للإصلاح.",
        "نعتذر بشدة، زياد. أن يكون طلبك خاطئاً مرتين وأن لا يرد أحد على اتصالك ليس ما نريد لأي ضيف. نود تصحيح الأمر — تواصل معنا مباشرة وسنحله فوراً.",
    ),
    "Waited 40 minutes on a Friday evening": (
        "انتظرنا 40 دقيقة في مساء الجمعة بينما كان المكان يفتقر إلى الموظفين. رد غير لطيف عندما سألنا عن طعامنا.",
        "نعتذر، لينا — انتظار 40 دقيقة ورد غير لطيف عندما سألتم عن طعامكم غير مقبول. نراجع التوظيف في ذلك الجمعة ونود أن نصحح الأمر لكم.",
    ),
    "Dirty table and cold fries. Asked for ketchup twice.": (
        "طاولة متسخة وبطاطس باردة. طلبت كاتشب مرتين.",
        "نعتذر عن الطاولة المتسخة والبطاطس الباردة، نور — وعن needing to ask twice for ketchup. هذا ليس معيارنا؛ شاركنا ذلك مع فريق Corniche ونود تصحيح الأمر.",
    ),
    "Order took forever and the fries were lukewarm.": (
        "الطلب استغرق وقتاً طويلاً والبطاطس كانت فاترة.",
        "نعتذر عن الانتظار الطويل والبطاطس الفاترة، سعد. نعلم مدى إحباط ذلك — نراجع سير العمل في أوقات الذروة في Corniche ونقدر فرصة الأداء بشكل أفضل في المرة القادمة.",
    ),
    "Terrible. Never coming back. Manager was rude.": (
        "فظيع. لن أعود. المدير كان غير لطيف.",
        "نعتذر بشدة عن تجربتك، جود. أن يكون المدير غير لطيف تجاه ضيف غير مقبول، وقد تحدثنا مع فريق Corniche. تواصل معنا مباشرة لتصحيح الأمر.",
    ),
    "Table was dirty and the floor was sticky. Health inspection should visit this place.": (
        "الطاولة كانت متسخة والأرضية لزجة. يجب أن تزور هيئة التفتيش الصحية هذا المكان.",
        "نعتذر لأنك وجدت منطقة تناول الطعام غير نظيفة، فهد — هذا ليس المعيار الذي نضع لأنفسنا. أبلغنا طاقم التنظيف ونرحب بفرصة استعادة ثقتك.",
    ),
}

TICKET_MAP = {
    "deck-demo-ticket-0": (
        "طلب خاطئ مرتين + لا رد على الهاتف",
        "خيبة أمل كبيرة — الطلب كان خاطئاً مرتين ولم يرد أحد على الهاتف. لن أطلب مرة أخرى.",
    ),
    "deck-demo-ticket-1": (
        "طاولة متسخة وبطاطس باردة",
        "طاولة متسخة وبطاطس باردة. طلبت كاتشب مرتين.",
    ),
    "deck-demo-ticket-2": (
        "توصيل متأخر وطعام بارد",
        "وصل الطلب بعد أكثر من ساعة والطعام كان بارداً.",
    ),
}

POST_MAP = {
    "Weekend brunch is here": (
        "برانش نهاية الأسبوع هنا",
        "شاكشوكة طازجة وعصائر موسمية كل جمعة وسبت من 10 صباحاً.",
    ),
}


async def main():
    from app.database import async_session
    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels.models import ReviewReply
    from app.modules.tickets import service as tickets_service
    from app.modules.tickets.models import Ticket
    from app.modules.posts.models import LocationPost
    from app.modules.users.models import User
    from sqlalchemy import select

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()

        updated_reviews = 0
        insights = (await db.execute(select(ReviewInsight).where(ReviewInsight.user_id == u.id))).scalars().all()
        for row in insights:
            for key, (ar_text, _) in REVIEW_MAP.items():
                if key in (row.review_text or ""):
                    row.review_text = ar_text
                    updated_reviews += 1
                    break
        replies = (await db.execute(select(ReviewReply).where(ReviewReply.channel_id.in_(
            [r.channel_id for r in insights]
        )))).scalars().all() if insights else []
        # Simpler: update all replies whose review_text matches an English key.
        all_replies = (await db.execute(select(ReviewReply))).scalars().all()
        for row in all_replies:
            for key, (_, ar_draft) in REVIEW_MAP.items():
                if key in (row.review_text or ""):
                    row.review_text = next(v[0] for v in REVIEW_MAP.values() if v[1] == ar_draft)
                    row.reply_text = ar_draft
                    break

        from app.modules.channels.service import encrypt_message_content

        for ref, (subject, body) in TICKET_MAP.items():
            rows = (await db.execute(select(Ticket).where(Ticket.tenant_id == u.id, Ticket.source_ref == ref))).scalars().all()
            for row in rows:
                row.subject = subject
                row.body = encrypt_message_content(body) or body

        posts = (await db.execute(select(LocationPost).where(LocationPost.user_id == u.id))).scalars().all()
        for row in posts:
            if row.title in POST_MAP:
                row.title, row.description = POST_MAP[row.title]

        await db.commit()
        print(f"Arabic demo content applied: {updated_reviews} review insights updated.")


if __name__ == "__main__":
    asyncio.run(main())
