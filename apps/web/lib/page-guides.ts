/**
 * Section-level guidance for the Help hub and any contextual guide surface.
 *
 * The dashboard IA has six primary sections + Settings; `pageGuideFor` matches
 * on those routes (longest prefix wins) so a section link opens one guide.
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
    anchor: "guide-today",
    exact: true,
    en: {
      title: "Today",
      body: "What needs a decision now and how your branches are performing.",
    },
    ar: {
      title: "اليوم",
      body: "ما يحتاج قراراً الآن وكيف تؤدي فروعك.",
    },
  },
  {
    path: "/dashboard/customers",
    anchor: "guide-customers",
    en: {
      title: "Customers",
      body: "Inbox, review requests, customer records and leads in one place.",
    },
    ar: {
      title: "العملاء",
      body: "صندوق الوارد وطلبات التقييم وسجلات العملاء والمحتملين في مكان واحد.",
    },
  },
  {
    path: "/dashboard/branches",
    anchor: "guide-branches",
    en: {
      title: "Branches",
      body: "Every branch profile, hours, services and what needs attention.",
    },
    ar: {
      title: "الفروع",
      body: "ملف كل فرع وساعات العمل والخدمات وما يحتاج انتباهك.",
    },
  },
  {
    path: "/dashboard/protection",
    anchor: "guide-protection",
    en: {
      title: "Protection",
      body: "Alerts, branch changes and monitoring for fake listings and brand misuse.",
    },
    ar: {
      title: "الحماية",
      body: "التنبيهات وتغييرات الفروع ومراقبة القوائم المزيفة وإساءة استخدام العلامة.",
    },
  },
  {
    path: "/dashboard/growth",
    anchor: "guide-growth",
    en: {
      title: "Growth",
      body: "Performance, visibility and content for every branch.",
    },
    ar: {
      title: "النمو",
      body: "الأداء والظهور والمحتوى لكل فرع.",
    },
  },
  {
    path: "/dashboard/reports",
    anchor: "guide-reports",
    en: {
      title: "Reports",
      body: "Monthly reports, exports and report history.",
    },
    ar: {
      title: "التقارير",
      body: "التقارير الشهرية والتصدير وسجل التقارير.",
    },
  },
  {
    path: "/dashboard/settings",
    anchor: "guide-settings",
    en: {
      title: "Settings",
      body: "Account, connections, AI behaviour and billing.",
    },
    ar: {
      title: "الإعدادات",
      body: "الحساب والاتصالات وسلوك الذكاء الاصطناعي والفوترة.",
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
