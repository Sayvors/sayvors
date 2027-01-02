"""Sayvors transactional email templates.

Design source: the bilingual email kit (welcome / OTP / reset / newsletter)
provided in the brand downloads. Same visual language:

* lavender page, white 600px card with a 20px radius
* purple → magenta → coral hero band
* Arabic-first heading with an English subheading
* soft note surfaces, pill buttons, text-only footer
* table-based layout with inline styles for email clients

Every value that can contain user input is escaped by the caller; the helpers
here only assemble markup.
"""
from __future__ import annotations

from datetime import datetime, timezone

PAGE_BG = "#F4F1FA"
CARD_BG = "#FFFFFF"
HERO_FROM = "#3D1D6E"
HERO_TO = "#B0338A"
ACCENT = "#FF4F6E"
INK = "#1A1033"
BODY = "#4A4266"
MUTED = "#7C7399"
SOFT = "#F6F2FE"
LINE = "#EEE8F8"
NOTE_BG = "#FFF4F1"
NOTE_TEXT = "#5A3A38"

SANS = "'Segoe UI',Helvetica,Arial,sans-serif"
ARABIC = "'Segoe UI',Tahoma,'Noto Naskh Arabic','Geeza Pro',Arial,sans-serif"
# Settled Arabic brand tagline. English emails carry no tagline until the
# English one is settled.
ARABIC_TAGLINE = "سايفورز تضبط لك حضور كل فرع على Google، وتحميه وتكبّره."


def wordmark_url(frontend_url: str) -> str:
    """Primary Sayvors lockup (wordmark with the Pulse O) for email headers."""
    base = (frontend_url or "").rstrip("/")
    if base:
        return f"{base}/Sayvors_Wordmark_Light.png"
    return "/Sayvors_Wordmark_Light.png"


def _cta(label: str, url: str, *, arabic: bool = False) -> str:
    family = ARABIC if arabic else SANS
    return f"""
    <table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center" style="margin:26px auto 8px;">
      <tr><td align="center" style="border-radius:999px;background-color:{HERO_TO};background-image:linear-gradient(90deg,{HERO_FROM} 0%,{HERO_TO} 50%,{ACCENT} 100%);">
        <a href="{url}" style="display:inline-block;padding:15px 38px;font-family:{family};font-size:15px;line-height:20px;font-weight:700;color:#FFFFFF;text-decoration:none;border-radius:999px;">{label}</a>
      </td></tr>
    </table>"""


