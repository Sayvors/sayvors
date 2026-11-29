/**
 * Page-level guidance shared by the dashboard strip and the Help hub.
 *
 * `pageGuideFor` uses the longest matching prefix, so nested routes inherit the
 * closest guide (channels/inbox over channels, locations/new over locations).
 * `/dashboard` itself is exact; otherwise every dashboard route would match it.
 */

export interface PageGuideCopy {
  title: string;
  body: string;
}

export interface PageGuideEntry {
  path: string;
  anchor: string;
  exact?: boolean;
  en: PageGuideCopy;
  ar: PageGuideCopy;
}

export const PAGE_GUIDES: PageGuideEntry[] = [
  {
    path: "/dashboard",
    anchor: "guide-dashboard",
    exact: true,
    en: {
      title: "Dashboard",
      body: "Your business at a glance — reviews, leads, posts, and what needs attention.",
    },
    ar: {
      title: "لوحة التحكم",
      body: "نظرة سريعة على نشاطك — التقييمات والعملاء والمنشورات وما يحتاج انتباهك.",
    },
  },
  {
    path: "/dashboard/analytics",
    anchor: "guide-analytics",
    en: {
      title: "Analytics",
      body: "See how reviews, leads, and posts trend; compare date ranges.",
    },
    ar: {
      title: "التحليلات",
      body: "اتجاهات التقييمات والعملاء والمنشورات؛ قارن الفترات من محدد التاريخ.",
    },
  },
  {
    path: "/dashboard/benchmark",
    anchor: "guide-benchmark",
    en: {
      title: "Benchmark",
      body: "Compare your locations with peers using public review data; deep research uses AI credit.",
    },
    ar: {
      title: "المقارنة المرجعية",
      body: "قارن مواقعك بالمنافسين من بيانات التقييمات العامة؛ البحث العميق يستهلك رصيد AI.",
    },
  },
  {
    path: "/dashboard/ai-visibility",
    anchor: "guide-ai-visibility",
    en: {
      title: "AI Visibility",
      body: "Check whether AI search tools mention your business and which sources they use.",
    },
    ar: {
      title: "ظهور نشاطك في AI",
      body: "تحقق مما إذا كانت أدوات البحث بالذكاء الاصطناعي تذكر نشاطك وما المصادر التي تستخدمها.",
    },
  },
  {
    path: "/dashboard/channels/inbox",
    anchor: "guide-inbox",
    en: {
      title: "Inbox",
      body: "Reply to messages; AI drafts wait for your approval before sending.",
    },
    ar: {
      title: "الرسائل",
      body: "رُد على الرسائل؛ مسودات AI تنتظر موافقتك قبل الإرسال.",
    },
  },
  {
    path: "/dashboard/channels",
    anchor: "guide-channels",
    en: {
      title: "Channels",
      body: "Connect Google, WhatsApp, Instagram, or Facebook; each channel has its own permissions.",
    },
    ar: {
      title: "القنوات",
      body: "اربط Google وWhatsApp وInstagram وFacebook؛ لكل قناة صلاحياتها.",
    },
  },
  {
    path: "/dashboard/locations/new",
    anchor: "guide-create-location",
    en: {
      title: "Create a location",
      body: "Duplicate check, address, map pin, then Google verification.",
    },
    ar: {
      title: "إنشاء موقع",
      body: "فحص التكرار، العنوان، الدبوس، ثم التحقق من Google.",
    },
  },
  {
    path: "/dashboard/locations",
    anchor: "guide-locations",
    en: {
      title: "Locations",
      body: "Manage Google locations, profile fields, groups, and verification.",
    },
    ar: {
      title: "المواقع",
      body: "أدر مواقع Google وملفاتها ومجموعاتها والتحقق.",
    },
  },
  {
    path: "/dashboard/verification",
    anchor: "guide-verification",
    en: {
      title: "Verification",
      body: "See Google's eligible verification methods and each location's state.",
    },
    ar: {
      title: "التحقق",
      body: "اطلع على طرق التحقق المؤهلة من Google وحالة كل موقع.",
    },
  },
  {
    path: "/dashboard/posts-media",
    anchor: "guide-posts",
    en: {
      title: "Posts & Media",
      body: "Draft, schedule, and publish Google posts; media lives here too.",
    },
    ar: {
      title: "المنشورات والوسائط",
      body: "اكتب المنشورات وجدولها وانشرها على Google؛ الوسائط هنا أيضاً.",
    },
  },
  {
    path: "/dashboard/customers",
    anchor: "guide-customers",
    en: {
      title: "Customers",
      body: "Everyone who messaged or reviewed you, with lead status.",
    },
    ar: {
      title: "العملاء",
      body: "كل من راسلك أو قيّمك، مع حالة العميل المحتمل.",
    },
  },
  {
    path: "/dashboard/reviews",
    anchor: "guide-reviews",
    en: {
      title: "Reviews",
      body: "Read reviews, draft AI replies, approve, and publish to Google.",
    },
    ar: {
      title: "التقييمات",
      body: "اقرأ التقييمات، واطلب مسودة AI، ووافق ثم انشر على Google.",
    },
  },
  {
    path: "/dashboard/databank",
    anchor: "guide-databank",
    en: {
      title: "Databank",
      body: "Upload business knowledge so AI answers from your facts.",
    },
    ar: {
      title: "بنك المعرفة",
      body: "ارفع معرفة نشاطك ليجيب AI من حقائقك.",
    },
  },
  {
    path: "/dashboard/memory",
    anchor: "guide-memory",
    en: {
      title: "Memory",
      body: "Review lessons the AI learned from conversations.",
    },
    ar: {
      title: "الذاكرة",
      body: "راجع الدروس التي تعلّمها AI من المحادثات.",
    },
  },
  {
    path: "/dashboard/billing",
    anchor: "guide-billing",
    en: {
      title: "Billing",
      body: "AI credit, top-ups, plan, and usage.",
    },
    ar: {
      title: "الفوترة",
      body: "رصيد AI والشحن والخطة والاستخدام.",
    },
  },
  {
    path: "/dashboard/usage",
    anchor: "guide-usage",
    en: {
      title: "Usage",
      body: "Token, message, and AI usage over time.",
    },
    ar: {
      title: "الاستخدام",
      body: "استهلاك الرموز والرسائل وAI عبر الوقت.",
    },
  },
  {
    path: "/dashboard/team",
    anchor: "guide-team",
    en: {
      title: "Team",
      body: "Invite teammates and set permissions.",
    },
    ar: {
      title: "الفريق",
      body: "ادعُ زملاءك واضبط صلاحياتهم.",
    },
  },
  {
    path: "/dashboard/settings",
    anchor: "guide-settings",
    en: {
      title: "Settings",
      body: "Workspace preferences, language, and account settings.",
    },
    ar: {
      title: "الإعدادات",
      body: "تفضيلات مساحة العمل واللغة وإعدادات الحساب.",
    },
  },
  {
    path: "/dashboard/profile",
    anchor: "guide-profile",
    en: {
      title: "Profile",
      body: "Your profile, photo, and account security.",
    },
    ar: {
      title: "الملف الشخصي",
      body: "ملفك الشخصي وصورتك وأمان الحساب.",
    },
  },
  {
    path: "/dashboard/plans",
    anchor: "guide-plans",
    en: {
      title: "Plans",
      body: "Compare plans, limits, and features.",
    },
    ar: {
      title: "الخطط",
      body: "قارن الخطط والحدود والميزات.",
    },
  },
  {
    path: "/dashboard/outbox",
    anchor: "guide-outbox",
    en: {
      title: "Outbox",
      body: "Outgoing email and message delivery status.",
    },
    ar: {
      title: "الصادر",
      body: "البريد والرسائل الصادرة وحالة التسليم.",
    },
  },
  {
    path: "/dashboard/issues",
    anchor: "guide-issues",
    en: {
      title: "Issues",
      body: "Open issues and tasks that need a human.",
    },
    ar: {
      title: "المشكلات",
      body: "المشكلات والمهام التي تحتاج تدخلاً.",
    },
  },
];

const SORTED = [...PAGE_GUIDES].sort((a, b) => b.path.length - a.path.length);

export function pageGuideFor(pathname: string): PageGuideEntry | null {
  if (pathname === "/dashboard/help") return null;
  return (
    SORTED.find((entry) =>
      entry.exact
        ? pathname === entry.path
        : pathname === entry.path || pathname.startsWith(`${entry.path}/`),
    ) ?? null
  );
}

export function pageGuideCopy(
  entry: PageGuideEntry,
  locale: string,
): PageGuideCopy {
  return locale === "ar" ? entry.ar : entry.en;
}
