"""Render the report snapshot as a self-contained, print-ready A4 document.

Structure is the product decision: **page 1 is the whole answer** - a branded
cover with the four facts that matter (health, reviews, reply rate, messages),
a plain-language summary and the top fixes - so a reader who stops after one
page still knows their month. Everything else (response health, sentiment,
visibility, work, method) starts on page 2 for readers who want the detail.

Pure string templating on purpose: no template engine, no network, and the
same HTML is stored, linked and printed to PDF. Every value is escaped -
the snapshot carries tenant-entered names. The language follows the
snapshot (Arabic lays out RTL with Arabic labels).
"""
from __future__ import annotations

import html as _html
from datetime import datetime, timezone

_COPY = {
    "en": {
        "brand_sub": "Monthly location report",
        "title": "Sayvors report - {branch} - {month}",
        "eyebrow": "Your month at a glance",
        "period": "{month}",
        "health": "Profile health",
        "reviews": "Reviews",
        "reply_rate": "Reply rate",
        "messages": "Messages",
        "out_of": "/100",
        "avg_stars": "avg {n} stars",
        "replied": "{n} replied",
        "conversations": "{n} conversations",
        "grades": {"excellent": "Excellent", "good": "Good", "fair": "Fair", "poor": "Weak"},
        "summary_health": "Your profile health is {score}/100 ({grade}).",
        "summary_reviews": "{count} reviews this month averaged {avg} stars, and {pct} of them got a reply.",
        "summary_messages": "Your team handled {total} messages across {conv} conversations, with a median first response of {frt}.",
        "summary_tickets": "{opened} tickets opened and {resolved} resolved this month.",
        "summary_none": "This month has little activity yet - the details below fill in as data arrives.",
        "fixes": "Do this next",
        "all_good": "Every health check passes - keep the profile fresh with weekly posts.",
        "details": "The details",
        "response": "Response health",
        "median_frt": "Median first response",
        "answered": "Conversations answered",
        "messages_in": "Messages in",
        "messages_out": "Messages out",
        "followers": "Followers (end of month)",
        "customers": "What customers said",
        "sentiment": "{pos} positive &middot; {neu} neutral &middot; {neg} negative",
        "visibility": "Visibility on Maps",
        "keyword": "Keyword",
        "avg_rank": "Average rank",
        "top3": "Top-3 share",
        "found": "Found share",
        "grid": "Grid",
        "work": "Work and content",
        "tickets_opened": "Tickets opened",
        "tickets_resolved": "Tickets resolved",
        "open_now": "Open now",
        "overdue": "Overdue now",
        "posts": "Posts published",
        "compare": "How you compare",
        "compare_business": "Business",
        "compare_rating": "Rating",
        "compare_reviews": "Total reviews",
        "compare_month_reviews": "Reviews this month",
        "compare_reply": "Reply rate",
        "compare_you": "you",
        "compare_note": (
            "Competitors are the saved benchmark places in your workspace. Their rating "
            "and total reviews are the last stored Google figures before the month ended; "
            "monthly figures come from the stored monthly summary. A dash means there is "
            "no stored figure for that month."
        ),
        "revenue": "Revenue",
        "orders": "Orders",
        "best_sellers": "Best sellers",
        "busiest_hour": "Busiest hour",
        "quiet": "A quiet month - there is no detailed activity to break down yet.",
        "locations": "Locations",
        "portfolio_eyebrow": "Portfolio report",
        "portfolio_title": "All locations",
        "portfolio_index": "Locations in this report",
        "method": "How this report is made",
        "method_body": (
            "Every figure comes from data Sayvors already stores for this location: the "
            "profile-health checks, your Google reviews, the messaging rollup, your "
            "rank-grid runs, your tickets and your published posts. No number is "
            "estimated; an empty section means there was no data that month, not zero "
            "performance."
        ),
        "footer": (
            "Sayvors &middot; it@sayvors.com &middot; {month} &middot; Private to your workspace. "
            "Download it again any time from Dashboard &rarr; Reports."
        ),
    },
    "ar": {
        "brand_sub": "تقرير الموقع الشهري",
        "title": "تقرير Sayvors - {branch} - {month}",
        "eyebrow": "شهرك في لمحة",
        "period": "{month}",
        "health": "صحة الملف",
        "reviews": "التقييمات",
        "reply_rate": "نسبة الرد",
        "messages": "الرسائل",
        "out_of": "/100",
        "avg_stars": "متوسط {n} نجوم",
        "replied": "{n} تم الرد عليها",
        "conversations": "{n} محادثة",
        "grades": {"excellent": "ممتاز", "good": "جيد", "fair": "مقبول", "poor": "ضعيف"},
        "summary_health": "صحة ملفك {score}/100 ({grade}).",
        "summary_reviews": "{count} تقييماً هذا الشهر بمتوسط {avg} نجوم، و{pct} منها حصلت على رد.",
        "summary_messages": "تعامل فريقك مع {total} رسالة عبر {conv} محادثة، بوسيط أول استجابة {frt}.",
        "summary_tickets": "{opened} تذكرة مفتوحة و{resolved} محلولة هذا الشهر.",
        "summary_none": "نشاط هذا الشهر قليل بعد — التفاصيل أدناه تكتمل مع وصول البيانات.",
        "fixes": "افعل هذا تالياً",
        "all_good": "كل فحوص الصحة ناجحة - حافظ على تحديث الملف بمنشور أسبوعي.",
        "details": "التفاصيل",
        "response": "جودة الاستجابة",
        "median_frt": "وسيط أول استجابة",
        "answered": "المحادثات المجابة",
        "messages_in": "رسائل واردة",
        "messages_out": "رسائل صادرة",
        "followers": "المتابعون (نهاية الشهر)",
        "customers": "ماذا قال العملاء",
        "sentiment": "{pos} إيجابية &middot; {neu} محايدة &middot; {neg} سلبية",
        "visibility": "الظهور على الخرائط",
        "keyword": "كلمة البحث",
        "avg_rank": "متوسط الترتيب",
        "top3": "نسبة أول 3",
        "found": "نسبة الظهور",
        "grid": "الشبكة",
        "work": "العمل والمحتوى",
        "tickets_opened": "تذاكر مفتوحة",
        "tickets_resolved": "تذاكر محلولة",
        "open_now": "مفتوحة الآن",
        "overdue": "متأخرة الآن",
        "posts": "منشورات نُشرت",
        "compare": "المقارنة مع المنافسين",
        "compare_business": "النشاط",
        "compare_rating": "التقييم",
        "compare_reviews": "إجمالي التقييمات",
        "compare_month_reviews": "تقييمات الشهر",
        "compare_reply": "نسبة الرد",
        "compare_you": "أنت",
        "compare_note": (
            "المنافسون هم الأماكن المحفوظة في مساحة عملك. تقييمهم وإجمالي تقييماتهم آخر "
            "أرقام Google المحفوظة قبل نهاية الشهر؛ وأرقام الشهر من الملخص الشهري المحفوظ. "
            "الشرطة تعني عدم وجود رقم محفوظ لذلك الشهر."
        ),
        "revenue": "الإيراد",
        "orders": "الطلبات",
        "best_sellers": "الأكثر مبيعاً",
        "busiest_hour": "أكثر ساعة ازدحاماً",
        "quiet": "شهر هادئ - لا يوجد نشاط تفصيلي لتحليله بعد.",
        "locations": "المواقع",
        "portfolio_eyebrow": "تقرير المحفظة",
        "portfolio_title": "كل المواقع",
        "portfolio_index": "المواقع في هذا التقرير",
        "method": "كيف يُعد هذا التقرير",
        "method_body": (
            "كل رقم يأتي من بيانات تخزّنها Sayvors لهذا الموقع: فحوص صحة الملف، "
            "وتقييمات Google، وملخص المحادثات، ونتائج شبكة الترتيب، والتذاكر، "
            "والمنشورات المنشورة. لا رقم تقديري؛ القسم الفارغ يعني غياب بيانات "
            "ذلك الشهر، لا أداءً صفرياً."
        ),
        "footer": (
            "Sayvors &middot; it@sayvors.com &middot; {month} &middot; هذا التقرير خاص بمساحة عملك. "
            "نزّله مجدداً من لوحة التحكم &rarr; التقارير."
        ),
    },
}

