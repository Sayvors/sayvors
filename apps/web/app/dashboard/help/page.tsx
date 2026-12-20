"use client";

import Link from "next/link";

import { useTour } from "@/components/tour/TourProvider";
import { setChatOpen } from "@/lib/chat-store";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { PAGE_GUIDES, pageGuideCopy } from "@/lib/page-guides";

interface QuickAction {
  title: string;
  body: string;
  href: string;
  cta: string;
}

interface Guide {
  id?: string;
  title: string;
  body: string[];
  href: string;
  cta: string;
  wide?: boolean;
}

interface Copy {
  title: string;
  subtitle: string;
  tour: string;
  quickTitle: string;
  quick: QuickAction[];
  guides: Guide[];
  pagesTitle: string;
  pagesSubtitle: string;
  openPage: string;
  askTitle: string;
  askBody: string;
  askExamples: string[];
  askButton: string;
  stillTitle: string;
  stillBody: string;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    title: "Help & guides",
    subtitle:
      "Short answers for the places people get stuck. For anything else, ask Sayvors in the header.",
    tour: "Take the full tour",
    quickTitle: "Quick actions",
    quick: [
      {
        title: "Connect Google",
        body: "Link the account that manages your locations.",
        href: "/dashboard/channels",
        cta: "Open Channels",
      },
      {
        title: "Create a location",
        body: "Duplicate check, address, map pin, then Google verification.",
        href: "/dashboard/locations/new",
        cta: "Create location",
      },
      {
        title: "Verify a location",
        body: "See what Google is offering and what to do next.",
        href: "/dashboard/verification",
        cta: "Open Verification",
      },
    ],
    guides: [
      {
        id: "connect",
        title: "Connect Google Business Profile",
        body: [
          "Use the Google account that owns or manages the location. Owner or manager access is required to verify it.",
          "One connection can expose several Business Profile accounts; the create wizard lets you choose the target account.",
          "For WhatsApp or Meta, the Meta app must be approved for the permissions you request.",
        ],
        href: "/dashboard/channels",
        cta: "Open Channels",
      },
      {
        id: "create",
        title: "Create a location",
        body: [
          "Sayvors checks Google for duplicates, validates the category and address, then creates the location.",
          "If the map is unavailable, paste a Google Maps link or coordinates. The address step shows exactly where to copy the URL.",
          "The listing stays invisible until Google verifies it.",
        ],
        href: "/dashboard/locations/new",
        cta: "Create a location",
      },
      {
        id: "verification",
        title: "Verification methods",
        body: [
          "Google decides which methods are eligible: Instant, SMS, email, phone call, or postcard. Sayvors cannot force a method Google did not offer.",
          "Instant is not a one-time step. It can succeed repeatedly; if Instant is the only card, that is Google's only eligible method.",
          "If Instant fails, refresh. Google may offer another method, or require Google Business Profile. Video verification is only in Business Profile.",
          "The Locations page reads the same verification record; if it lags, refresh the page.",
        ],
        href: "/dashboard/verification",
        cta: "Open Verification",
        wide: true,
      },
      {
        id: "posts",
        title: "Posts & scheduling",
        body: [
          "Posts publish in the location's local timezone. Schedule ahead of time; the background publisher picks up due posts.",
          "Google may reject content that does not follow its post policies; the error is shown on the post.",
        ],
        href: "/dashboard/posts-media",
        cta: "Open Posts & Media",
      },
      {
        id: "reviews",
        title: "Reviews & AI replies",
        body: [
          "AI drafts replies; they are not published until approved, unless auto-reply is enabled for the location.",
          "Use the review issue queue to track complaints that need a human.",
        ],
        href: "/dashboard/reviews",
        cta: "Open Reviews",
      },
      {
        id: "billing",
        title: "Billing & credit",
        body: [
          "AI credit is consumed by drafting, research and other LLM actions.",
          "Top up or change the plan in Billing; plan limits are shown before you upgrade.",
        ],
        href: "/dashboard/billing",
        cta: "Open Billing",
      },
      {
        id: "mcp",
        title: "AI connections (MCP): permissions vs Auto Pilot",
        body: [
          "Workspace MCP Auto Pilot (top list): a workspace-wide setting that chooses which action areas may run without manual approval for every connected AI client. Turn on all = Auto Pilot ON; Turn off all = Auto Pilot OFF.",
          "Permissions for this new connection (lower checkboxes): the scopes the specific token you are creating receives. Read-only is always included; drafts, ticket actions and publish requests are optional.",
          "\"Grant all permissions + turn on Auto Pilot\" is just a shortcut: it selects all scopes for the new token and turns on every Workspace Auto Pilot area. Existing connections keep their own scopes.",
          "Even with Auto Pilot ON, reads stay read-only and every action is still policy-checked, audited and rate-limited.",
        ],
        href: "/dashboard/settings#mcp-connections",
        cta: "Open AI connections",
        wide: true,
      },
    ],
    pagesTitle: "Page-by-page guide",
    pagesSubtitle:
      "What each page is for and where to go next. Every dashboard page also shows a short guide bar at the top.",
    openPage: "Open page",
    askTitle: "Ask Sayvors",
    askBody:
      "Ask Sayvors is the assistant in the top bar. It answers from your live reviews, locations, posts, analytics, and billing data — and can explain what a page or setting does.",
    askExamples: [
      "Why does this location show Unverified?",
      "Which reviews still need a reply?",
      "How many reviews did we get this month?",
      "What changed in my leads this week?",
      "How do Google verification methods work?",
    ],
    askButton: "Ask Sayvors now",
    stillTitle: "Still stuck?",
    stillBody:
      "Ask Sayvors in the top bar, or replay the guided tour. The tour points at the same pages and controls.",
  },
  ar: {
    title: "المساعدة والأدلة",
    subtitle:
      "إجابات قصيرة للمواضع التي يتعثر فيها المستخدمون. لأي شيء آخر، اسأل Sayvors من الشريط العلوي.",
    tour: "ابدأ الجولة الكاملة",
    quickTitle: "إجراءات سريعة",
    quick: [
      {
        title: "ربط Google",
        body: "اربط الحساب الذي يدير مواقعك.",
        href: "/dashboard/channels",
        cta: "فتح القنوات",
      },
      {
        title: "إنشاء موقع",
        body: "فحص التكرار، العنوان، الدبوس، ثم تحقق Google.",
        href: "/dashboard/locations/new",
        cta: "إنشاء موقع",
      },
      {
        title: "التحقق من موقع",
        body: "اعرف ما تقدمه Google والخطوة التالية.",
        href: "/dashboard/verification",
        cta: "فتح التحقق",
      },
    ],
    guides: [
      {
        id: "connect",
        title: "ربط Google Business Profile",
        body: [
          "استخدم حساب Google المالك أو المدير للموقع. صلاحية المالك أو المدير مطلوبة للتحقق.",
          "اتصال واحد قد يعرض عدة حسابات Business Profile؛ تتيح لك معالجة الإنشاء اختيار الحساب.",
          "لـ WhatsApp أو Meta، يجب اعتماد تطبيق Meta للصلاحيات المطلوبة.",
        ],
        href: "/dashboard/channels",
        cta: "فتح القنوات",
      },
      {
        id: "create",
        title: "إنشاء موقع",
        body: [
          "تفحص Sayvors Google بحثاً عن التكرار، وتتحقق من الفئة والعنوان، ثم تنشئ الموقع.",
          "إذا كانت الخريطة غير متاحة، الصق رابط Google Maps أو الإحداثيات. تظهر خطوة العنوان مكان نسخ الرابط.",
          "يبقى الموقع غير ظاهر حتى تتحقق منه Google.",
        ],
        href: "/dashboard/locations/new",
        cta: "إنشاء موقع",
      },
      {
        id: "verification",
        title: "طرق التحقق",
        body: [
          "تحدد Google الطرق المؤهلة: فوري، SMS، بريد إلكتروني، مكالمة، أو بطاقة بريدية. لا تستطيع Sayvors فرض طريقة لم تعرضها Google.",
          "التحقق الفوري ليس خطوة لمرة واحدة. قد ينجح مراراً؛ وإذا كان الفوري هو البطاقة الوحيدة فهي الطريقة المؤهلة الوحيدة.",
          "إذا فشل الفوري، حدّث الصفحة. قد تعرض Google طريقة أخرى أو تطلب Google Business Profile. التحقق بالفيديو متاح فقط في Business Profile.",
          "صفحة المواقع تقرأ سجل التحقق نفسه؛ إذا تأخر، حدّث الصفحة.",
        ],
        href: "/dashboard/verification",
        cta: "فتح التحقق",
        wide: true,
      },
      {
        id: "posts",
        title: "المنشورات والجدولة",
        body: [
          "تُنشر المنشورات بالتوقيت المحلي للموقع. اجدولها مسبقاً؛ يلتقط الناشر في الخلفية المنشورات المستحقة.",
          "قد ترفض Google محتوى لا يتبع سياساتها؛ يظهر الخطأ على المنشور.",
        ],
        href: "/dashboard/posts-media",
        cta: "فتح المنشورات والوسائط",
      },
      {
        id: "reviews",
        title: "التقييمات وردود AI",
        body: [
          "يصيغ AI ردوداً؛ لا تُنشر حتى الموافقة، ما لم يكن الرد التلقائي مفعلاً للموقع.",
          "استخدم قائمة مشكلات التقييمات لمتابعة الشكاوى التي تحتاج تدخلاً بشرياً.",
        ],
        href: "/dashboard/reviews",
        cta: "فتح التقييمات",
      },
      {
        id: "billing",
        title: "الفوترة والرصيد",
        body: [
          "يُستهلك رصيد AI في الصياغة والبحث وإجراءات LLM الأخرى.",
          "اشحن الرصيد أو غيّر الخطة من الفوترة؛ تظهر حدود الخطة قبل الترقية.",
        ],
        href: "/dashboard/billing",
        cta: "فتح الفوترة",
      },
      {
        id: "mcp",
        title: "اتصالات الذكاء الاصطناعي (MCP): الصلاحيات مقابل الطيار الآلي",
        body: [
          "الطيار الآلي لـ MCP لمساحة العمل (القائمة العلوية): إعداد على مستوى مساحة العمل يحدد مناطق الإجراءات التي تعمل دون موافقة يدوية لكل تطبيقات الذكاء الاصطناعي المرتبطة. تفعيل الكل = الطيار الآلي مفعّل؛ إيقاف الكل = الطيار الآلي متوقف.",
          "صلاحيات هذا الاتصال الجديد (مربعات الاختيار السفلية): الصلاحيات التي يحصل عليها الرمز الجديد الذي تنشئه. القراءة فقط مشمولة دائماً؛ المسودات وإجراءات التذاكر وطلبات النشر اختيارية.",
          "«منح كل الصلاحيات + تفعيل الطيار الآلي» مجرد اختصار: يحدد كل الصلاحيات للرمز الجديد ويفعّل كل مناطق الطيار الآلي لمساحة العمل. الاتصالات الحالية تحتفظ بصلاحياتها.",
          "حتى مع تفعيل الطيار الآلي، تبقى القراءة للقراءة فقط وكل إجراء يخضع للسياسات والتدقيق وحدود المعدل.",
        ],
        href: "/dashboard/settings#mcp-connections",
        cta: "فتح اتصالات الذكاء الاصطناعي",
        wide: true,
      },
    ],
    pagesTitle: "دليل الصفحات",
    pagesSubtitle:
      "ما الغرض من كل صفحة وأين تذهب بعدها. لكل صفحة في لوحة التحكم شريط دليل قصير في الأعلى.",
    openPage: "فتح الصفحة",
    askTitle: "اسأل Sayvors",
    askBody:
      "Sayvors هو المساعد في الشريط العلوي. يجيب من بياناتك الحية: التقييمات والمواقع والمنشورات والتحليلات والفوترة — ويشرح وظيفة أي صفحة أو إعداد.",
    askExamples: [
      "لماذا يظهر هذا الموقع غير متحقق؟",
      "أي التقييمات ما تزال تحتاج رداً؟",
      "كم تقييماً استلمنا هذا الشهر؟",
      "ماذا تغيّر في العملاء المحتملين هذا الأسبوع؟",
      "كيف تعمل طرق التحقق من Google؟",
    ],
    askButton: "اسأل Sayvors الآن",
    stillTitle: "ما زلت متعثراً؟",
    stillBody:
      "اسأل Sayvors من الشريط العلوي، أو أعد الجولة الإرشادية. تشير الجولة إلى الصفحات والأدوات نفسها.",
  },
};

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

