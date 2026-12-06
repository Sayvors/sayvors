/* Arabic labels for common Google review topic keywords.
 *
 * Google supplies English topic names. When a viewer uses the Arabic
 * interface, we show the English keyword followed by its Arabic gloss in
 * brackets so the meaning is clear. Unknown topics fall back to the English
 * keyword alone — never block on a missing entry.
 *
 * This is UI-only: matching, counting and storage all keep using the English
 * keyword as the canonical key.
 */

export const ARABIC_TOPIC_TRANSLATIONS: Record<string, string> = {
  // Service & behavior
  "Staff behavior": "سلوك الموظفين",
  "Friendly service": "خدمة ودودة",
  "Classy service": "خدمة راقية",
  "Professional service": "خدمة احترافية",
  "Refined service": "خدمة أنيقة",
  "Respectful staff": "موظفون محترمون",
  "Respectful treatment": "معاملة محترمة",
  "Staff manners": "أخلاق الموظفين",
  "Staff cooperation": "تعاون الموظفين",
  "Customer service": "خدمة العملاء",
  "Service quality": "جودة الخدمة",
  "Service speed": "سرعة الخدمة",
  "Fast service": "خدمة سريعة",
  "Slow service": "خدمة بطيئة",
  "Polite staff": "موظفون مؤدبون",
  "Helpful staff": "موظفون مساعدون",
  "Friendly staff": "موظفون ودودون",
  "Rude staff": "موظفون وقحون",

  // Store / shop attributes
  "Excellent shop": "متجر ممتاز",
  "Product variety": "تنوع المنتجات",
  "Product quality": "جودة المنتجات",
  "All-in-one store": "متجر شامل",
  "tidy shop": "متجر مرتب",
  "Clean store": "متجر نظيف",
  "Nicely organized": "منظم بشكل جيد",
  "Wide selection": "تشكيلة واسعة",
  "Reasonable prices": "أسعار معقولة",
  "Good prices": "أسعار جيدة",
  "Great prices": "أسعار ممتازة",
  "Expensive": "غالي الثمن",
  "Discounts": "تخفيضات",
  "Sales": "تخفيضات",

  // Convenience
  "Easy parking": "موقف سيارات سهل",
  Parking: "موقف سيارات",
  Accessibility: "سهولة الوصول",
  "Quick access": "وصول سريع",
  "Convenient location": "موقع مناسب",

  // Time / speed
  "Repair speed": "سرعة الإصلاح",
  "Fast repair": "إصلاح سريع",
  "Quick service": "خدمة سريعة",
  "Wait time": "وقت الانتظار",
  "No waiting": "بدون انتظار",
  "Short wait": "انتظار قصير",
  "Long wait": "انتظار طويل",
  "Delivery speed": "سرعة التوصيل",
  "On time": "في الموعد",
  "Timely": "في الوقت المحدد",

  // Quality
  "Excellent quality": "جودة ممتازة",
  "Good quality": "جودة جيدة",
  "High quality": "جودة عالية",
  "Poor quality": "جودة رديئة",
  "Fresh food": "طعام طازج",
  "Great food": "طعام رائع",
  "Delicious food": "طعام لذيذ",
  "Tasty": "لذيذ",
  "Flavorful": "مليء بالنكهة",

  // Communication & banking
  "communication": "التواصل",
  "Response time": "وقت الاستجابة",
  "Response": "الاستجابة",
  "Follow up": "المتابعة",
  "Information": "المعلومات",
  "Digital Bank": "البنك الرقمي",
  "stc bank": "بنك STC",
  "stc pay": "STC Pay",
  "money transfer": "تحويل الأموال",
  "Tellers area": "منطقة الصرافين",
  "Teller service": "خدمة الصرافين",
  "ATM": "الصراف الآلي",
  "ATMs": "الصرافات الآلية",
  "Queue": "الطابور",
  "Waiting line": "طابور الانتظار",

  // Food specifics
  "Beef burger": "برجر لحم",
  "Big bash burger": "برجر كبير",
  "Chicken": "دجاج",
  "Fries": "بطاطس مقلية",
  "Drinks": "مشروبات",
  "Coffee": "قهوة",
  "Tea": "شاي",
  "Dessert": "حلوى",
  "Portion size": "حجم الحصة",
  Portions: "الحصص",
  "Bread": "خبز",
  "Garlic": "ثوم",
  "Spicy": "حار",
  "Crispy": "مقرمش",
  "Fresh": "طازج",
  Menu: "القائمة",
  "Food quality": "جودة الطعام",

  // Miscellaneous
  "Atmosphere": "الأجواء",
  Ambiance: "الأجواء",
  "Cleanliness": "النظافة",
  Clean: "نظيف",
  "Bathroom": "الحمام",
  "Restrooms": "دورات المياه",
  "Music": "الموسيقى",
  "Lighting": "الإضاءة",
  "Comfortable seating": "مقاعد مريحة",
  "Kids friendly": "مناسب للأطفال",
  "Family friendly": "مناسب للعائلات",
  "Pet friendly": "مسموح بالحيوانات الأليفة",
  "Branches": "الفروع",
  "Branch availability": "توفر الفروع",
  "Opening hours": "ساعات العمل",
  "Closed": "مغلق",
  "Location": "الموقع",
  "Building": "المبنى",
  "Entrance": "المدخل",
  "Security": "الأمن",
  "Safety": "السلامة",
  "Clean environment": "بيئة نظيفة",
  "Account closure": "إغلاق الحساب",
  "Account management": "إدارة الحساب",
  "Mobile app": "تطبيق الجوال",
  "App experience": "تجربة التطبيق",
  "Online service": "خدمة عبر الإنترنت",
  "Website": "الموقع الإلكتروني",
  "Price": "السعر",
  "Value for money": "قيمة مقابل المال",
  "Payment options": "خيارات الدفع",
  "Card payment": "الدفع بالبطاقة",
  "Cash": "نقداً",
};

/** English keyword → “Keyword (عربي)” when a translation exists.
 *
 * `aiLabels` (from the cached backend translation) wins; the static map is
 * only the instant fallback while that request is in flight or unavailable.
 */
export function topicLabelWithArabic(
  keyword: string,
  locale?: string,
  aiLabels?: Record<string, string>,
): string {
  if (!locale?.toLowerCase().startsWith("ar")) return keyword;
  const base = keyword.trim();
  const ar = aiLabels?.[base] ?? aiLabels?.[keyword] ?? ARABIC_TOPIC_TRANSLATIONS[base];
  return ar ? `${base} (${ar})` : base;
}
