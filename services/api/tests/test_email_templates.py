"""Sayvors transactional emails render the bilingual brand layout."""
from app.modules.email import templates
from app.modules.email import service

BASE = "https://dev-web.sayvors.com"


def _shell_kwargs():
    return {
        "frontend_url": BASE,
        "support_email": service.SUPPORT_EMAIL,
        "help_url": f"{BASE}/dashboard",
        "privacy_url": f"{BASE}/privacy",
    }


def test_otp_email_has_code_arabic_heading_and_no_placeholders():
    html = templates.otp_email(code="123456", purpose="verification", **_shell_kwargs())

    assert "123456" in html
    assert "تأكيد هويتك" in html
    assert f"{BASE}/Sayvors_Wordmark_Light.png" in html
    assert f"{BASE}/Sayvors_Icon.png" not in html
    assert 'width="160" height="28" alt="Sayvors"' in html
    assert "{{" not in html
    assert "EVERY LINE, ONE VOICE" not in html
    assert templates.ARABIC_TAGLINE in html
    assert "10 minutes" in html


def test_welcome_email_english_is_english_only():
    html = templates.welcome_email(
        name="&lt;script&gt;alert(1)&lt;/script&gt;",
        dashboard_url=f"{BASE}/dashboard",
        language="en",
        **_shell_kwargs(),
    )

    assert "&lt;script&gt;" not in html or "<script>alert(1)</script>" not in html
    assert '<html lang="en" dir="ltr"' in html
    assert "Welcome to Sayvors" in html
    assert f"{BASE}/dashboard" in html
    assert "{{" not in html
    assert "in Arabic, in every dialect, on every channel" not in html
    assert (
        "Sayvors controls, protects and grows every branch&rsquo;s presence on Google Maps and Google reviews."
        in html
    )
    assert "EVERY LINE, ONE VOICE" not in html
    assert templates.ARABIC_TAGLINE not in html
    assert "Three things live today" in html
    assert "Reply and protect" in html
    assert "Run every branch" in html
    assert "Know and connect" in html
    assert "Help center" in html
    assert "أهلًا بك في سايفورز" not in html
    assert "الرد والحماية" not in html
    assert "ثلاثة أمور تعمل اليوم" not in html
    assert "it@sayvors.com" in html
    assert "linear-gradient(90deg,#3D1D6E 0%,#B0338A 50%,#FF4F6E 100%)" in html
    assert "135deg" not in html
    assert "#401C70" not in html and "#763388" not in html and "#E37162" not in html
    assert "#3B1470" not in html and "#8A2F8F" not in html and "#FF6B5B" not in html


def test_welcome_email_arabic_is_arabic_only():
    html = templates.welcome_email(
        name="Sara",
        dashboard_url=f"{BASE}/dashboard",
        language="ar",
        **_shell_kwargs(),
    )

    assert '<html lang="ar" dir="rtl"' in html
    assert "أهلًا بك في سايفورز" in html
    assert f"{BASE}/dashboard" in html
    assert "{{" not in html
    assert templates.ARABIC_TAGLINE in html
    assert "تحتاج مساعدة؟" in html
    assert "نحتاج مساعدة؟" not in html
    assert "it@sayvors.com" in html
    assert "الذكاء الصوتي" not in html
    assert "الذكاء الاجتماعي" not in html
    assert "ذكاء الأعمال" not in html
    assert "الرد والحماية" in html
    assert "إدارة كل فرع" in html
    assert "المعرفة والربط" in html
    assert "مركز المساعدة" in html
    assert "الخصوصية" in html
    assert "Welcome to Sayvors" not in html
    assert "Your account is ready" not in html
    assert "Registration successful" not in html
    assert "Need a hand?" not in html
    assert "Help center" not in html
    assert "Privacy" not in html
    assert "Reply and protect" not in html
    assert "Go to dashboard" not in html


def test_reset_email_contains_the_reset_link_and_arabic_copy():
    link = f"{BASE}/reset-password?token=abc"
    html = templates.reset_email(name="Sara", reset_url=link, **_shell_kwargs())

    assert link in html
    assert "هل نسيت كلمة المرور؟" in html
    assert "1 hour" in html
    assert "{{" not in html


def test_generic_shell_renders_an_english_hero_without_arabic_title():
    html = templates.shell(
        title_ar="",
        title_en="Activate your account",
        preheader="Activate",
        body_html="<p>Hello</p>",
        **_shell_kwargs(),
    )

    assert "Activate your account" in html
    assert "dir=\"ltr\"" in html
    assert "{{" not in html
    assert "EVERY LINE, ONE VOICE" not in html
    assert templates.ARABIC_TAGLINE not in html


def test_service_welcome_and_reset_use_the_new_templates(monkeypatch):
    sent = {}

    async def fake_send(to, subject, html, text=None, **kwargs):
        sent["to"] = to
        sent["subject"] = subject
        sent["html"] = html
        sent["text"] = text
        sent["kind"] = kwargs.get("kind")
        return "id"

    monkeypatch.setattr(service, "send_email", fake_send)

    import asyncio

    asyncio.run(service.send_welcome_email("a@b.com", "Sara", "ar"))
    assert "أهلًا بك في سايفورز" in sent["html"]
    assert "Welcome to Sayvors" not in sent["html"]
    assert sent["subject"] == "أهلًا بك في سايفورز"
    assert "تحتاج مساعدة؟" in sent["text"]

    asyncio.run(service.send_welcome_email("a@b.com", "Sara", "en"))
    assert "Welcome to Sayvors" in sent["html"]
    assert "أهلًا بك في سايفورز" not in sent["html"]
    assert sent["subject"] == "Welcome to Sayvors"
    assert "Need help?" in sent["text"]

    asyncio.run(service.send_password_reset_email("a@b.com", "Sara", f"{BASE}/reset?t=1"))
    assert f"{BASE}/reset?t=1" in sent["html"]