def shell(
    *,
    title_ar: str,
    title_en: str,
    preheader: str,
    body_html: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
    hero_label_ar: str = "",
    hero_label_en: str = "",
    year: int | None = None,
    unsubscribe_url: str | None = None,
    language: str | None = None,
) -> str:
    """The shared frame used by transactional emails.

    `language` pins the whole email to one language ("ar" or "en") for the
    language-of-the-account rule; omitted keeps the legacy bilingual frame.
    `unsubscribe_url` is only passed by marketing campaigns; transactional
    mail (OTP, reset, billing) does not get an opt-out link.
    """
    year = year or datetime.now(timezone.utc).year
    logo = wordmark_url(frontend_url)
    single = language is not None
    lang_norm = (language or "").strip().lower()
    ar_only = single and lang_norm.startswith("ar")
    en_only = single and not lang_norm.startswith("ar")
    html_lang = "en" if en_only else "ar"
    html_dir = "ltr" if en_only else "rtl"
    unsubscribe_link = (
        f' &nbsp;&middot;&nbsp; <a href="{unsubscribe_url}" '
        f'style="color:{HERO_FROM};font-weight:600;">Unsubscribe</a>'
        if unsubscribe_url
        else ""
    )
    unsubscribe_link_ar = (
        f' &nbsp;&middot;&nbsp; <a href="{unsubscribe_url}" '
        f'style="color:{HERO_FROM};font-weight:600;">إلغاء الاشتراك</a>'
        if unsubscribe_url
        else ""
    )
    hero_label = (
        f'<p dir="rtl" style="font-family:{ARABIC};margin:0 0 8px;font-size:13px;'
        f'line-height:20px;font-weight:700;color:#FFD9D3;text-align:center;">{hero_label_ar}</p>'
        if hero_label_ar and not en_only
        else ""
    )
    hero_sub = (
        f'<p dir="ltr" style="font-family:{SANS};margin:10px 0 0;font-size:15px;'
        f'line-height:22px;color:#EADDF7;text-align:center;">{hero_label_en}</p>'
        if hero_label_en and not ar_only
        else ""
    )
    # Arabic emails carry the settled Arabic tagline; English emails carry
    # none until the English tagline is settled.
    show_tagline = not en_only and (bool(title_ar) or ar_only)
    tagline_html = (
        f'<p dir="rtl" style="font-family:{ARABIC};margin:0 0 10px;font-size:12px;'
        f'line-height:20px;font-weight:700;color:{HERO_TO};">{ARABIC_TAGLINE}</p>'
        if show_tagline
        else ""
    )
    if title_ar and not en_only:
        hero_title = (
            f'<h1 class="h1" dir="rtl" style="font-family:{ARABIC};margin:0;'
            f'font-size:31px;line-height:42px;font-weight:700;color:#FFFFFF;'
            f'text-align:center;">{title_ar}</h1>'
        )
    else:
        hero_title = (
            f'<h1 class="h1" dir="ltr" style="font-family:{SANS};margin:0;'
            f'font-size:29px;line-height:39px;font-weight:700;color:#FFFFFF;'
            f'letter-spacing:-0.4px;text-align:center;">{title_en}</h1>'
        )
    if single:
        doc_title = title_ar if ar_only and title_ar else title_en
    else:
        doc_title = f"{title_ar} | {title_en}" if title_ar else title_en
    if ar_only:
        footer_links_html = f"""
          <p dir="rtl" style="font-family:{ARABIC};margin:0 0 8px;font-size:12px;line-height:18px;color:{MUTED};text-align:center;">
            <a href="https://sayvors.com" style="color:{HERO_FROM};font-weight:600;">sayvors.com</a>
            &nbsp;&middot;&nbsp; <a href="{help_url}" style="color:{HERO_FROM};font-weight:600;">مركز المساعدة</a>
            &nbsp;&middot;&nbsp; <a href="{privacy_url}" style="color:{HERO_FROM};font-weight:600;">الخصوصية</a>{unsubscribe_link_ar}
          </p>
          <p dir="rtl" style="font-family:{ARABIC};margin:0 0 4px;font-size:12px;line-height:18px;color:{MUTED};text-align:center;">
            تحتاج مساعدة؟ <a href="mailto:{support_email}" style="color:{HERO_FROM};font-weight:700;">{support_email}</a>
          </p>
          <p dir="rtl" style="font-family:{ARABIC};margin:0;font-size:11px;line-height:17px;color:#9A92B3;text-align:center;">
            سايفورز &middot; الرياض، المملكة العربية السعودية &middot; &copy; {year} Sayvors
          </p>"""
    else:
        footer_links_html = f"""
          <p dir="ltr" style="font-family:{SANS};margin:0 0 8px;font-size:12px;line-height:18px;color:{MUTED};">
            <a href="https://sayvors.com" style="color:{HERO_FROM};font-weight:600;">sayvors.com</a>
            &nbsp;&middot;&nbsp; <a href="{help_url}" style="color:{HERO_FROM};font-weight:600;">Help center</a>
            &nbsp;&middot;&nbsp; <a href="{privacy_url}" style="color:{HERO_FROM};font-weight:600;">Privacy</a>{unsubscribe_link}
          </p>
          <p dir="ltr" style="font-family:{SANS};margin:0 0 4px;font-size:12px;line-height:18px;color:{MUTED};">
            Need help? <a href="mailto:{support_email}" style="color:{HERO_FROM};font-weight:700;">{support_email}</a>
          </p>
          <p dir="ltr" style="font-family:{SANS};margin:0;font-size:11px;line-height:17px;color:#9A92B3;">
            Sayvors &middot; Riyadh, Saudi Arabia &middot; &copy; {year} Sayvors
          </p>"""
    return f"""<!DOCTYPE html>
<html lang="{html_lang}" dir="{html_dir}" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="format-detection" content="telephone=no, date=no, address=no, email=no">
<title>{doc_title}</title>
<style>
  html,body{{margin:0 !important;padding:0 !important;width:100% !important;}}
  *{{-ms-text-size-adjust:100%;-webkit-text-size-adjust:100%;}}
  table,td{{mso-table-lspace:0pt;mso-table-rspace:0pt;border-collapse:collapse;}}
  img{{-ms-interpolation-mode:bicubic;border:0;outline:none;text-decoration:none;display:block;}}
  a{{text-decoration:none;}}
  a[x-apple-data-detectors]{{color:inherit !important;text-decoration:none !important;}}
  @media screen and (max-width:620px){{
    .container{{width:100% !important;}}
    .px{{padding-left:24px !important;padding-right:24px !important;}}
    .h1{{font-size:26px !important;line-height:36px !important;}}
    .stack{{display:block !important;width:100% !important;box-sizing:border-box;}}
    .stack-gap{{padding-top:10px !important;}}
  }}
</style>
</head>
<body style="margin:0;padding:0;background-color:{PAGE_BG};">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;color:{PAGE_BG};opacity:0;">
  {preheader}
</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:{PAGE_BG};">
<tr><td align="center" style="padding:36px 16px;">
<table role="presentation" class="container" width="600" cellpadding="0" cellspacing="0" border="0" style="width:600px;max-width:600px;">

  <!-- Brand -->
  <tr><td align="right" class="px" style="padding:0 6px 22px;">
    <table role="presentation" cellpadding="0" cellspacing="0" border="0" dir="ltr" align="right"><tr>
      <td valign="middle"><img src="{logo}" width="160" height="28" alt="Sayvors" style="display:block;width:160px;height:28px;border:0;outline:none;text-decoration:none;"></td>
    </tr></table>
  </td></tr>

  <!-- Card -->
  <tr><td style="background-color:{CARD_BG};border-radius:20px;overflow:hidden;box-shadow:0 12px 40px rgba(59,20,112,0.10);">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">

    <!-- Hero -->
    <tr><td align="center" style="background-color:{HERO_FROM};background-image:linear-gradient(90deg,{HERO_FROM} 0%,{HERO_TO} 50%,{ACCENT} 100%);border-radius:20px 20px 0 0;padding:40px 32px 36px;">
      {hero_label}
      {hero_title}
      {hero_sub}
    </td></tr>

    <!-- Body -->
    <tr><td class="px" style="padding:34px 44px 12px;">{body_html}</td></tr>

    <!-- Footer -->
    <tr><td class="px" align="center" style="padding:10px 44px 34px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="border-top:1px solid {LINE};"><tr>
        <td align="center" style="padding-top:24px;">
          {tagline_html}{footer_links_html}
        </td>
      </tr></table>
    </td></tr>

  </table>
  </td></tr>
</table>
</td></tr>
</table>
</body>
</html>"""