# Sayvors Brand Guidelines V1.0
VIOLET = "#3D1D6E"
MAGENTA = "#B0338A"
CORAL = "#FF4F6E"
INK = "#14101F"
FOG = "#F4F2F7"
AMBER = "#B26A00"
GREEN = "#0F8A5F"


def _e(value) -> str:
    return _html.escape(str(value if value is not None else ""))


def _num(value) -> str:
    if value is None:
        return "&mdash;"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return _e(value)


def _pct(value) -> str:
    return f"{_e(value)}%" if value is not None else "&mdash;"


def _duration(seconds) -> str:
    if seconds is None:
        return "&mdash;"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def _grade_color(grade: str) -> str:
    return {"excellent": GREEN, "good": "#2F7D32", "fair": AMBER, "poor": "#B3223C"}.get(
        grade, VIOLET
    )


# Arabic for the health checks' fix lines, keyed by the check key. The
# snapshot stores {key, fix} so an Arabic report is fully Arabic; an old
# stored report (plain strings) still renders its English text.
_AR_FIXES = {
    "name": "حدّد اسم الموقع.",
    "address": "أضف العنوان الكامل ليتمكن العملاء وMaps من إيجادك.",
    "phone": "أضف رقم هاتف يمكن للعملاء الاتصال به.",
    "website": "أضف موقعك الإلكتروني.",
    "description": "اكتب 100 حرف على الأقل عما تقدمه.",
    "categories": "اختر تصنيفاً رئيسياً وأضف تصنيفاً آخر مناسباً.",
    "hours": "حدّد ساعات العمل لكل أيام الأسبوع.",
    "services": "أعلن عن ثلاث خدمات على الأقل.",
    "attributes": "حدّد ثلاث خصائص على الأقل (الدفع، الوصول، …).",
    "media": "انشر خمس صور على الأقل — العملاء يثقون بالمكان الحقيقي.",
    "recent_post": "انشر منشوراً على Google خلال آخر 30 يوماً.",
}