export default function HelpPage() {
  const { locale } = useI18n();
  const { startTour } = useTour();
  const copy = locale === "ar" ? COPY.ar : COPY.en;

  return (
    <main className="team-ui h-full overflow-y-auto p-4 sm:p-6">
      <div className="mx-auto max-w-5xl space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-[24px] font-bold tracking-tight text-ink">
              {copy.title}
            </h1>
            <p className="mt-1 max-w-2xl text-[12.5px] leading-relaxed text-ink/50">
              {copy.subtitle}
            </p>
          </div>
          <button
            type="button"
            onClick={startTour}
            className={`rounded-[8px] border border-ink/[0.10] bg-white px-3.5 py-2 text-[11.5px] font-bold text-deep-violet shadow-sm transition hover:border-deep-violet/30 ${FOCUS_RING}`}
          >
            {copy.tour}
          </button>
        </div>

        <section aria-labelledby="quick-actions">
          <h2
            id="quick-actions"
            className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/40"
          >
            {copy.quickTitle}
          </h2>
          <div className="mt-2 grid gap-3 sm:grid-cols-3">
            {copy.quick.map((action) => (
              <Link
                key={action.href}
                href={action.href}
                className={`group rounded-[8px] border border-ink/[0.08] bg-white p-4 shadow-sm transition hover:border-deep-violet/30 ${FOCUS_RING}`}
              >
                <p className="text-[13px] font-bold text-ink group-hover:text-deep-violet">
                  {action.title}
                </p>
                <p className="mt-1 text-[11.5px] leading-relaxed text-ink/50">
                  {action.body}
                </p>
                <p className="mt-3 text-[11px] font-bold text-deep-violet">
                  {action.cta} →
                </p>
              </Link>
            ))}
          </div>
        </section>

        <section aria-label="Guides">
          <div className="grid gap-4 lg:grid-cols-2">
            {copy.guides.map((guide) => (
              <article
                key={guide.title}
                id={guide.id}
                className={`scroll-mt-24 rounded-[8px] border border-ink/[0.08] bg-white p-4 shadow-sm ${
                  guide.wide ? "lg:col-span-2" : ""
                }`}
              >
                <h2 className="text-[14px] font-bold text-ink">{guide.title}</h2>
                <ul className="mt-2 space-y-1.5">
                  {guide.body.map((line) => (
                    <li
                      key={line}
                      className="flex gap-2 text-[12px] leading-relaxed text-ink/55"
                    >
                      <span aria-hidden className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-deep-violet/45" />
                      <span>{line}</span>
                    </li>
                  ))}
                </ul>
                <Link
                  href={guide.href}
                  className={`mt-3 inline-flex text-[11.5px] font-bold text-deep-violet underline underline-offset-2 ${FOCUS_RING}`}
                >
                  {guide.cta} →
                </Link>
              </article>
            ))}
          </div>
        </section>

        <section id="pages" className="scroll-mt-24 space-y-3">
          <div>
            <h2 className="text-[16px] font-bold text-ink">
              {copy.pagesTitle}
            </h2>
            <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-ink/55">
              {copy.pagesSubtitle}
            </p>
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            {PAGE_GUIDES.map((entry) => {
              const guide = pageGuideCopy(entry, locale);
              return (
                <article
                  key={entry.anchor}
                  id={entry.anchor}
                  className="scroll-mt-24 rounded-[8px] border border-ink/[0.08] bg-white p-3 shadow-sm"
                >
                  <h3 className="text-[12.5px] font-bold text-ink">
                    {guide.title}
                  </h3>
                  <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink/50">
                    {guide.body}
                  </p>
                  <Link
                    href={entry.path}
                    className={`mt-2 inline-flex text-[11px] font-bold text-deep-violet underline underline-offset-2 ${FOCUS_RING}`}
                  >
                    {copy.openPage} →
                  </Link>
                </article>
              );
            })}
          </div>
        </section>

        <section
          id="ask"
          className="scroll-mt-24 rounded-[8px] border border-ink/[0.08] bg-white p-4 shadow-sm"
        >
          <h2 className="text-[14px] font-bold text-ink">{copy.askTitle}</h2>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-ink/55">
            {copy.askBody}
          </p>
          <ul className="mt-3 grid gap-1.5 sm:grid-cols-2">
            {copy.askExamples.map((example) => (
              <li
                key={example}
                className="rounded-[6px] bg-ink/[0.03] px-2.5 py-1.5 text-[11.5px] leading-relaxed text-ink/60 dark:bg-fog/[0.04] dark:text-fog/60"
              >
                “{example}”
              </li>
            ))}
          </ul>
          <button
            type="button"
            onClick={() => setChatOpen(true)}
            className={`mt-3 rounded-[8px] bg-deep-violet px-4 py-2 text-[11.5px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90 ${FOCUS_RING}`}
          >
            {copy.askButton}
          </button>
        </section>

        <section className="rounded-[8px] border border-ink/[0.08] bg-white p-4 shadow-sm">
          <h2 className="text-[14px] font-bold text-ink">{copy.stillTitle}</h2>
          <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-ink/55">
            {copy.stillBody}
          </p>
        </section>
      </div>
    </main>
  );
}