def otp_email(
    *,
    code: str,
    purpose: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
) -> str:
    import html as _html

    # purpose is a caller-supplied label that lands in HTML (and a subject):
    # escape it so no caller can inject markup through it.
    purpose = _html.escape(str(purpose or "verification"))
    body = f"""
    <p dir="rtl" style="font-family:{ARABIC};margin:0 0 10px;font-size:15px;line-height:27px;color:{BODY};text-align:right;">
      مرحبًا، رمز التحقق الخاص بك في Sayvors هو:
    </p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 6px;"><tr>
      <td align="center" style="background-color:{SOFT};border:1px solid {LINE};border-radius:14px;padding:22px 12px;">
        <span dir="ltr" style="font-family:'SF Mono','Roboto Mono',Menlo,Consolas,'Courier New',monospace;font-size:34px;line-height:40px;font-weight:700;letter-spacing:9px;color:{INK};">{code}</span>
      </td>
    </tr></table>
    <p dir="rtl" style="font-family:{ARABIC};margin:16px 0 0;font-size:13.5px;line-height:24px;color:{MUTED};text-align:right;">
      ينتهي هذا الرمز خلال <strong style="color:{BODY};">10 دقائق</strong>. إن لم تطلبه، يمكنك تجاهل هذه الرسالة بأمان.
    </p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:24px;border-top:1px solid {LINE};"><tr>
      <td dir="ltr" align="left" style="padding-top:22px;">
        <p style="font-family:{SANS};margin:0 0 8px;font-size:11px;line-height:16px;font-weight:700;letter-spacing:2px;text-transform:uppercase;color:{HERO_TO};">{purpose} code</p>
        <p style="font-family:{SANS};margin:0;font-size:14px;line-height:23px;color:{BODY};">
          This code expires in <strong>10 minutes</strong>. If you didn&rsquo;t request it, ignore this email.
        </p>
      </td>
    </tr></table>"""
    return shell(
        title_ar="تأكيد هويتك",
        title_en=f"Your Sayvors {purpose} code",
        preheader=f"رمز التحقق {code} ينتهي خلال 10 دقائق | Your code expires in 10 minutes",
        hero_label_ar="رمز التحقق",
        hero_label_en=f"Your Sayvors {purpose} code",
        body_html=body,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
    )