def _fix_text(step, language: str) -> str:
    """One next-step line in the report language.

    New snapshots carry {key, fix}; Arabic prefers the translated text.
    Older stored snapshots carry a plain string, shown as it was.
    """
    if isinstance(step, dict):
        if language == "ar":
            return _AR_FIXES.get(str(step.get("key") or "")) or str(step.get("fix") or "")
        return str(step.get("fix") or "")
    return str(step)


def _logo_mark() -> str:
    """The real Sayvors logo, inlined as a data URI.

    The report is rendered by the API process, which has no access to the web
    app's /public folder, so the icon ships with the API package
    (app/assets/sayvors_icon.png) and is embedded base64 - a PDF has no origin
    to load a relative URL from, and a data URI prints crisply.
    """
    import base64
    from functools import lru_cache
    from pathlib import Path

    @lru_cache(maxsize=1)
    def _icon() -> str:
        path = Path(__file__).resolve().parents[2] / "assets" / "sayvors_icon.png"
        return base64.b64encode(path.read_bytes()).decode("ascii")

    try:
        src = f"data:image/png;base64,{_icon()}"
    except OSError:
        # The wordmark alone still identifies the document.
        return "<span class='logo'><span class='wordmark'>Sayvors</span></span>"
    return (
        "<span class='logo'>"
        f"<img src='{src}' width='34' height='34' alt='Sayvors' "
        "style='border-radius:9px;display:inline-block;vertical-align:middle'/>"
        "<span class='wordmark'>Sayvors</span>"
        "</span>"
    )


def _google_mark(size: int = 13) -> str:
    """Google's four-colour G, inline (a brand mark rendered as-is)."""
    return (
        f"<svg width='{size}' height='{size}' viewBox='0 0 48 48' aria-hidden "
        "style='vertical-align:-2px'>"
        "<path fill='#EA4335' d='M24 9.5c3.5 0 6.6 1.2 9 3.5l6.7-6.7C35.6 2.4 30.2 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.8 6.1C12.3 13.3 17.7 9.5 24 9.5z'/>"
        "<path fill='#4285F4' d='M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.7c-.6 3-2.3 5.5-4.8 7.2l7.5 5.8c4.4-4.1 7.1-10.1 7.1-17.5z'/>"
        "<path fill='#FBBC05' d='M10.4 28.7a14.5 14.5 0 010-9.4l-7.8-6.1a24 24 0 000 21.6l7.8-6.1z'/>"
        "<path fill='#34A853' d='M24 48c6.2 0 11.5-2 15.4-5.5l-7.5-5.8c-2.1 1.4-4.8 2.3-7.9 2.3-6.3 0-11.7-3.8-13.6-9.3l-7.8 6.1C6.5 42.6 14.6 48 24 48z'/>"
        "</svg>"
    )


def _stars(rating) -> str:
    """Five stars with the filled share for a 1-5 rating (never invented)."""
    try:
        value = max(0.0, min(5.0, float(rating)))
    except (TypeError, ValueError):
        return ""
    full = int(round(value))
    return (
        "<span class='stars' aria-hidden>"
        + "".join(
            f"<span class='{ 'on' if i < full else 'off' }'>&#9733;</span>" for i in range(5)
        )
        + "</span>"
    )


