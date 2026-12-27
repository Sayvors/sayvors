/**
 * Arabic display names for review-mined topic terms. The backend stores
 * English canonical terms (e.g. "service", "waiting time"); mapping them at
 * the presentation layer preserves the raw API payload while Arabic UI reads
 * naturally. Unknown terms are returned unchanged rather than guessed.
 */
const REVIEW_TERM_LABELS_AR: Record<string, string> = {
  service: "الخدمة",
  "customer service": "خدمة العملاء",
  "staff service": "الموظفون والخدمة",
  "waiting time": "وقت الانتظار",
  "wait time": "وقت الانتظار",
  wait: "الانتظار",
  price: "السعر",
  "price value": "القيمة مقابل السعر",
  value: "القيمة",
  quality: "الجودة",
  cleanliness: "النظافة",
  hygiene: "النظافة",
  location: "الموقع",
  staff: "الموظفون",
  food: "الطعام",
  taste: "المذاق",
  speed: "السرعة",
  "order accuracy": "دقة الطلب",
  ambience: "الأجواء",
  atmosphere: "الأجواء",
  parking: "مواقف السيارات",
  delivery: "التوصيل",
  portion: "الحصة",
  "portion size": "حجم الحصة",
  hospitality: "الضيافة",
  freshness: "الطزاجة",
  menu: "القائمة",
  noise: "الضوضاء",
  other: "أخرى",
};

export function reviewTermLabel(name: string, locale: string): string {
  if (locale !== "ar") return name;
  const key = name
    .trim()
    .toLowerCase()
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ");
  return REVIEW_TERM_LABELS_AR[key] ?? name;
}