def welcome_email(
    *,
    name: str,
    dashboard_url: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
    language: str = "en",
) -> str:
    """One language per email, matching the account language."""
    is_ar = str(language or "").strip().lower().startswith("ar")
    if is_ar:
        body = f"""
    <p dir="rtl" style="font-family:{ARABIC};margin:0 0 18px;font-size:15.5px;line-height:28px;color:{BODY};text-align:right;">
      مرحبًا {name}،<br>
      يسعدنا انضمامك إلينا. حسابك جاهز الآن. سايفورز تضبط لك حضور كل فرع على خرائط Google وتقييماته، وتحميه وتكبّره.
    </p>
    {_cta("الذهاب إلى لوحة التحكم", dashboard_url, arabic=True)}
    <p dir="rtl" style="font-family:{ARABIC};margin:18px 0 8px;font-size:17px;line-height:27px;font-weight:700;color:{INK};text-align:right;">ثلاثة أمور تعمل اليوم</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" dir="rtl"><tr>
      <td class="stack" width="33%" valign="top" style="padding:0 5px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
          <td dir="rtl" align="right" style="background-color:{SOFT};border-radius:14px;padding:15px;">
            <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background-color:{HERO_TO};color:#fff;font-size:12px;font-weight:700;text-align:center;font-family:{SANS};">1</div>
            <div style="font-family:{ARABIC};margin-top:10px;font-size:14px;line-height:21px;font-weight:700;color:{INK};">الرد والحماية</div>
            <div style="font-family:{ARABIC};margin-top:3px;font-size:12px;line-height:19px;color:{BODY};">كل مراجعة تُجاب بلهجة عميلك، وأي تغيير بملفاتك أو قائمة مزيّفة يجيك تنبيه فيها.</div>
          </td>
        </tr></table>
      </td>
      <td class="stack stack-gap" width="33%" valign="top" style="padding:0 5px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
          <td dir="rtl" align="right" style="background-color:{SOFT};border-radius:14px;padding:15px;">
            <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background-color:{HERO_TO};color:#fff;font-size:12px;font-weight:700;text-align:center;font-family:{SANS};">2</div>
            <div style="font-family:{ARABIC};margin-top:10px;font-size:14px;line-height:21px;font-weight:700;color:{INK};">إدارة كل فرع</div>
            <div style="font-family:{ARABIC};margin-top:3px;font-size:12px;line-height:19px;color:{BODY};">الساعات والوسائط والمنشورات والفريق، دقيقة في كل الفروع ودون جداول.</div>
          </td>
        </tr></table>
      </td>
      <td class="stack stack-gap" width="33%" valign="top" style="padding:0 5px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
          <td dir="rtl" align="right" style="background-color:{SOFT};border-radius:14px;padding:15px;">
            <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background-color:{HERO_TO};color:#fff;font-size:12px;font-weight:700;text-align:center;font-family:{SANS};">3</div>
            <div style="font-family:{ARABIC};margin-top:10px;font-size:14px;line-height:21px;font-weight:700;color:{INK};">المعرفة والربط</div>
            <div style="font-family:{ARABIC};margin-top:3px;font-size:12px;line-height:19px;color:{BODY};">اعرف أي فرع يحتاج دعماً قبل أن تصل الشكوى، واربط المنظومة كلها بأنظمتك.</div>
          </td>
        </tr></table>
      </td>
    </tr></table>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:24px;"><tr>
      <td dir="rtl" align="right" style="background-color:{NOTE_BG};border-right:3px solid {ACCENT};border-radius:8px;padding:13px 16px;">
        <p style="font-family:{ARABIC};margin:0;font-size:13px;line-height:23px;color:{NOTE_TEXT};text-align:right;">
          تحتاج مساعدة؟ فريقنا جاهز على <a href="mailto:{support_email}" style="color:{HERO_FROM};font-weight:700;">{support_email}</a>.
        </p>
      </td>
    </tr></table>"""
        return shell(
            title_ar="أهلًا بك في سايفورز",
            title_en="",
            preheader="تم إنشاء حسابك بنجاح. ابدأ الآن مع سايفورز.",
            hero_label_ar="تم التسجيل بنجاح",
            body_html=body,
            frontend_url=frontend_url,
            support_email=support_email,
            help_url=help_url,
            privacy_url=privacy_url,
            language="ar",
        )

    body = f"""
    <p dir="ltr" style="font-family:{SANS};margin:0 0 18px;font-size:15px;line-height:26px;color:{BODY};text-align:left;">
      Hi {name},<br>
      We&rsquo;re glad to have you with us. Your account is ready. Sayvors controls, protects and grows every branch&rsquo;s presence on Google Maps and Google reviews.
    </p>
    {_cta("Go to dashboard", dashboard_url)}
    <p dir="ltr" style="font-family:{SANS};margin:18px 0 8px;font-size:17px;line-height:27px;font-weight:700;color:{INK};text-align:left;">Three things live today</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" dir="ltr"><tr>
      <td class="stack" width="33%" valign="top" style="padding:0 5px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
          <td dir="ltr" align="left" style="background-color:{SOFT};border-radius:14px;padding:15px;">
            <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background-color:{HERO_TO};color:#fff;font-size:12px;font-weight:700;text-align:center;font-family:{SANS};">1</div>
            <div style="font-family:{SANS};margin-top:10px;font-size:14px;line-height:21px;font-weight:700;color:{INK};">Reply and protect</div>
            <div style="font-family:{SANS};margin-top:3px;font-size:12px;line-height:19px;color:{BODY};">Every review answered in the customer&rsquo;s dialect, with any profile change or fake listing flagged to you.</div>
          </td>
        </tr></table>
      </td>
      <td class="stack stack-gap" width="33%" valign="top" style="padding:0 5px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
          <td dir="ltr" align="left" style="background-color:{SOFT};border-radius:14px;padding:15px;">
            <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background-color:{HERO_TO};color:#fff;font-size:12px;font-weight:700;text-align:center;font-family:{SANS};">2</div>
            <div style="font-family:{SANS};margin-top:10px;font-size:14px;line-height:21px;font-weight:700;color:{INK};">Run every branch</div>
            <div style="font-family:{SANS};margin-top:3px;font-size:12px;line-height:19px;color:{BODY};">Hours, media, posts and people kept accurate across the whole estate without a spreadsheet.</div>
          </td>
        </tr></table>
      </td>
      <td class="stack stack-gap" width="33%" valign="top" style="padding:0 5px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
          <td dir="ltr" align="left" style="background-color:{SOFT};border-radius:14px;padding:15px;">
            <div style="width:26px;height:26px;line-height:26px;border-radius:13px;background-color:{HERO_TO};color:#fff;font-size:12px;font-weight:700;text-align:center;font-family:{SANS};">3</div>
            <div style="font-family:{SANS};margin-top:10px;font-size:14px;line-height:21px;font-weight:700;color:{INK};">Know and connect</div>
            <div style="font-family:{SANS};margin-top:3px;font-size:12px;line-height:19px;color:{BODY};">Boost the branches that need it, before the complaints arrive.</div>
          </td>
        </tr></table>
      </td>
    </tr></table>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:24px;"><tr>
      <td dir="ltr" align="left" style="background-color:{NOTE_BG};border-left:3px solid {ACCENT};border-radius:8px;padding:13px 16px;">
        <p style="font-family:{SANS};margin:0;font-size:13px;line-height:23px;color:{NOTE_TEXT};text-align:left;">
          Need a hand? Our team is ready at <a href="mailto:{support_email}" style="color:{HERO_FROM};font-weight:700;">{support_email}</a>.
        </p>
      </td>
    </tr></table>"""
    return shell(
        title_ar="",
        title_en="Welcome to Sayvors",
        preheader="Your account is ready. Start with Sayvors.",
        hero_label_en="Your account is ready.",
        body_html=body,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
        language="en",
    )


