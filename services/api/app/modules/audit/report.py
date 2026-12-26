"""Build and render the free Sayvors online-presence audit report.

Pure, deterministic scoring from the collected snapshot (no LLM): each check
has a fixed weight and an explicit pass/warn/fail/unknown status, so the PDF
is explainable and repeatable. The HTML renderer is bilingual (EN/AR) and uses
the existing Chromium PDF pipeline with a Pillow fallback so a PDF is still
produced in local/dev environments without a browser binary.
"""
from __future__ import annotations

import asyncio
import html as _html
import io
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VIOLET = "#3D1D6E"
MAGENTA = "#B0338A"
CORAL = "#FF4F6E"
INK = "#14101F"
BODY = "#4A4266"
MUTED = "#7C7399"
FOG = "#F4F2F7"
LINE = "#E9E4F1"
GREEN = "#0F8A5F"
AMBER = "#B26A00"
RED = "#B3223C"

GRADE_COLORS = {
    "excellent": GREEN,
    "good": "#2F7D32",
    "fair": AMBER,
    "weak": RED,
    "not_started": VIOLET,
}


def _e(value: Any) -> str:
    return _html.escape(str(value if value is not None else ""))


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def _txt(language: str, en: str, ar: str) -> str:
    return ar if language == "ar" else en


def _grade_for(score: int | None, no_business: bool) -> str:
    if no_business or score is None:
        return "not_started"
    if score >= 85:
        return "excellent"
    if score >= 70:
        return "good"
    if score >= 50:
        return "fair"
    return "weak"


def _pct(value: int, total: int) -> str:
    return f"{round(100 * value / total)}%" if total else "—"


