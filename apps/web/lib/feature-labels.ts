/* Canonical feature labels, shared by the tenant plans page and the
 * upgrade prompt. Keys must match billing/features.py FEATURE_CATALOG. */

export const FEATURE_LABELS: Record<string, string> = {
  channels: "Messaging channels",
  messaging: "Inbox messaging",
  ai_replies: "AI replies",
  reviews: "Review management",
  posts: "Social posts",
  media: "Media library",
  analytics: "Analytics",
  automation: "Automation rules",
  databank: "Knowledge base",
  crawler: "Website crawler",
  leads: "Lead pipeline",
  voice: "Voice & TTS",
  scheduling: "Scheduling",
  assistant: "AI assistant",
  social_response_style: "Social response style",
  bulk_edit_csv: "Bulk edit CSV",
  benchmarking: "Benchmarking",
  benchmark_external: "External benchmark peers",
  verifications: "Verifications",
  growth: "Growth insights",
  ticket_assignment: "Ticket assignment",
  voice_replies: "Voice replies (beta)",
  reports: "Reports",
  employee_mentions: "Employee mentions",
  social_inbox: "WhatsApp & social inbox",
  review_requests: "Review requests",
  guard: "Guard alerts",
  brand_protection: "Brand Protection",
  integrations_api: "Advanced integrations & API",
};

export const FEATURE_ORDER: string[] = [
  "channels",
  "messaging",
  "ai_replies",
  "reviews",
  "posts",
  "media",
  "analytics",
  "automation",
  "databank",
  "crawler",
  "leads",
  "voice",
  "scheduling",
  "assistant",
  "social_response_style",
  "bulk_edit_csv",
  "benchmarking",
  "benchmark_external",
  "verifications",
  "growth",
  "ticket_assignment",
  "voice_replies",
  "reports",
  "employee_mentions",
  "social_inbox",
  "review_requests",
  "guard",
  "brand_protection",
  "integrations_api",
];

export function featureLabel(key: string): string {
  return FEATURE_LABELS[key] ?? key;
}

/** Arabic labels for the same catalog (MSA UI). Keys must match FEATURE_LABELS. */
export const FEATURE_LABELS_AR: Record<string, string> = {
  channels: "قنوات المراسلة",
  messaging: "مراسلة الوارد",
  ai_replies: "ردود الذكاء الاصطناعي",
  reviews: "إدارة التقييمات",
  posts: "منشورات التواصل",
  media: "مكتبة الوسائط",
  analytics: "التحليلات",
  automation: "قواعد الأتمتة",
  databank: "بنك المعرفة",
  crawler: "زاحف الموقع",
  leads: "خط العملاء المحتملين",
  voice: "الصوت والنص المنطوق",
  scheduling: "الجدولة",
  assistant: "مساعد الذكاء الاصطناعي",
  social_response_style: "أسلوب الرد على التواصل",
  bulk_edit_csv: "تعديل جماعي CSV",
  benchmarking: "المقارنة المرجعية",
  benchmark_external: "المنافسون الخارجيون",
  verifications: "التحقق",
  growth: "رؤى النمو",
  ticket_assignment: "إسناد التذاكر",
  voice_replies: "الردود الصوتية (تجريبي)",
  reports: "التقارير",
  employee_mentions: "الإشارات إلى الموظفين",
  social_inbox: "واتساب وصندوق التواصل الاجتماعي",
  review_requests: "طلبات التقييم",
  guard: "تنبيهات الحماية",
  brand_protection: "حماية العلامة التجارية",
  integrations_api: "التكاملات المتقدمة وواجهة API",
};

/** Catalog label in the tenant's language. Unknown keys fall back to the key
 *  itself rather than to English, so an added feature is visible in review
 *  instead of silently showing a stale translation. */
export function featureLabelFor(key: string, locale: string): string {
  if (locale === "ar") return FEATURE_LABELS_AR[key] ?? FEATURE_LABELS[key] ?? key;
  return FEATURE_LABELS[key] ?? key;
}