def review_request_email(
    *,
    message: str,
    cta_url: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
    email: str,
) -> str:
    from html import escape

    safe = escape(message or "")
    body = f"""
    <p dir="rtl" style="font-family:{ARABIC};margin:0 0 14px;font-size:15.5px;line-height:28px;color:{BODY};text-align:right;">
      رأيك يهمّنا، ويساعد عملاء آخرين على اختيارنا بثقة.
    </p>
    <p dir="ltr" style="font-family:{SANS};margin:0 0 22px;font-size:15px;line-height:24px;color:{BODY};">
      {safe}
    </p>
    {_cta("اترك تقييمك", cta_url, arabic=True)}
    <p dir="ltr" style="font-family:{SANS};margin:8px 0 0;font-size:12px;line-height:18px;color:{MUTED};text-align:center;">
      Leave your review
    </p>"""
    return shell(
        title_ar="شاركنا رأيك",
        title_en="How was your experience?",
        preheader="رأيك يساعدنا على التحسّن | Share your experience",
        hero_label_ar="تقييم سريع",
        hero_label_en="A quick review helps other customers",
        body_html=body,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
    )


def newsletter_email(
    *,
    subject: str,
    body_html: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
    unsubscribe_url: str,
) -> str:
    """Wrap the admin-composed newsletter body in the shared email shell."""
    return shell(
        title_ar="",
        title_en=subject,
        preheader=subject,
        body_html=body_html,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
        unsubscribe_url=unsubscribe_url,
    )