def _hero(label: str, value: str, note: str, accent: str = VIOLET) -> str:
    return (
        f"<div class='hero' style='border-top-color:{accent}'>"
        f"<div class='hero-label'>{_e(label)}</div>"
        f"<div class='hero-value' style='color:{accent}'>{value}</div>"
        f"<div class='hero-note'>{note}</div>"
        "</div>"
    )


_STYLE = f"""
@page {{ size: A4; margin: 14mm 13mm; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 11.5px/1.55 'Segoe UI', 'Noto Sans Arabic', Tahoma, Roboto, Arial, sans-serif; color: {INK}; background: #fff; }}
body[dir="rtl"] {{ direction: rtl; }}
.logo {{ display: inline-flex; align-items: center; gap: 9px; }}
.wordmark {{ font-size: 20px; font-weight: 800; letter-spacing: -0.03em; color: {VIOLET}; }}
.topline {{ display: flex; align-items: center; justify-content: space-between; }}
.masthead {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }}
.masthead-meta {{ text-align: end; font-size: 9.5px; color: #6b6478; line-height: 1.55; }}
.masthead-meta b {{ color: {VIOLET}; }}
.stars {{ letter-spacing: 1px; }}
.stars .on {{ color: #D9A400; }}
.stars .off {{ color: #e4e0ec; }}
.business-line {{ display: inline-flex; align-items: center; gap: 6px; font-weight: 700; color: {INK}; }}
.brand-sub {{ color: #6b6478; font-size: 10.5px; letter-spacing: 0.08em; text-transform: uppercase; font-weight: 700; }}
.rule {{ height: 3px; background: {VIOLET}; border-radius: 2px; margin: 12px 0 0; }}
.eyebrow {{ margin-top: 22px; font-size: 10px; font-weight: 800; letter-spacing: 0.14em; text-transform: uppercase; color: {MAGENTA}; }}
h1 {{ font-size: 27px; line-height: 1.15; margin: 6px 0 3px; letter-spacing: -0.025em; }}
.period {{ color: #6b6478; font-size: 11.5px; }}
.heroes {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 9px; margin: 20px 0 16px; }}
.hero {{ border: 1px solid #e9e4f1; border-top: 3px solid; border-radius: 9px; padding: 11px 12px; background: #fff; }}
.hero-label {{ font-size: 8.5px; font-weight: 800; letter-spacing: 0.11em; text-transform: uppercase; color: #8a8398; }}
.hero-value {{ font-size: 25px; font-weight: 800; margin-top: 5px; line-height: 1; letter-spacing: -0.02em; }}
.hero-value small {{ font-size: 11px; font-weight: 700; }}
.hero-note {{ font-size: 9.5px; color: #8a8398; margin-top: 5px; }}
.summary {{ font-size: 12px; line-height: 1.65; background: {FOG}; border-radius: 9px; padding: 12px 14px; }}
.fixes {{ margin-top: 16px; }}
.fixes h2 {{ font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; color: {MAGENTA}; margin: 0 0 6px; }}
.fix {{ padding: 6px 10px; margin: 5px 0; border-inline-start: 3px solid {AMBER}; background: #fffaf1; border-radius: 0 6px 6px 0; font-size: 11.5px; }}
.pagebreak {{ page-break-after: always; break-after: page; }}
.details {{ margin-top: 6px; }}
h2 {{ font-size: 12px; margin: 20px 0 6px; color: {VIOLET}; text-transform: uppercase; letter-spacing: 0.08em; }}
h2.details-title {{ font-size: 16px; letter-spacing: -0.01em; text-transform: none; margin-top: 14px; }}
table {{ width: 100%; border-collapse: collapse; }}
td {{ padding: 5px 0; border-bottom: 1px solid #f0edf5; vertical-align: top; }}
td.k {{ color: #6b6478; width: 45%; }}
td.v {{ text-align: end; font-weight: 600; }}
.bar {{ height: 9px; border-radius: 5px; background: #f0edf5; overflow: hidden; display: flex; direction: ltr; }}
.bar span {{ height: 100%; }}
.cmp {{ width: 100%; border-collapse: collapse; font-size: 10.5px; }}
.cmp th {{ text-align: start; font-size: 8.5px; letter-spacing: 0.08em; text-transform: uppercase; color: #8a8398; padding: 4px 5px; border-bottom: 1px solid #e9e4f1; }}
.cmp td {{ padding: 5px; border-bottom: 1px solid #f0edf5; vertical-align: top; }}
.cmp th.num, .cmp td.num {{ text-align: end; font-variant-numeric: tabular-nums; }}
.cmp tr.you td {{ font-weight: 700; color: {VIOLET}; }}
.muted {{ color: #8a8398; }}
.footer {{ margin-top: 26px; border-top: 1px solid #e9e4f1; padding-top: 8px; font-size: 9.5px; color: #8a8398; }}
"""