def build_audit_report(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Turn a collected snapshot into the stored report/audit result."""
    language = "ar" if str(snapshot.get("language") or "en").startswith("ar") else "en"
    business = dict(snapshot.get("business") or {})
    reviews = dict(snapshot.get("reviews") or {})
    website = dict(snapshot.get("website") or {})
    no_business = bool(snapshot.get("no_business_yet"))
    limited = bool(snapshot.get("limited"))
    source = str(snapshot.get("source") or "none")
    warnings = [str(item)[:300] for item in (snapshot.get("warnings") or [])][:8]
    generated_at = str(snapshot.get("generated_at") or datetime.now(timezone.utc).isoformat())

    checks: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []

    def add_check(
        key: str,
        weight: int,
        status: str,
        label_en: str,
        label_ar: str,
        detail_en: str,
        detail_ar: str,
    ) -> None:
        points = weight if status == "pass" else (round(weight * 0.5) if status == "warn" else 0)
        checks.append({
            "key": key,
            "weight": weight,
            "status": status,
            "points": points,
            "label": _txt(language, label_en, label_ar),
            "label_en": label_en,
            "detail": _txt(language, detail_en, detail_ar),
            "detail_en": detail_en,
        })

    def add_rec(key: str, priority: str, en: str, ar: str) -> None:
        if not any(item["key"] == key for item in recommendations):
            recommendations.append({
                "key": key,
                "priority": priority,
                "text": _txt(language, en, ar),
                "text_en": en,
            })

    if no_business:
        setup_recs = [
            (
                "setup_profile", "high",
                "Create or claim your free Google Business Profile for the business; this is the foundation for Maps and Search visibility.",
                "أنشئ أو استلم ملف Google Business Profile المجاني لنشاطك؛ هذا أساس الظهور في Maps والبحث.",
            ),
            (
                "setup_core", "high",
                "Add the exact business name, primary category, address/service area, phone number and website link.",
                "أضف اسم النشاط الدقيق والتصنيف الرئيسي والعنوان أو منطقة الخدمة ورقم الهاتف ورابط الموقع.",
            ),
            (
                "setup_hours", "medium",
                "Set regular and special opening hours (including holidays) so customers know when you are open.",
                "حدّد ساعات العمل العادية والاستثنائية (بما فيها الأعياد) ليعرف العملاء أوقات عملك.",
            ),
            (
                "setup_photos", "medium",
                "Upload at least 10 real photos: storefront, interior, team, products/services and logo/cover.",
                "ارفع 10 صور حقيقية على الأقل: الواجهة والداخل والفريق والمنتجات/الخدمات والشعار/الغلاف.",
            ),
            (
                "setup_reviews", "medium",
                "Ask your first 10 happy customers for Google reviews and reply to every review.",
                "اطلب من أول 10 عملاء راضين تقييمك على Google وردّ على كل تقييم.",
            ),
            (
                "setup_posts", "low",
                "Publish a Google post or offer every week with current photos and a clear call to action.",
                "انشر منشوراً أو عرضاً على Google أسبوعياً مع صور حديثة ودعوة واضحة للتواصل.",
            ),
        ]
        for key, priority, en, ar in setup_recs:
            add_rec(key, priority, en, ar)
        score = None
        grade = "not_started"
        summary = _txt(
            language,
            "No Google Business Profile is linked yet. Creating and completing your profile is the highest-impact first step for local visibility; follow the setup plan below.",
            "لا يوجد ملف Google Business Profile مرتبط بعد. إنشاء الملف وإكماله هو أهم خطوة أولى للظهور المحلي؛ اتبع خطة الإعداد أدناه.",
        )
        summary_en = (
            "No Google Business Profile is linked yet. Creating and completing your "
            "profile is the highest-impact first step for local visibility."
        )
    else:
        # Free Maps source cannot know these fields: mark unknown rather than
        # penalizing the business for the data source's limits.
        def unknown_if_limited(key: str, weight: int, label_en: str, label_ar: str) -> bool:
            if limited and key in ("phone", "website", "hours", "photos", "description", "status"):
                add_check(
                    key, weight, "unknown", label_en, label_ar,
                    "Not available from the free Google Maps data source; verify on your Google Business Profile.",
                    "غير متاح من مصدر Google Maps المجاني؛ تحقق منه في ملف Google Business Profile.",
                )
                return True
            return False

        # ── Profile completeness ───────────────────────────────────────
        name = _clean(business.get("name"))
        add_check(
            "name", 12,
            "pass" if name else "fail",
            "Business name", "اسم النشاط",
            f"Name shown: {name}" if name else "No business name was returned.",
            f"الاسم الظاهر: {name}" if name else "لم يُرجع اسم النشاط.",
        )
        if not name:
            add_rec("name", "high", "Set your exact business name.", "حدّد اسم نشاطك الدقيق.")

        category = _clean(business.get("category"))
        add_check(
            "category", 10,
            "pass" if category else "fail",
            "Primary category", "التصنيف الرئيسي",
            f"Primary category: {category}" if category else "No primary category was returned.",
            f"التصنيف الرئيسي: {category}" if category else "لم يُرجع تصنيف رئيسي.",
        )
        if not category:
            add_rec(
                "category", "high",
                "Choose the most specific primary category and add relevant secondary categories.",
                "اختر التصنيف الرئيسي الأكثر تحديداً وأضف التصنيفات الثانوية المناسبة.",
            )

        address = _clean(business.get("address"))
        add_check(
            "address", 10,
            "pass" if address else "fail",
            "Address", "العنوان",
            f"Address: {address}" if address else "No address was returned.",
            f"العنوان: {address}" if address else "لم يُرجع عنوان.",
        )
        if not address:
            add_rec("address", "high", "Add your full address or service area.", "أضف عنوانك الكامل أو منطقة الخدمة.")

        for key, weight, label_en, label_ar, value in (
            ("phone", 12, "Phone number", "رقم الهاتف", _clean(business.get("phone"))),
            ("website", 10, "Website link", "رابط الموقع", _clean(business.get("website"))),
        ):
            if unknown_if_limited(key, weight, label_en, label_ar):
                continue
            add_check(
                key, weight,
                "pass" if value else "fail",
                label_en, label_ar,
                (f"Value: {value}" if value else f"No {label_en.lower()} is set."),
                (f"القيمة: {value}" if value else f"لم يتم ضبط {label_ar}."),
            )
            if not value:
                add_rec(
                    key, "high",
                    f"Add your {label_en.lower()} so customers can act directly from Google.",
                    f"أضف {label_ar} ليتمكن العملاء من التواصل مباشرة من Google.",
                )

        hours = business.get("hours") or []
        has_hours = bool(business.get("has_hours") or hours)
        if not unknown_if_limited("hours", 10, "Opening hours", "ساعات العمل"):
            add_check(
                "hours", 10,
                "pass" if has_hours else "fail",
                "Opening hours", "ساعات العمل",
                "Opening hours are published." if has_hours else "No opening hours were returned.",
                "ساعات العمل منشورة." if has_hours else "لم تُرجع ساعات العمل.",
            )
            if not has_hours:
                add_rec(
                    "hours", "medium",
                    "Publish regular and special opening hours for every day of the week.",
                    "انشر ساعات العمل العادية والاستثنائية لكل أيام الأسبوع.",
                )

        photos = business.get("photo_count")
        photo_count = int(photos) if isinstance(photos, (int, float)) else None
        if not unknown_if_limited("photos", 12, "Photos", "الصور"):
            if photo_count is None:
                add_check(
                    "photos", 12, "unknown", "Photos", "الصور",
                    "Photo count was not available.", "عدد الصور غير متاح.",
                )
            elif photo_count >= 5:
                add_check(
                    "photos", 12, "pass", "Photos", "الصور",
                    f"{photo_count} photo(s) available" + (" (API returns up to 10)" if business.get("photos_capped") else "."),
                    f"{photo_count} صورة متاحة" + (" (الواجهة ترجع حتى 10)" if business.get("photos_capped") else "."),
                )
            else:
                add_check(
                    "photos", 12, "warn" if photo_count > 0 else "fail",
                    "Photos", "الصور",
                    f"Only {photo_count} photo(s) available; aim for 5+.",
                    f"عدد الصور المتاحة {photo_count} فقط؛ استهدف 5 صور أو أكثر.",
                )
                add_rec(
                    "photos", "medium",
                    "Upload at least 5-10 real photos (storefront, team, products, interior).",
                    "ارفع من 5 إلى 10 صور حقيقية (الواجهة، الفريق، المنتجات، الداخل).",
                )

        description = _clean(business.get("description"))
        if not unknown_if_limited("description", 6, "Description", "الوصف"):
            desc_len = len(description or "")
            if desc_len >= 80:
                add_check(
                    "description", 6, "pass", "Business description", "وصف النشاط",
                    f"{desc_len} characters of description.", f"وصف من {desc_len} حرفاً.",
                )
            else:
                add_check(
                    "description", 6, "warn" if desc_len else "fail",
                    "Business description", "وصف النشاط",
                    f"Description is {desc_len} characters; aim for 80+.",
                    f"الوصف {desc_len} حرفاً؛ استهدف 80 حرفاً أو أكثر.",
                )
                add_rec(
                    "description", "medium",
                    "Write a clear description of 80+ characters covering what you offer and where.",
                    "اكتب وصفاً واضحاً من 80 حرفاً أو أكثر يوضح ما تقدمه وأين.",
                )

        status = _clean(business.get("status"))
        if not unknown_if_limited("status", 4, "Profile status", "حالة الملف"):
            operational = status is None or status.upper() == "OPERATIONAL"
            add_check(
                "status", 4,
                "pass" if operational else "fail",
                "Profile status", "حالة الملف",
                f"Google status: {status}" if status else "Google did not report a business status.",
                f"حالة Google: {status}" if status else "لم تُرجع Google حالة النشاط.",
            )
            if not operational:
                add_rec(
                    "status", "high",
                    "Confirm the profile is marked operational (not temporarily or permanently closed).",
                    "تأكد من أن الملف محدد كقائم (غير مغلق مؤقتاً أو نهائياً).",
                )

        # ── Reputation snapshot ────────────────────────────────────────
        rating = reviews.get("rating")
        if isinstance(rating, (int, float)):
            if rating >= 4.0:
                add_check(
                    "rating", 14, "pass", "Customer rating", "تقييم العملاء",
                    f"Google rating: {rating:.1f} / 5.", f"تقييم Google: {rating:.1f} / 5.",
                )
            elif rating >= 3.5:
                add_check(
                    "rating", 14, "warn", "Customer rating", "تقييم العملاء",
                    f"Google rating: {rating:.1f} / 5; below 4.0.", f"تقييم Google: {rating:.1f} / 5؛ أقل من 4.0.",
                )
                add_rec(
                    "rating", "medium",
                    "Reply to recent reviews and ask satisfied customers for fresh reviews.",
                    "ردّ على التقييمات الحديثة واطلب تقييمات جديدة من العملاء الراضين.",
                )
            else:
                add_check(
                    "rating", 14, "fail", "Customer rating", "تقييم العملاء",
                    f"Google rating: {rating:.1f} / 5.", f"تقييم Google: {rating:.1f} / 5.",
                )
                add_rec(
                    "rating", "high",
                    "Address the causes of low ratings publicly and ask happy customers for reviews.",
                    "عالج أسباب التقييمات المنخفضة علناً واطلب تقييمات من العملاء الراضين.",
                )
        else:
            add_check(
                "rating", 14, "unknown", "Customer rating", "تقييم العملاء",
                "No rating was returned.", "لم يُرجع تقييم.",
            )

        review_count = reviews.get("count")
        if isinstance(review_count, (int, float)):
            count = int(review_count)
            if count >= 20:
                add_check(
                    "review_volume", 10, "pass", "Review volume", "عدد التقييمات",
                    f"{count} Google reviews.", f"{count} تقييم على Google.",
                )
            elif count >= 5:
                add_check(
                    "review_volume", 10, "warn", "Review volume", "عدد التقييمات",
                    f"{count} Google reviews; 20+ builds stronger trust.", f"{count} تقييم على Google؛ 20+ يعزز الثقة.",
                )
                add_rec(
                    "review_volume", "medium",
                    "Ask recent customers for Google reviews (a short direct link works best).",
                    "اطلب من العملاء الأخيرين تقييمات على Google (أفضل طريقة رابط مباشر قصير).",
                )
            else:
                add_check(
                    "review_volume", 10, "fail", "Review volume", "عدد التقييمات",
                    f"Only {count} Google reviews.", f"{count} تقييم فقط على Google.",
                )
                add_rec(
                    "review_volume", "high",
                    "Ask your first 10 customers for honest Google reviews and reply to each.",
                    "اطلب من أول 10 عملاء تقييمات صادقة على Google وردّ على كل منها.",
                )
        else:
            add_check(
                "review_volume", 10, "unknown", "Review volume", "عدد التقييمات",
                "Review count was not returned.", "لم يُرجع عدد التقييمات.",
            )

        sample_size = int(reviews.get("sample_size") or 0)
        low = int(reviews.get("low_star_recent") or 0)
        if sample_size >= 3:
            share = low / sample_size
            if share <= 0.2:
                add_check(
                    "recent_reviews", 10, "pass", "Recent review sentiment", "تقييمات حديثة",
                    f"{low} of {sample_size} sampled reviews are 1-2 stars.", f"{low} من {sample_size} تقييمات مفحوصة بنجمة أو نجمتين.",
                )
            elif share <= 0.4:
                add_check(
                    "recent_reviews", 10, "warn", "Recent review sentiment", "تقييمات حديثة",
                    f"{low} of {sample_size} sampled reviews are 1-2 stars.", f"{low} من {sample_size} تقييمات مفحوصة بنجمة أو نجمتين.",
                )
                add_rec(
                    "recent_reviews", "medium",
                    "Reply promptly and constructively to recent low-star reviews.",
                    "ردّ بسرعة وبأسلوب بناء على التقييمات المنخفضة الحديثة.",
                )
            else:
                add_check(
                    "recent_reviews", 10, "fail", "Recent review sentiment", "تقييمات حديثة",
                    f"{low} of {sample_size} sampled reviews are 1-2 stars.", f"{low} من {sample_size} تقييمات مفحوصة بنجمة أو نجمتين.",
                )
                add_rec(
                    "recent_reviews", "high",
                    "Reply to recent negative reviews, fix the root cause and invite customers to share updated feedback.",
                    "ردّ على التقييمات السلبية الحديثة وعالج السبب وادعُ العملاء لمشاركة تجربة محدثة.",
                )
        else:
            add_check(
                "recent_reviews", 10, "unknown", "Recent review sentiment", "تقييمات حديثة",
                "Not enough recent review text was returned to judge sentiment.",
                "لم يُرجع نص كافٍ من التقييمات الحديثة لتقييم الانطباع.",
            )

        # ── Website basics (only when a website is known) ─────────────
        website_url = _clean(business.get("website")) or _clean(website.get("url"))
        if website_url and not limited:
            if not website.get("checked") or website.get("error"):
                add_check(
                    "website_reachable", 10, "fail", "Website reachable", "الموقع متاح",
                    f"Could not load {website_url} ({website.get('error') or 'unreachable'}).",
                    f"تعذّر تحميل {website_url} ({website.get('error') or 'غير قابل للوصول'}).",
                )
                add_rec(
                    "website_reachable", "high",
                    "Make sure the website link on your Google profile loads correctly for visitors.",
                    "تأكد من أن رابط الموقع في ملف Google يعمل بشكل صحيح للزوار.",
                )
            else:
                reachable = bool(website.get("reachable"))
                add_check(
                    "website_reachable", 10, "pass" if reachable else "fail",
                    "Website reachable", "الموقع متاح",
                    f"Homepage returned HTTP {website.get('status_code')}.",
                    f"الصفحة الرئيسية أعادت HTTP {website.get('status_code')}.",
                )
                https = bool(website.get("https"))
                add_check(
                    "website_https", 8, "pass" if https else "fail",
                    "HTTPS enabled", "تفعيل HTTPS",
                    "The website uses HTTPS." if https else "The website does not use HTTPS.",
                    "الموقع يستخدم HTTPS." if https else "الموقع لا يستخدم HTTPS.",
                )
                if not https:
                    add_rec(
                        "website_https", "high",
                        "Enable HTTPS and redirect http:// visitors to https://.",
                        "فعّل HTTPS وأعد توجيه زوار http:// إلى https://.",
                    )
                if reachable:
                    viewport = bool(website.get("viewport"))
                    add_check(
                        "website_mobile", 5, "pass" if viewport else "warn",
                        "Mobile viewport", "عرض الجوال",
                        "Mobile viewport meta tag is present." if viewport else "No mobile viewport meta tag was found.",
                        "وسم عرض الجوال موجود." if viewport else "لم يُعثر على وسم عرض الجوال.",
                    )
                    if not viewport:
                        add_rec(
                            "website_mobile", "medium",
                            "Add a responsive mobile viewport so the site is readable on phones.",
                            "أضف وسم عرض جوال متجاوب ليظهر الموقع بشكل مناسب على الهواتف.",
                        )
                    has_title = bool(_clean(website.get("title")))
                    has_desc = bool(_clean(website.get("description")))
                    meta_status = "pass" if has_title and has_desc else ("warn" if has_title or has_desc else "fail")
                    add_check(
                        "website_meta", 4, meta_status,
                        "Page title & description", "عنوان الصفحة ووصفها",
                        f"Title: {'yes' if has_title else 'no'}; meta description: {'yes' if has_desc else 'no'}.",
                        f"العنوان: {'نعم' if has_title else 'لا'}؛ الوصف التعريفي: {'نعم' if has_desc else 'لا'}.",
                    )
                    if meta_status != "pass":
                        add_rec(
                            "website_meta", "low",
                            "Add a clear page title and meta description with your main service and city.",
                            "أضف عنوان صفحة ووصفاً تعريفياً واضحين يتضمنان خدمتك الرئيسية والمدينة.",
                        )

        scored = [c for c in checks if c["status"] != "unknown"]
        total_weight = sum(c["weight"] for c in scored)
        total_points = sum(c["points"] for c in scored)
        score = round(100 * total_points / total_weight) if total_weight else None
        grade = _grade_for(score, False)
        passed = sum(1 for c in scored if c["status"] == "pass")
        needs_work = sum(1 for c in scored if c["status"] in ("warn", "fail"))
        grade_en = {"excellent": "Excellent", "good": "Good", "fair": "Fair", "weak": "Weak"}.get(grade, grade)
        grade_ar = {"excellent": "ممتاز", "good": "جيد", "fair": "متوسط", "weak": "ضعيف"}.get(grade, grade)
        top_en = recommendations[0]["text_en"] if recommendations else "Keep your profile fresh with weekly posts and photos."
        top_ar = recommendations[0]["text"] if recommendations else "حافظ على تحديث ملفك بمنشورات وصور أسبوعية."
        summary = _txt(
            language,
            f"{name or 'Your business'} scores {score}/100 ({grade_en}). {passed} of {len(scored)} checks passed and {needs_work} need attention. Top priority: {top_en}",
            f"{(name or 'نشاطك')} حصل على {score}/100 ({grade_ar}). نجح {passed} من {len(scored)} فحصاً وتحتاج {needs_work} إلى تحسين. الأولوية الأولى: {top_ar}",
        )
        summary_en = (
            f"{name or 'Your business'} scores {score}/100 ({grade_en}). "
            f"{passed} of {len(scored)} checks passed and {needs_work} need attention. "
            f"Top priority: {top_en}"
        )

    # Sort recommendations: high priority first, then medium, low; keep order.
    priority_rank = {"high": 0, "medium": 1, "low": 2}
    recommendations = sorted(
        recommendations, key=lambda item: priority_rank.get(item.get("priority"), 9)
    )[:8]

    return {
        "version": 1,
        "language": language,
        "generated_at": generated_at,
        "no_business_yet": no_business,
        "source": source,
        "limited": limited,
        "warnings": warnings,
        "business": business,
        "reviews": reviews,
        "website": {
            k: website.get(k) for k in (
                "url", "checked", "reachable", "https", "status_code", "title",
                "description", "viewport", "error",
            )
        },
        "score": score,
        "grade": grade,
        "summary": summary,
        "summary_en": summary_en,
        "checks": checks,
        "recommendations": recommendations,
    }


_COPY = {
    "en": {
        "brand_sub": "Free online presence audit",
        "eyebrow": "YOUR ONLINE PRESENCE AT A GLANCE",
        "title": "Online presence audit",
        "score": "Overall score",
        "out_of": "/100",
        "rating": "Google rating",
        "reviews": "Google reviews",
        "photos": "Photos returned",
        "grade": {"excellent": "Excellent", "good": "Good", "fair": "Fair", "weak": "Weak", "not_started": "Not set up yet"},
        "actions": "Priority actions",
        "details": "The details",
        "profile": "Google Business Profile",
        "reputation": "Reputation & reviews",
        "website": "Website basics",
        "check": "Check",
        "status": "Status",
        "detail": "What we found",
        "status_labels": {"pass": "Pass", "warn": "Improve", "fail": "Missing", "unknown": "Not available"},
        "recent_reviews": "Recent reviews sampled",
        "no_business_title": "No Google Business Profile yet",
        "method": "Method & limits",
        "method_body": (
            "This free audit uses public Google Places / Google Maps data for the supplied business and "
            "a safe fetch of the website homepage when one is available. Review text is a small recent sample, "
            "not the full review history. The score is an advisory checklist, not a guarantee of rankings, "
            "revenue or Google action. Sayvors is not affiliated with Google."
        ),
        "footer": "Sayvors · Free online presence audit · Generated {date} · sayvors.com",
        "next_step": "Want help fixing these gaps? Reply to this email or visit sayvors.com.",
    },
    "ar": {
        "brand_sub": "تدقيق الحضور الرقمي المجاني",
        "eyebrow": "نظرة سريعة على حضورك الرقمي",
        "title": "تدقيق الحضور الرقمي",
        "score": "الدرجة الإجمالية",
        "out_of": "/100",
        "rating": "تقييم Google",
        "reviews": "تقييمات Google",
        "photos": "الصور المُرجعة",
        "grade": {"excellent": "ممتاز", "good": "جيد", "fair": "متوسط", "weak": "ضعيف", "not_started": "غير مُهيأ بعد"},
        "actions": "الإجراءات ذات الأولوية",
        "details": "التفاصيل",
        "profile": "ملف Google Business Profile",
        "reputation": "السمعة والتقييمات",
        "website": "أساسيات الموقع الإلكتروني",
        "check": "الفحص",
        "status": "الحالة",
        "detail": "ما وجدناه",
        "status_labels": {"pass": "ناجح", "warn": "يحتاج تحسيناً", "fail": "مفقود", "unknown": "غير متاح"},
        "recent_reviews": "عينة من التقييمات الحديثة",
        "no_business_title": "لا يوجد ملف Google Business Profile بعد",
        "method": "المنهجية والحدود",
        "method_body": (
            "يستخدم هذا التدقيق المجاني بيانات Google Places / Google Maps العامة للنشاط المحدد وجلباً آمناً "
            "لصفحة الموقع الرئيسية عند توفرها. نصوص التقييمات عينة حديثة صغيرة وليست كامل السجل. الدرجة قائمة "
            "إرشادية وليست ضماناً للترتيب أو المبيعات أو استجابة Google. سيفورز غير تابعة لـ Google."
        ),
        "footer": "Sayvors · تدقيق الحضور الرقمي المجاني · أُنشئ في {date} · sayvors.com",
        "next_step": "هل تريد المساعدة في معالجة هذه الفجوات؟ ردّ على هذه الرسالة أو زر sayvors.com.",
    },
}


def _status_color(status: str) -> str:
    return {"pass": GREEN, "warn": AMBER, "fail": RED}.get(status, MUTED)


def _style() -> str:
    return f"""
@page {{ size: A4; margin: 14mm 13mm; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 11.5px/1.55 'Segoe UI', Tahoma, 'Noto Naskh Arabic', 'DejaVu Sans', Arial, sans-serif; color: {INK}; background: #fff; }}
body[dir="rtl"] {{ direction: rtl; }}
.logo {{ display: inline-flex; align-items: center; gap: 9px; }}
.wordmark {{ font-size: 20px; font-weight: 800; letter-spacing: -0.03em; color: {VIOLET}; }}
.masthead {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }}
.masthead-meta {{ text-align: end; font-size: 9.5px; color: {MUTED}; line-height: 1.55; }}
.rule {{ height: 3px; background: {VIOLET}; border-radius: 2px; margin: 12px 0 0; }}
.eyebrow {{ margin-top: 22px; font-size: 10px; font-weight: 800; letter-spacing: 0.14em; text-transform: uppercase; color: {MAGENTA}; }}
h1 {{ font-size: 27px; line-height: 1.15; margin: 6px 0 3px; letter-spacing: -0.025em; }}
.period {{ color: {MUTED}; font-size: 11.5px; }}
.heroes {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 9px; margin: 20px 0 16px; }}
.hero {{ border: 1px solid {LINE}; border-top: 3px solid; border-radius: 9px; padding: 11px 12px; background: #fff; }}
.hero-label {{ font-size: 8.5px; font-weight: 800; letter-spacing: 0.11em; text-transform: uppercase; color: {MUTED}; }}
.hero-value {{ font-size: 25px; font-weight: 800; margin-top: 5px; line-height: 1; letter-spacing: -0.02em; }}
.hero-note {{ font-size: 9.5px; color: {MUTED}; margin-top: 5px; }}
.summary {{ font-size: 12px; line-height: 1.65; background: {FOG}; border-radius: 9px; padding: 12px 14px; }}
h2 {{ font-size: 12px; margin: 20px 0 6px; color: {VIOLET}; text-transform: uppercase; letter-spacing: 0.08em; }}
.fixes {{ margin-top: 16px; }}
.fix {{ padding: 6px 10px; margin: 5px 0; border-inline-start: 3px solid {AMBER}; background: #fffaf1; border-radius: 6px; font-size: 11.5px; }}
.fix.high {{ border-color: {RED}; background: #fff5f5; }}
.pagebreak {{ page-break-after: always; break-after: page; }}
table {{ width: 100%; border-collapse: collapse; }}
td, th {{ padding: 6px 7px; border-bottom: 1px solid #f0edf5; vertical-align: top; text-align: start; }}
th {{ font-size: 8.5px; letter-spacing: 0.08em; text-transform: uppercase; color: {MUTED}; border-bottom: 1px solid {LINE}; }}
.chip {{ display: inline-block; border-radius: 999px; padding: 1px 7px; font-size: 9px; font-weight: 700; color: #fff; }}
.review {{ border: 1px solid {LINE}; border-radius: 8px; padding: 8px 10px; margin: 6px 0; font-size: 10.5px; }}
.muted {{ color: {MUTED}; font-size: 10px; }}
.footer {{ margin-top: 24px; border-top: 1px solid {LINE}; padding-top: 8px; font-size: 9.5px; color: {MUTED}; }}
.cta {{ margin-top: 14px; font-size: 11px; font-weight: 700; color: {VIOLET}; }}
"""


def _hero(label: str, value: str, note: str, accent: str = VIOLET) -> str:
    return (
        f"<div class='hero' style='border-top-color:{accent}'>"
        f"<div class='hero-label'>{_e(label)}</div>"
        f"<div class='hero-value' style='color:{accent}'>{_e(value)}</div>"
        f"<div class='hero-note'>{_e(note)}</div>"
        "</div>"
    )


def _logo_mark() -> str:
    import base64
    from functools import lru_cache

    @lru_cache(maxsize=1)
    def _icon() -> str:
        path = Path(__file__).resolve().parents[2] / "assets" / "sayvors_icon.png"
        return base64.b64encode(path.read_bytes()).decode("ascii")

    try:
        src = f"data:image/png;base64,{_icon()}"
    except OSError:
        return "<span class='wordmark'>Sayvors</span>"
    return (
        "<span class='logo'>"
        f"<img src='{src}' width='34' height='34' alt='Sayvors' "
        "style='border-radius:9px;display:inline-block;vertical-align:middle'/>"
        "<span class='wordmark'>Sayvors</span></span>"
    )


def render_audit_report_html(report: dict[str, Any]) -> str:
    language = "ar" if report.get("language") == "ar" else "en"
    c = _COPY[language]
    direction = "rtl" if language == "ar" else "ltr"
    business = report.get("business") or {}
    reviews = report.get("reviews") or {}
    no_business = bool(report.get("no_business_yet"))
    date_text = str(report.get("generated_at") or "")[:10]
    business_name = _clean(business.get("name")) or (
        "نشاطك" if language == "ar" else "Your business"
    )
    grade = str(report.get("grade") or "not_started")
    score = report.get("score")
    score_text = f"{score}{c['out_of']}" if score is not None else "—"
    rating = reviews.get("rating")
    rating_text = f"{rating:.1f} / 5" if isinstance(rating, (int, float)) else "—"
    count = reviews.get("count")
    count_text = f"{int(count):,}" if isinstance(count, (int, float)) else "—"
    photo_count = business.get("photo_count")
    photo_text = str(photo_count) if photo_count is not None else "—"

    heroes = "".join([
        _hero(c["score"], score_text, c["grade"].get(grade, grade), GRADE_COLORS.get(grade, VIOLET)),
        _hero(c["rating"], rating_text, business_name[:34], "#D9A400"),
        _hero(c["reviews"], count_text, c["reputation"], MAGENTA),
        _hero(c["photos"], photo_text, "Google Places API" if report.get("source") == "google_places_api" else c["brand_sub"], VIOLET),
    ])
    recs_html = "".join(
        f"<div class='fix {('high' if item.get('priority') == 'high' else '')}'>{_e(item.get('text'))}</div>"
        for item in (report.get("recommendations") or [])[:3]
    ) or f"<p class='muted'>{_e(c['method_body'])}</p>"

    # Group checks for page 2.
    profile_keys = {"name", "category", "address", "phone", "website", "hours", "photos", "description", "status"}
    reputation_keys = {"rating", "review_volume", "recent_reviews"}
    website_keys = {"website_reachable", "website_https", "website_mobile", "website_meta"}
    status_labels = c["status_labels"]
    checks = list(report.get("checks") or [])

    def checks_table(rows: list[dict[str, Any]]) -> str:
        if not rows:
            return ""
        body_rows = []
        for item in rows:
            status = str(item.get("status") or "unknown")
            color = _status_color(status)
            body_rows.append(
                "<tr>"
                f"<td style='width:30%;font-weight:700'>{_e(item.get('label'))}</td>"
                f"<td style='width:15%'><span class='chip' style='background:{color}'>{_e(status_labels.get(status, status))}</span></td>"
                f"<td>{_e(item.get('detail'))}</td>"
                "</tr>"
            )
        return (
            "<table><thead><tr>"
            f"<th>{_e(c['check'])}</th><th>{_e(c['status'])}</th><th>{_e(c['detail'])}</th>"
            "</tr></thead><tbody>" + "".join(body_rows) + "</tbody></table>"
        )

    profile_html = checks_table([c for c in checks if c.get("key") in profile_keys])
    reputation_html = checks_table([c for c in checks if c.get("key") in reputation_keys])
    website_html = checks_table([c for c in checks if c.get("key") in website_keys])
    samples = [
        item for item in (reviews.get("samples") or [])
        if isinstance(item, dict) and item.get("excerpt")
    ][:3]
    samples_html = ""
    if samples:
        blocks = []
        for item in samples:
            stars = "★" * int(item.get("rating") or 0) + "☆" * (5 - int(item.get("rating") or 0))
            reply_note = " · ✓ replied" if item.get("has_reply") else ""
            blocks.append(
                f"<div class='review'><strong>{_e(stars)}</strong>"
                f" <span class='muted'>{_e(item.get('relative_time') or '')}{reply_note}</span>"
                f"<div>{_e(item.get('excerpt'))}</div></div>"
            )
        samples_html = f"<h2>{_e(c['recent_reviews'])}</h2>{''.join(blocks)}"
    warnings = [str(w) for w in (report.get("warnings") or []) if str(w).strip()]
    warnings_html = (
        "<h2>Notes</h2>" + "".join(f"<p class='muted'>• {_e(w)}</p>" for w in warnings)
        if warnings else ""
    )
    full_recs = "".join(
        f"<div class='fix {('high' if item.get('priority') == 'high' else '')}'>{_e(item.get('text'))}</div>"
        for item in (report.get("recommendations") or [])
    )
    profile_title = c["no_business_title"] if no_business else c["profile"]
    page_two = (
        f"""
        <div class="pagebreak"></div>
        <div class="masthead">
          {_logo_mark()}
          <div class="masthead-meta">
            <div><b>it@sayvors.com</b> &middot; sayvors.com</div>
            <div>{_e(date_text)}</div>
            <div>{_e(c['brand_sub'])}</div>
          </div>
        </div>
        <div class="rule"></div>
        <h2>{_e(profile_title)}</h2>
        {profile_html if profile_html else f"<p class='summary'>{_e(report.get('summary'))}</p>"}
        {f'<h2>{_e(c["reputation"])}</h2>{reputation_html}{samples_html}' if reputation_html or samples_html else ''}
        {f'<h2>{_e(c["website"])}</h2>{website_html}' if website_html else ''}
        <h2>{_e(c["actions"])}</h2>
        {full_recs}
        {warnings_html}
        <h2>{_e(c['method'])}</h2>
        <p class="muted">{_e(c['method_body'])}</p>
        <p class="cta">{_e(c['next_step'])}</p>
        <div class="footer">{_e(c['footer'].format(date=date_text))}</div>
        """
    )

    return f"""<!DOCTYPE html>
<html lang="{language}" dir="{direction}">
<head><meta charset="utf-8"><title>{_e(c['title'])} - {_e(business_name)}</title>
<style>{_style()}</style></head>
<body dir="{direction}">
  <div class="masthead">
    {_logo_mark()}
    <div class="masthead-meta">
      <div><b>it@sayvors.com</b> &middot; sayvors.com</div>
      <div>{_e(date_text)}</div>
      <div>{_e(c['brand_sub'])}</div>
    </div>
  </div>
  <div class="rule"></div>
  <div class="eyebrow">{_e(c['eyebrow'])}</div>
  <h1>{_e(business_name)}</h1>
  <div class="period">
    {_e(business.get('category') or '')}
    {(' &middot; ' + _e(business.get('address'))) if business.get('address') else ''}
  </div>
  <div class="heroes">{heroes}</div>
  <div class="summary">{_e(report.get('summary'))}</div>
  <div class="fixes">
    <h2>{_e(c['actions'])}</h2>
    {recs_html}
  </div>
  {page_two}
</body>
</html>"""


# ── PDF: Chromium first, Pillow text fallback ────────────────────────────────


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    words = str(text or "").split()
    if not words:
        return [""]
    lines: list[str] = []
    line = ""
    for word in words:
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _fallback_pdf(report: dict[str, Any]) -> bytes:
    """Simple English PDF when Chromium is unavailable (dev/local fallback)."""
    from PIL import Image, ImageDraw, ImageFont

    root = Path(__file__).resolve().parents[2] / "assets" / "fonts"
    try:
        font_regular = ImageFont.truetype(str(root / "DejaVuSans.ttf"), 24)
        font_bold = ImageFont.truetype(str(root / "DejaVuSans-Bold.ttf"), 30)
        font_small = ImageFont.truetype(str(root / "DejaVuSans.ttf"), 19)
        font_title = ImageFont.truetype(str(root / "DejaVuSans-Bold.ttf"), 44)
    except Exception:  # noqa: BLE001
        font_regular = ImageFont.load_default()
        font_bold = font_regular
        font_small = font_regular
        font_title = font_regular
    width, height = 1240, 1754
    margin = 85
    pages: list[Image.Image] = []
    page = None
    draw = None
    y = 0

    def new_page():
        nonlocal page, draw, y
        page = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(page)
        draw.rectangle([0, 0, width, 18], fill=VIOLET)
        draw.text((margin, 55), "Sayvors", font=font_title, fill=VIOLET)
        draw.line([(margin, 120), (width - margin, 120)], fill=VIOLET, width=4)
        pages.append(page)
        y = 155

    def ensure(space: int):
        nonlocal y
        if y + space > height - 100:
            new_page()

    def text_block(text: str, *, font, fill=INK, gap: int = 8, x: int = margin, max_width: int | None = None):
        nonlocal y
        w = max_width or (width - 2 * margin)
        for line in _wrap(draw, text, font, w):
            ensure(40)
            draw.text((x, y), line, font=font, fill=fill)
            y += font.size + gap

    def section(title: str):
        nonlocal y
        ensure(90)
        y += 18
        draw.text((margin, y), title.upper(), font=font_bold, fill=MAGENTA)
        y += 45

    new_page()
    report_business = report.get("business") or {}
    name = str(report_business.get("name") or "Your business")
    text_block(name, font=font_title, fill=INK)
    text_block(
        f"Online presence audit · {str(report.get('generated_at') or '')[:10]}"
        + (f" · {report_business.get('address')}" if report_business.get("address") else ""),
        font=font_small, fill=MUTED,
    )
    y += 15
    score = report.get("score")
    text_block(
        f"Overall score: {score}/100 ({report.get('grade')})" if score is not None else "Overall score: not set up yet",
        font=font_bold, fill=VIOLET,
    )
    text_block(str(report.get("summary_en") or report.get("summary") or ""), font=font_regular, fill=BODY)
    section("Priority actions")
    for item in (report.get("recommendations") or []):
        text_block(f"• {item.get('text_en') or item.get('text')}", font=font_regular, fill=INK, x=margin + 10)
    section("Checks")
    for item in (report.get("checks") or []):
        label = item.get("label_en") or item.get("label")
        detail = item.get("detail_en") or item.get("detail")
        text_block(f"[{str(item.get('status') or '').upper()}] {label}: {detail}", font=font_regular, fill=BODY)
    if not report.get("checks"):
        text_block("No Google Business Profile is linked yet; follow the setup actions above.", font=font_regular)
    section("Method & limits")
    text_block(_COPY["en"]["method_body"], font=font_small, fill=MUTED)
    text_block("Sayvors · Free online presence audit · sayvors.com · it@sayvors.com", font=font_small, fill=MUTED)
    buffer = io.BytesIO()
    pages[0].save(
        buffer,
        format="PDF",
        resolution=150.0,
        save_all=True,
        append_images=pages[1:],
    )
    return buffer.getvalue()


async def render_audit_pdf(html: str, report: dict[str, Any]) -> tuple[bytes, str]:
    """Render the HTML report to PDF; returns (pdf_bytes, renderer)."""
    try:
        from ..reports.pdf import render_pdf

        pdf = await render_pdf(html)
        if pdf and pdf[:5] == b"%PDF-":
            return pdf, "chromium"
    except Exception as exc:  # noqa: BLE001 - fallback still produces a PDF
        logger.warning("Audit HTML->PDF failed, using fallback: %s", type(exc).__name__)
    pdf = await asyncio.to_thread(_fallback_pdf, report)
    return pdf, "pillow_fallback"