def guard_alert_email(
    *,
    brand_name: str,
    alerts: list[dict],
    total: int,
    fake_count: int,
    tamper_count: int,
    summary: str,
    duplicate_count: int = 0,
    review_count: int = 0,
    media_count: int = 0,
    dashboard_url: str,
    report_url: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
    website_count: int = 0,
) -> str:
    """Branded Sayvors Guard summary email for one scan/batch of alerts."""
    from html import escape

    safe_brand = escape(brand_name or "your brand")
    safe_summary = escape(summary or f"{total} new alert(s)")
    safe_browsing_url = "https://safebrowsing.google.com/safebrowsing/report_phish/"
    website_kinds = {
        "LOOKALIKE_DOMAIN": ("Lookalike brand domain", "#9A6700"),
        "WEBSITE_IMPERSONATION": ("Suspected impersonation website", "#B42318"),
        "UNAUTHORIZED_AGENT_SITE": ("Unauthorized agent website", "#B45309"),
        "UNEXPECTED_SUBDOMAIN": (
            "Unexpected subdomain on your official domain",
            "#9A6700",
        ),
    }

    def _tile(value: int, label: str, width: str = "25%") -> str:
        return f"""
        <td class="stack" width="{width}" valign="top" style="padding:0 4px 8px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
            <td align="center" style="background-color:{SOFT};border:1px solid {LINE};border-radius:14px;padding:14px 8px;">
              <div style="font-family:{SANS};font-size:24px;line-height:28px;font-weight:700;color:{INK};">{value}</div>
              <div style="font-family:{SANS};margin-top:4px;font-size:10.5px;line-height:15px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:{MUTED};">{escape(label)}</div>
            </td>
          </tr></table>
        </td>"""

    cards: list[str] = []
    for item in alerts:
        kind = str(item.get("kind") or "")
        is_fake = kind == "FAKE_LISTING"
        is_website = kind in website_kinds
        if is_website:
            kind_label, kind_color = website_kinds[kind]
        elif is_fake:
            kind_label = "Suspected fake listing"
            kind_color = "#B42318"
        elif kind == "DUPLICATE_LISTING":
            kind_label = "Duplicate listing"
            kind_color = "#6B3FB5"
        elif kind == "REVIEW_ANOMALY":
            kind_label = "Review anomaly"
            kind_color = "#B42318"
        elif kind == "SUSPICIOUS_MEDIA":
            kind_label = "Suspicious photo"
            kind_color = "#B42318"
        else:
            kind_label = "Unauthorized edit"
            kind_color = "#9A6700"
        title = escape(str(item.get("title") or "Guard alert"))
        body = escape(str(item.get("body") or ""))
        address = escape(str(item.get("address") or ""))
        place_id = escape(str(item.get("place_id") or ""))
        maps_url = str(item.get("maps_url") or "")
        website_url = str(item.get("website_url") or "")
        if is_website:
            meta_parts = [part for part in (f"Domain: {address}" if address else "",) if part]
        else:
            meta_parts = [part for part in (address, f"Place ID: {place_id}" if place_id else "") if part]
        meta_html = (
            f'<p style="font-family:{SANS};margin:8px 0 0;font-size:11.5px;line-height:17px;color:{MUTED};">'
            f'{" &middot; ".join(meta_parts)}</p>'
            if meta_parts
            else ""
        )
        link_html = ""
        if is_website and website_url.startswith("https://"):
            link_html = (
                f'<p style="font-family:{SANS};margin:10px 0 0;font-size:12px;line-height:18px;">'
                f'<a href="{escape(website_url, quote=True)}" style="color:{HERO_FROM};font-weight:700;text-decoration:underline;">Open website &rarr;</a>'
                f' &nbsp;&middot;&nbsp; <a href="{safe_browsing_url}" style="color:{HERO_FROM};font-weight:700;text-decoration:underline;">Report to Google Safe Browsing &rarr;</a>'
                "</p>"
            )
        elif maps_url.startswith("https://"):
            link_html = (
                f'<p style="font-family:{SANS};margin:10px 0 0;font-size:12px;line-height:18px;">'
                f'<a href="{escape(maps_url, quote=True)}" style="color:{HERO_FROM};font-weight:700;text-decoration:underline;">Open on Google Maps &rarr;</a>'
                "</p>"
            )
        cards.append(
            f"""
            <tr><td style="padding:0 0 10px;">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
                style="border:1px solid {LINE};border-radius:14px;background-color:#FFFFFF;">
                <tr><td style="padding:14px 16px;">
                  <p style="font-family:{SANS};margin:0 0 6px;font-size:10.5px;line-height:14px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:{kind_color};">{kind_label}</p>
                  <p style="font-family:{SANS};margin:0 0 4px;font-size:14px;line-height:20px;font-weight:700;color:{INK};">{title}</p>
                  <p style="font-family:{SANS};margin:0;font-size:12.5px;line-height:19px;color:{BODY};">{body}</p>
                  {meta_html}
                  {link_html}
                </td></tr>
              </table>
            </td></tr>"""
        )

    deadlines = [
        str(item.get("deadline_at"))
        for item in alerts
        if isinstance(item, dict) and item.get("deadline_at")
    ]
    deadline_html = ""
    if deadlines:
        soonest = min(deadlines)[:10]
        deadline_html = f"""
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
      style="margin:0 0 14px;background-color:#FEF2F2;border:1px solid #FCA5A5;border-radius:14px;">
      <tr><td style="padding:14px 16px;">
        <p style="font-family:{SANS};margin:0 0 4px;font-size:13px;line-height:19px;font-weight:700;color:#B42318;">
          Act before Google's deadline
        </p>
        <p style="font-family:{SANS};margin:0;font-size:12.5px;line-height:20px;color:{NOTE_TEXT};">
          A suggested or Google-applied edit may be published after
          <strong>{escape(soonest)}</strong> (4 days from detection). Review the
          changed fields and accept or restore them from Sayvors Guard.
        </p>
      </td></tr>
    </table>"""
    cta = _cta("Open Sayvors Guard", dashboard_url)
    report_href = escape(report_url, quote=True)
    website_report_html = (
        f' <a href="{safe_browsing_url}" style="display:inline-block;margin-left:8px;padding:10px 16px;'
        f'border-radius:999px;border:1px solid {HERO_TO};color:{HERO_TO};font-family:{SANS};'
        f'font-size:12.5px;line-height:18px;font-weight:700;text-decoration:none;">'
        "Report a website to Safe Browsing</a>"
        if website_count or any(
            str(item.get("kind") or "") in website_kinds for item in alerts
        )
        else ""
    )
    body_html = f"""
    <p style="font-family:{SANS};margin:0 0 8px;font-size:15.5px;line-height:25px;color:{BODY};">
      Sayvors Guard found <strong style="color:{INK};">{total} new alert{'s' if total != 1 else ''}</strong>
      for <strong style="color:{INK};">{safe_brand}</strong>.
    </p>
    <p style="font-family:{SANS};margin:0 0 18px;font-size:13px;line-height:21px;color:{BODY};">
      {safe_summary}. Review each item below — report fake listings, unauthorized edits, suspicious photos or suspicious websites yourself, then mark them in Sayvors.
    </p>
    {deadline_html}
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 14px;">
      <tr>{_tile(total, "New alerts")}{_tile(fake_count, "Fake listings")}{_tile(tamper_count, "Unauthorized edits")}{_tile(website_count, "Website risks")}{_tile(duplicate_count, "Duplicate listings") if duplicate_count else ""}{_tile(review_count, "Review anomalies") if review_count else ""}{_tile(media_count, "Suspicious photos") if media_count else ""}</tr>
    </table>
    {cta}
    <p style="font-family:{SANS};margin:0 0 22px;font-size:12px;line-height:18px;color:{MUTED};text-align:center;">
      Review alerts, mark reported/resolved, and manage your official branches and approved domains.
    </p>
    <p style="font-family:{SANS};margin:0 0 10px;font-size:11px;line-height:16px;font-weight:700;letter-spacing:2px;text-transform:uppercase;color:{HERO_TO};">New alerts</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{''.join(cards)}</table>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
      style="margin-top:8px;background-color:{NOTE_BG};border-radius:14px;">
      <tr><td style="padding:16px 18px;">
        <p style="font-family:{SANS};margin:0 0 8px;font-size:13px;line-height:19px;font-weight:700;color:{NOTE_TEXT};">Report manually — Sayvors never auto-reports</p>
        <p style="font-family:{SANS};margin:0 0 12px;font-size:12.5px;line-height:20px;color:{NOTE_TEXT};">
          Open the listing on Google Maps or use the Google Business Redressal Complaint Form for Google threats. For suspicious photos, verify the image and use the report guide to report the photo or review directly on Google Maps, then mark the alert reported or resolved. For suspicious websites, open the site, report it to Google Safe Browsing and your registrar/host, then return to Sayvors Guard and mark the alert reported or resolved.
        </p>
        <p style="font-family:{SANS};margin:0 0 12px;font-size:12px;line-height:19px;color:{NOTE_TEXT};">
          Sayvors cannot guarantee Google's action or response time. Keep the case id, and re-check the listing or website after 2, 4 and 6 weeks. This is not legal advice.
        </p>
        <a href="{report_href}" style="display:inline-block;padding:10px 16px;border-radius:999px;background-color:{HERO_TO};color:#FFFFFF;font-family:{SANS};font-size:12.5px;line-height:18px;font-weight:700;text-decoration:none;">Open Google report form</a>{website_report_html}
      </td></tr>
    </table>"""

    safe_title_en = escape(
        f"{total} new alert{'s' if total != 1 else ''} for {brand_name}"
    )
    safe_preheader = escape(f"{summary} — Sayvors Guard")
    return shell(
        title_ar="تنبيه من Sayvors Guard",
        title_en=safe_title_en,
        preheader=safe_preheader,
        hero_label_ar="حماية النشاط",
        hero_label_en="Brand protection alert",
        body_html=body_html,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
    )