def _headline(snapshot: dict, c: dict) -> tuple[str, str]:
    """(hero cards HTML, summary paragraph) for one location.

    Shared by the single-location report and each page of the portfolio, so
    a number can never read differently in the two documents. Only facts that
    exist are rendered: a missing source is an absent card, not a zero.
    """
    health = snapshot.get("health") or {}
    reviews = snapshot.get("reviews") or {}
    messaging = snapshot.get("messaging") or {}
    tickets = snapshot.get("tickets") or {}
    score = health.get("score")
    grade = health.get("grade") or ""

    cards: list[str] = []
    if score is not None:
        cards.append(_hero(
            c["health"],
            f"{_num(score)}<small>{c['out_of']}</small>",
            _e(c["grades"].get(grade, grade.title())),
            _grade_color(grade),
        ))
    if reviews.get("count"):
        cards.append(_hero(
            c["reviews"], _num(reviews.get("count")),
            c["avg_stars"].format(n=_e(reviews.get("avg_rating") or "&mdash;")),
            MAGENTA,
        ))
        cards.append(_hero(
            c["reply_rate"], _pct(reviews.get("reply_rate_pct")),
            c["replied"].format(n=_num(reviews.get("replied"))), GREEN,
        ))
    total_messages = (messaging.get("messages_in") or 0) + (messaging.get("messages_out") or 0)
    if total_messages:
        cards.append(_hero(
            c["messages"], _num(total_messages),
            c["conversations"].format(n=_num(messaging.get("conversations_in"))), CORAL,
        ))

    bits: list[str] = []
    if score is not None:
        bits.append(c["summary_health"].format(
            score=_num(score), grade=_e(c["grades"].get(grade, grade.title()))
        ))
    if reviews.get("count"):
        bits.append(c["summary_reviews"].format(
            count=_num(reviews.get("count")),
            avg=_e(reviews.get("avg_rating") or "&mdash;"),
            pct=_pct(reviews.get("reply_rate_pct")),
        ))
    if total_messages:
        bits.append(c["summary_messages"].format(
            total=_num(total_messages),
            conv=_num(messaging.get("conversations_in")),
            frt=_duration(messaging.get("median_first_response_seconds")),
        ))
    if tickets.get("opened") or tickets.get("resolved"):
        bits.append(c["summary_tickets"].format(
            opened=_num(tickets.get("opened")), resolved=_num(tickets.get("resolved"))
        ))

    hero_block = f"<div class='heroes'>{''.join(cards)}</div>" if cards else ""
    return hero_block, (" ".join(bits) or c["summary_none"])


def _compare_table(snapshot: dict, c: dict) -> str:
    """The competitor comparison section, or "" when the tenant saved none."""
    comp = snapshot.get("competitors") or {}
    places = comp.get("places") or []
    own = comp.get("own") or {}
    if not places:
        return ""

    def cells(business: str, rating, reviews, month_reviews, reply) -> str:
        return (
            f"<tr><td>{business}</td>"
            f"<td class='num'>{_e(rating) if rating is not None else '&mdash;'}</td>"
            f"<td class='num'>{_num(reviews) if reviews is not None else '&mdash;'}</td>"
            f"<td class='num'>{_num(month_reviews) if month_reviews is not None else '&mdash;'}</td>"
            f"<td class='num'>{_pct(reply) if reply is not None else '&mdash;'}</td></tr>"
        )

    own_label = (
        f"{_e(own.get('name') or '')} "
        f"<span class='muted'>({_e(c['compare_you'])})</span>"
    )
    rows = cells(
        own_label,
        own.get("rating"),
        own.get("review_count"),
        own.get("month_reviews"),
        own.get("reply_rate_pct"),
    ).replace("<tr>", "<tr class='you'>", 1)
    rows += "".join(
        cells(
            _e(p.get("name") or "&mdash;"),
            p.get("rating"),
            p.get("review_count"),
            p.get("month_reviews"),
            p.get("reply_rate_pct"),
        )
        for p in places
    )
    return (
        f"<h2>{_e(c['compare'])}</h2>"
        "<table class='cmp'><thead><tr>"
        f"<th>{_e(c['compare_business'])}</th>"
        f"<th class='num'>{_e(c['compare_rating'])}</th>"
        f"<th class='num'>{_e(c['compare_reviews'])}</th>"
        f"<th class='num'>{_e(c['compare_month_reviews'])}</th>"
        f"<th class='num'>{_e(c['compare_reply'])}</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
        f"<div class='muted' style='margin-top:4px'>{_e(c['compare_note'])}</div>"
    )


def render_report(snapshot: dict) -> str:
    """The full HTML document for one snapshot, in the tenant's language."""
    language = "ar" if str(snapshot.get("language") or "en").startswith("ar") else "en"
    c = _COPY[language]
    direction = "rtl" if language == "ar" else "ltr"

    branch = snapshot.get("branch") or {}
    branch_name = branch.get("name") or ("موقعك" if language == "ar" else "Your location")
    month = str(snapshot.get("month") or "")[:7]
    health = snapshot.get("health") or {}
    reviews = snapshot.get("reviews") or {}
    messaging = snapshot.get("messaging") or {}
    tickets = snapshot.get("tickets") or {}
    rank = snapshot.get("rank")
    steps = snapshot.get("next_steps") or []
    score = health.get("score")
    grade = health.get("grade") or ""

    sentiment = reviews.get("sentiment") or {}
    pos = int(sentiment.get("positive") or 0)
    neg = int(sentiment.get("negative") or 0)
    neu = int(sentiment.get("neutral") or 0)
    judged = pos + neg + neu or 1
    sentiment_bar = (
        "<div class='bar' aria-hidden>"
        f"<span style='width:{pos * 100 / judged:.1f}%;background:{GREEN}'></span>"
        f"<span style='width:{neu * 100 / judged:.1f}%;background:#D9A400'></span>"
        f"<span style='width:{neg * 100 / judged:.1f}%;background:#B3223C'></span>"
        "</div>"
        f"<div class='muted' style='margin-top:4px'>{c['sentiment'].format(pos=pos, neu=neu, neg=neg)}</div>"
    )

    heroes_block, summary = _headline(snapshot, c)

    fixes = "".join(
        f"<div class='fix'>{_e(_fix_text(step, language))}</div>" for step in steps
    ) or f"<p class='muted'>{c['all_good']}</p>"

    def row(key: str, value: str) -> str:
        return f"<tr><td class='k'>{_e(key)}</td><td class='v'>{value}</td></tr>"

    response_rows = "".join([
        row(c["median_frt"], _duration(messaging.get("median_first_response_seconds"))),
        row(c["answered"], f"{_num(messaging.get('conversations_replied'))} / {_num(messaging.get('conversations_in'))}"),
        row(c["messages_in"], _num(messaging.get("messages_in"))),
        row(c["messages_out"], _num(messaging.get("messages_out"))),
        row(c["followers"], _num(messaging.get("followers_end"))),
    ])
    work_rows = "".join([
        row(c["tickets_opened"], _num(tickets.get("opened"))),
        row(c["tickets_resolved"], _num(tickets.get("resolved"))),
        row(c["open_now"], _num(tickets.get("open_now"))),
        row(c["overdue"], _num(tickets.get("overdue"))),
        row(c["posts"], _num(snapshot.get("posts"))),
    ])
    visibility = ""
    if rank:
        visibility = (
            f"<h2>{c['visibility']}</h2><table>"
            + row(c["keyword"], _e(rank.get("keyword")))
            + row(c["avg_rank"], f"#{_e(rank.get('avg_rank'))}")
            + row(c["top3"], _pct(round((rank.get("top3_share") or 0) * 100)))
            + row(c["found"], _pct(round((rank.get("found_share") or 0) * 100)))
            + row(c["grid"], f"{_e(rank.get('grid_size'))}&times;{_e(rank.get('grid_size'))}")
            + "</table>"
        )

    # ── Page 2+: only sections that actually have data ────────────────
    detail_parts: list[str] = []
    if any(messaging.get(k) for k in (
        "messages_in", "messages_out", "conversations_in",
        "median_first_response_seconds", "followers_end",
    )):
        detail_parts.append(f"<h2>{c['response']}</h2><table>{response_rows}</table>")
    if pos + neg + neu > 0:
        detail_parts.append(f"<h2>{c['customers']}</h2>{sentiment_bar}")
    if visibility:
        detail_parts.append(visibility)
    compare_html = _compare_table(snapshot, c)
    if compare_html:
        detail_parts.append(compare_html)
    if any((tickets.get(k) or 0) for k in ("opened", "resolved", "open_now", "overdue")) or snapshot.get("posts"):
        detail_parts.append(f"<h2>{c['work']}</h2><table>{work_rows}</table>")
    pos_summary = snapshot.get("pos")
    if pos_summary:
        pos_rows = row(c["revenue"], _e(pos_summary.get("revenue"))) + row(
            c["orders"], _num(pos_summary.get("orders"))
        )
        hours = pos_summary.get("peak_hours") or []
        if hours and max(hours) > 0:
            busiest = max(range(len(hours)), key=lambda h: hours[h])
            pos_rows += row(c["busiest_hour"], f"{busiest:02d}:00")
        best = "".join(
            f"<div class='fix'>{_e(i.get('name'))} &middot; {_num(i.get('quantity'))}</div>"
            for i in (pos_summary.get("top_items") or [])[:5]
        )
        detail_parts.append(
            f"<h2>{c['best_sellers']} (Foodics)</h2><table>{pos_rows}</table>{best}"
        )
    details_body = "".join(detail_parts)
    # Page 2 exists only when there is something to break down: a quiet month
    # is one honest page, not a page of zeros.
    page_two = (
        f"""<div class="pagebreak"></div>
  <div class="details">
    <div class="topline">
      {_logo_mark()}
      <span class="brand-sub">{_e(branch_name)} &middot; {c['period'].format(month=_e(month))}</span>
    </div>
    <div class="rule"></div>
    <h2 class="details-title">{c['details']}</h2>
    {details_body}
    <h2>{c['method']}</h2>
    <p class="muted">{c['method_body']}</p>
  </div>"""
        if details_body
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="{language}" dir="{direction}">
<head><meta charset="utf-8"><title>{c['title'].format(branch=_e(branch_name), month=_e(month))}</title>
<style>{_STYLE}</style></head>
<body dir="{direction}">
  <div class="masthead">
    {_logo_mark()}
    <div class="masthead-meta">
      <div><b>it@sayvors.com</b> &middot; sayvors.com</div>
      <div>{_e(datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M'))} UTC</div>
      <div>{c['brand_sub']}</div>
    </div>
  </div>
  <div class="rule"></div>

  <div class="eyebrow">{c['eyebrow']}</div>
  <h1>{_e(branch_name)}</h1>
  <div class="period">
    <span class="business-line">
      {_google_mark()} Google Business Profile
      {_stars(reviews.get('avg_rating'))}
      <span>{_e(reviews.get('avg_rating') or '&mdash;')} &middot; {_num(reviews.get('count'))}</span>
    </span>
    &nbsp;&middot;&nbsp; {c['period'].format(month=_e(month))}
  </div>

  <div class="heroes">{heroes_block}</div>
  <div class="summary">{summary}</div>

  <div class="fixes">
    <h2>{c['fixes']}</h2>
    {fixes}
  </div>

  {page_two}
  <div class="footer">{c['footer'].format(month=_e(month))}</div>
</body>
</html>"""


def render_portfolio(snapshots: list[dict]) -> str:
    """Every location in ONE document: a business cover, an index, then a
    page per location (the same sections as the single report)."""
    if not snapshots:
        raise ValueError("portfolio needs at least one location")
    first = snapshots[0]
    language = "ar" if str(first.get("language") or "en").startswith("ar") else "en"
    c = _COPY[language]
    direction = "rtl" if language == "ar" else "ltr"
    month = str(first.get("month") or "")[:7]
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

    scores = [
        (s.get("health") or {}).get("score")
        for s in snapshots
        if (s.get("health") or {}).get("score") is not None
    ]
    avg_health = round(sum(scores) / len(scores)) if scores else None
    total_reviews = sum((s.get("reviews") or {}).get("count") or 0 for s in snapshots)
    total_messages = sum(
        ((s.get("messaging") or {}).get("messages_in") or 0)
        + ((s.get("messaging") or {}).get("messages_out") or 0)
        for s in snapshots
    )
    cover_cards = "".join([
        _hero(c["locations"], _num(len(snapshots)), "", VIOLET),
        _hero(
            c["health"],
            f"{_num(avg_health)}<small>{c['out_of']}</small>" if avg_health is not None else "&mdash;",
            "", _grade_color("good"),
        ),
        _hero(c["reviews"], _num(total_reviews), "", MAGENTA),
        _hero(c["messages"], _num(total_messages), "", CORAL),
    ])
    index_rows = "".join(
        f"<tr><td class='k'>{_e((s.get('branch') or {}).get('name') or '&mdash;')}</td>"
        f"<td class='v'>{_num((s.get('health') or {}).get('score'))} / 100 &middot; "
        f"{_num((s.get('reviews') or {}).get('count'))} {_e(c['reviews'].lower())}</td></tr>"
        for s in snapshots
    )

    pages: list[str] = []
    for s in snapshots:
        branch = s.get("branch") or {}
        reviews = s.get("reviews") or {}
        messaging = s.get("messaging") or {}
        tickets = s.get("tickets") or {}
        rank = s.get("rank")
        pos_n = int((reviews.get("sentiment") or {}).get("positive") or 0)
        neg_n = int((reviews.get("sentiment") or {}).get("negative") or 0)
        neu_n = int((reviews.get("sentiment") or {}).get("neutral") or 0)
        judged = pos_n + neg_n + neu_n or 1
        sentiment = (
            "<div class='bar' aria-hidden>"
            f"<span style='width:{pos_n * 100 / judged:.1f}%;background:{GREEN}'></span>"
            f"<span style='width:{neu_n * 100 / judged:.1f}%;background:#D9A400'></span>"
            f"<span style='width:{neg_n * 100 / judged:.1f}%;background:#B3223C'></span>"
            "</div>"
            f"<div class='muted' style='margin-top:4px'>{c['sentiment'].format(pos=pos_n, neu=neu_n, neg=neg_n)}</div>"
        ) if (pos_n + neg_n + neu_n) else ""
        heroes_block, summary = _headline(s, c)
        rank_html = ""
        if rank:
            rank_html = (
                f"<h2>{c['visibility']}</h2><table>"
                f"<tr><td class='k'>{_e(c['keyword'])}</td><td class='v'>{_e(rank.get('keyword'))}</td></tr>"
                f"<tr><td class='k'>{_e(c['avg_rank'])}</td><td class='v'>#{_e(rank.get('avg_rank'))}</td></tr>"
                f"<tr><td class='k'>{_e(c['top3'])}</td><td class='v'>{_pct(round((rank.get('top3_share') or 0) * 100))}</td></tr>"
                "</table>"
            )
        work_html = (
            f"<h2>{c['work']}</h2><table>"
            f"<tr><td class='k'>{_e(c['tickets_opened'])}</td><td class='v'>{_num(tickets.get('opened'))}</td></tr>"
            f"<tr><td class='k'>{_e(c['tickets_resolved'])}</td><td class='v'>{_num(tickets.get('resolved'))}</td></tr>"
            f"<tr><td class='k'>{_e(c['open_now'])}</td><td class='v'>{_num(tickets.get('open_now'))}</td></tr>"
            f"<tr><td class='k'>{_e(c['posts'])}</td><td class='v'>{_num(s.get('posts'))}</td></tr>"
            "</table>"
        )
        compare_html = _compare_table(s, c)
        pages.append(
            f"""<div class="pagebreak"></div>
  <div class="topline">
    {_logo_mark()}
    <span class="brand-sub">{_e(branch.get('name') or '')} &middot; {_e(month)}</span>
  </div>
  <div class="rule"></div>
  <h1>{_e(branch.get('name') or '&mdash;')}</h1>
  <div class="period">
    <span class="business-line">
      {_google_mark()} Google Business Profile
      {_stars(reviews.get('avg_rating'))}
      <span>{_e(reviews.get('avg_rating') or '&mdash;')} &middot; {_num(reviews.get('count'))}</span>
    </span>
  </div>
  {heroes_block}
  <div class="summary">{summary}</div>
  {sentiment}
  {rank_html}
  {compare_html}
  {work_html}
"""
        )

    return f"""<!DOCTYPE html>
<html lang="{language}" dir="{direction}">
<head><meta charset="utf-8"><title>{c['title'].format(branch=_e(c['portfolio_title']), month=_e(month))}</title>
<style>{_STYLE}</style></head>
<body dir="{direction}">
  <div class="masthead">
    {_logo_mark()}
    <div class="masthead-meta">
      <div><b>it@sayvors.com</b> &middot; sayvors.com</div>
      <div>{_e(generated)} UTC</div>
      <div>{c['brand_sub']}</div>
    </div>
  </div>
  <div class="rule"></div>

  <div class="eyebrow">{c['portfolio_eyebrow']}</div>
  <h1>{c['portfolio_title']}</h1>
  <div class="period">{c['period'].format(month=_e(month))} &middot; {_num(len(snapshots))} {_e(c['locations'].lower())}</div>

  <div class="heroes">{cover_cards}</div>

  <h2>{c['portfolio_index']}</h2>
  <table>{index_rows}</table>
{''.join(pages)}
  <div class="footer">{c['footer'].format(month=_e(month))}</div>
</body>
</html>"""