def audit_report_email(
    *,
    name: str,
    business_name: str,
    locale: str,
    score: int | None,
    grade: str,
    summary: str,
    recommendations: list[str],
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
) -> str:
    """Branded email delivering the free audit PDF attachment."""
    from html import escape

    is_ar = str(locale or "").lower().startswith("ar")
    safe_name = escape((name or "").strip()[:120])
    safe_business = escape((business_name or "").strip()[:160] or ("نشاطك" if is_ar else "your business"))
    safe_summary = escape((summary or "").strip()[:1200])
    score_text = f"{score}/100" if score is not None else "—"
    grade_text = escape(str(grade or ""))
    recs = [escape(str(item).strip()) for item in (recommendations or []) if str(item or "").strip()][:5]
    if is_ar:
        greeting = f"مرحباً {safe_name}،"
        intro = f"تقرير تدقيق الحضور الرقمي المجاني لنشاط <strong>{safe_business}</strong> جاهز ومرفق كملف PDF."
        score_label = "الدرجة الإجمالية"
        recs_title = "أهم الإجراءات المقترحة"
        attach_note = "التقرير الكامل مرفق بصيغة PDF مع هذه الرسالة."
        cta_label = "زيارة Sayvors"
        no_guarantee = (
            "هذا التدقيق إرشادي ولا يضمن ترتيب البحث أو المبيعات أو استجابة Google. "
            "سيفورز غير تابعة لـ Google."
        )
    else:
        greeting = f"Hi {safe_name},"
        intro = f"Your free online presence audit for <strong>{safe_business}</strong> is ready — the full PDF report is attached."
        score_label = "Overall score"
        recs_title = "Top recommendations"
        attach_note = "The full report is attached to this email as a PDF."
        cta_label = "Visit Sayvors"
        no_guarantee = (
            "This audit is an advisory checklist and does not guarantee rankings, "
            "revenue or Google action. Sayvors is not affiliated with Google."
        )
    recs_html = (
        "<ul style=\"margin:8px 0 0;padding-inline-start:20px;font-family:"
        f"{SANS};font-size:12.5px;line-height:20px;color:{BODY};\">"
        + "".join(f"<li>{item}</li>" for item in recs)
        + "</ul>"
        if recs else ""
    )
    body_html = f"""
    <p style="font-family:{SANS};margin:0 0 10px;font-size:15px;line-height:24px;color:{BODY};">{greeting}</p>
    <p style="font-family:{SANS};margin:0 0 16px;font-size:13px;line-height:21px;color:{BODY};">{intro}</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 14px;">
      <tr>
        <td align="center" style="background-color:{SOFT};border:1px solid {LINE};border-radius:14px;padding:16px 10px;">
          <div style="font-family:{SANS};font-size:10px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:{MUTED};">{score_label}</div>
          <div style="font-family:{SANS};font-size:28px;line-height:34px;font-weight:700;color:{INK};">{escape(score_text)}</div>
          <div style="font-family:{SANS};margin-top:2px;font-size:12px;color:{HERO_TO};font-weight:700;">{grade_text}</div>
        </td>
      </tr>
    </table>
    <p style="font-family:{SANS};margin:0 0 14px;font-size:13px;line-height:21px;color:{BODY};">{safe_summary}</p>
    {f'<p style="font-family:{SANS};margin:0 0 4px;font-size:12px;font-weight:700;color:{INK};">{recs_title}</p>{recs_html}' if recs else ''}
    {_cta(cta_label, frontend_url, arabic=is_ar)}
    <p style="font-family:{SANS};margin:12px 0 0;font-size:12px;line-height:19px;color:{MUTED};">{escape(attach_note)}</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:8px;background-color:{NOTE_BG};border-radius:14px;">
      <tr><td style="padding:14px 16px;">
        <p style="font-family:{SANS};margin:0;font-size:12px;line-height:19px;color:{NOTE_TEXT};">{escape(no_guarantee)}</p>
      </td></tr>
    </table>"""
    title_en = f"Your Sayvors audit report for {business_name}"
    title_ar = "تقرير Sayvors لتدقيق الحضور الرقمي"
    return shell(
        title_ar=title_ar,
        title_en=escape(title_en),
        preheader=escape(
            f"{business_name} · {score_text} — Sayvors audit"
            if not is_ar else f"{business_name} · {score_text} — تدقيق Sayvors"
        ),
        hero_label_ar="تدقيق الحضور الرقمي",
        hero_label_en="Online presence audit",
        body_html=body_html,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
    )


def reset_email(
    *,
    name: str,
    reset_url: str,
    frontend_url: str,
    support_email: str,
    help_url: str,
    privacy_url: str,
    provider_note: str | None = None,
) -> str:
    provider_html = ""
    if provider_note:
        provider_html = f"""
        <p style="font-family:{SANS};margin:12px 0 0;font-size:13px;line-height:21px;color:{MUTED};">
          {provider_note}
        </p>"""
    body = f"""
    <p dir="rtl" style="font-family:{ARABIC};margin:0 0 16px;font-size:15.5px;line-height:28px;color:{BODY};text-align:right;">
      مرحبًا {name}،<br>
      وصلنا طلب لإعادة تعيين كلمة المرور الخاصة بحسابك في Sayvors. اضغط الزر لاختيار كلمة مرور جديدة، والرابط صالح لمدة ساعة واحدة.
    </p>
    {_cta("إعادة تعيين كلمة المرور", reset_url, arabic=True)}
    <p dir="ltr" style="font-family:{SANS};margin:10px 0 0;font-size:12px;line-height:18px;color:{MUTED};text-align:center;">
      Reset link valid for 1 hour
    </p>
    <p dir="rtl" style="font-family:{ARABIC};margin:18px 0 0;font-size:13px;line-height:23px;color:{MUTED};text-align:right;">
      إن لم تطلب هذا، يمكنك تجاهل الرسالة، ولن يتغير شيء في حسابك.
    </p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:22px;border-top:1px solid {LINE};"><tr>
      <td dir="ltr" align="left" style="padding-top:20px;">
        <p style="font-family:{SANS};margin:0 0 8px;font-size:14px;line-height:23px;color:{BODY};">
          Hi {name}, we received a request to reset your Sayvors password. The link above expires in <strong>1 hour</strong>.
          If you didn&rsquo;t ask for it, you can safely ignore this email.
        </p>
        {provider_html}
        <p style="font-family:{SANS};margin:8px 0 0;font-size:12px;line-height:18px;color:{MUTED};word-break:break-all;">
          Button not working? Paste this link: <a href="{reset_url}" style="color:{HERO_FROM};">{reset_url}</a>
        </p>
      </td>
    </tr></table>"""
    return shell(
        title_ar="هل نسيت كلمة المرور؟",
        title_en="Reset your Sayvors password",
        preheader="رابط إعادة تعيين كلمة المرور صالح لمدة ساعة | Reset your password",
        hero_label_ar="إعادة تعيين آمنة",
        hero_label_en="Reset your Sayvors password",
        body_html=body,
        frontend_url=frontend_url,
        support_email=support_email,
        help_url=help_url,
        privacy_url=privacy_url,
    )
