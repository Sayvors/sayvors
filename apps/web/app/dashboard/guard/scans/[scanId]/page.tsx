"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { mapsPlaceUrl } from "@/lib/google-links";
import { resolveMediaUrl } from "@/lib/media-url";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface ScanAlert {
  id: string;
  alert_type: "FAKE_LISTING" | "DATA_TAMPERED" | string;
  status: "OPEN" | "REPORTED" | "RESOLVED" | "IGNORED" | string;
  place_id: string;
  channel_id: string | null;
  guard_change_id: string | null;
  listing_name: string | null;
  address: string | null;
  google_maps_uri: string | null;
  website_url?: string | null;
  report_url: string;
  detected_value: Record<string, unknown>;
  expected_value: Record<string, unknown>;
  severity: string;
  confidence: number | null;
  source_keyword: string | null;
  first_seen_at: string;
  last_seen_at: string;
  notes: string | null;
}

interface CandidateRow {
  kind?: string;
  verdict?: string;
  reason?: string | null;
  alert_type?: string | null;
  alert_status?: string | null;
  place_id?: string | null;
  name?: string | null;
  host?: string | null;
  domain?: string | null;
  score?: number | null;
  severity?: string | null;
  sources?: string[];
  fetch_status?: string | null;
  fetch_error?: string | null;
  fetch_fallback_url?: string | null;
  parked?: boolean | null;
  registrar?: string | null;
  changes?: string[];
  reasons?: string[];
  branch?: string | null;
  source?: string | null;
  media_kind?: string | null;
  media_name?: string | null;
  parent_review_id?: string | null;
  content_sha256?: string | null;
  categories?: string[];
  confidence?: number | null;
  engine?: string | null;
  count?: number | null;
  error?: string | null;
  search_keyword?: string | null;
  search_country?: string | null;
  permutations_generated?: number;
  permutations_resolved?: number;
  official_subdomains_checked?: number;
  search_queries?: number;
  ct_queries?: number;
  candidates?: number;
}

interface CandidateLog {
  locations?: CandidateRow[];
  websites?: CandidateRow[];
  media?: CandidateRow[];
  truncated?: { locations?: boolean; websites?: boolean; media?: boolean };
}

interface ScanDetail {
  id: string;
  brand_id: string;
  brand_name: string;
  source: string;
  status: string;
  queries: number;
  candidates: number;
  website_queries?: number;
  website_candidates?: number;
  media_checked?: number;
  media_baselined?: number;
  media_flagged?: number;
  media_error?: string | null;
  alerts_created: number;
  alerts: ScanAlert[];
  error: string | null;
  website_error?: string | null;
  website_review?: Array<{
    host?: string | null;
    domain?: string | null;
    alert_type?: string | null;
    reason?: string | null;
    score?: number | null;
  }>;
  candidate_log?: CandidateLog;
  created_at: string;
}

const COPY = {
  en: {
    eyebrow: "BRAND PROTECTION · SCAN",
    title: "Scan details",
    back: "Back to Brand protection",
    loading: "Loading scan details…",
    loadFailed: "Could not load this scan.",
    retry: "Retry",
    brand: "Brand",
    when: "When",
    trigger: "Trigger",
    status: "Status",
    keywords: "Queries run",
    candidates: "Candidates checked",
    websiteQueries: "Website queries",
    websiteCandidates: "Website candidates",
    mediaChecked: "Media checked",
    mediaBaselined: "Photos baselined (first sync)",
    mediaFlagged: "Photos flagged",
    newAlerts: "New alerts",
    sourceManual: "Manual",
    sourceScheduled: "Scheduled",
    sourceMcp: "MCP",
    statusOk: "Completed",
    statusFailed: "Failed",
    errorTitle: "Scan error",
    websiteWarningTitle: "Website protection warning",
    mediaWarningTitle: "Media protection warning",
    alertsTitle: "Alerts created by this scan",
    alertsCount: "{n} alert(s)",
    noAlerts: "This scan created no new alerts.",
    noAlertsHint: "No new suspicious listings, websites or unauthorized edits were found in this run.",
    openBrandProtection: "Open Brand protection",
    fakeListing: "Suspected fake listing",
    duplicateListing: "Duplicate listing",
    reviewAnomaly: "Review anomaly",
    mediaAlert: "Suspicious photo",
    tampered: "Unauthorized edit",
    lookalike: "Lookalike domain",
    impersonation: "Impersonation website",
    agentSite: "Unauthorized agent site",
    unexpectedSubdomain: "Unexpected subdomain",
    websiteReviewTitle: "Website candidates not alerted",
    websiteReviewHint:
      "Suppressed by the deterministic review pass or recorded in shadow mode for tuning.",
    websiteReviewReasonShadow: "Shadow mode",
    candidateLogTitle: "All candidates checked",
    candidateLogHint:
      "Every location and website candidate this scan examined, with its verdict. Dashboard-only; email and notifications stay summary-only.",
    candidateLogLocations: "Locations",
    candidateLogWebsites: "Websites",
    candidateLogMedia: "Gallery & review media",
    candidateLogFilterAll: "All",
    candidateLogFilterAlerts: "Alerts",
    candidateLogFilterSuppressed: "Suppressed",
    candidateLogFilterOk: "OK / not suspicious",
    candidateLogTruncated: "Some rows were omitted at the per-scan cap.",
    candidateLogEmpty: "No candidates match this filter.",
    candidateLogStatPermutations: "permutations",
    candidateLogStatRegistered: "registered",
    candidateLogStatSubdomains: "official subdomains",
    candidateLogStatSearch: "search queries",
    candidateLogStatCt: "CT queries",
    candidateLogFetchOk: "Loaded",
    candidateLogFetchUnreachable: "Unreachable",
    candidateLogFetchNotFetched: "Not fetched",
    candidateLogFetchNonHtml: "Not a page",
    candidateLogFetchTooLarge: "Too large",
    candidateLogParked: "Parked",
    alertStatuses: {
      created: "New alert",
      already_open: "Existing alert",
      escalated: "Escalated",
    } as Record<string, string>,
    candidateLogHost: "Host / place",
    candidateLogVerdict: "Verdict",
    candidateLogType: "Type",
    candidateLogScore: "Score",
    candidateLogReason: "Reason",
    candidateLogFetch: "Fetch",
    candidateLogSources: "Sources",
    mediaSource: "Source",
    mediaSourceGallery: "Gallery/profile photo",
    mediaSourceReview: "Review photo",
    mediaEvidence: "Photo evidence",
    mediaCategories: "What the photo appears to contain",
    mediaConfidence: "Detection confidence",
    mediaFingerprint: "Photo SHA-256",
    previewWithheld: "Preview withheld: sensitive category",
    mediaCategoryLabels: {
      spam_contact: "Spam / contact details",
      scam_fraud: "Scam, spam or fraud",
      impersonation: "Brand impersonation",
      abusive_hate: "Abusive or hateful content",
      nsfw: "Nudity or sexual content",
      illegal_goods: "Illegal goods or content",
    } as Record<string, string>,
    verdicts: {
      alert: "Alert",
      shadow: "Shadow mode",
      suppressed: "Suppressed",
      official: "Official",
      approved_partner: "Approved partner",
      not_brand: "Not your brand",
      not_suspicious: "Not suspicious",
      skipped: "Skipped (limit)",
      baseline: "Baseline",
      pending: "Pending",
      clean: "Clean",
      failed: "Failed",
    } as Record<string, string>,
    severity: "Severity",
    placeId: "Place ID",
    sourceKeyword: "Search keyword",
    domain: "Domain",
    websiteUrl: "Website URL",
    openWebsite: "Open website",
    reportSafeBrowsing: "Report to Google Safe Browsing",
    websiteEvidence: "Website evidence",
    expectedWebsites: "Official/approved websites",
    firstSeen: "First seen",
    lastSeen: "Last seen",
    detectedTitle: "Suspicious listing details",
    expectedTitle: "Official profile details",
    changesTitle: "Changed fields",
    googleMaps: "Open on Google Maps",
    googleReport: "Open Google report form",
    reportGuide: "Report guide",
    worldwide: "Worldwide",
    noDetails: "No extra details recorded.",
    statusOpen: "Open",
    statusReported: "Reported",
    statusResolved: "Resolved",
    statusIgnored: "Ignored",
    labels: {
      name: "Name",
      phone: "Phone",
      website: "Website",
      address: "Address",
      matched_alias: "Matched alias",
      search_keyword: "Search keyword",
      search_country: "Search country",
      confidence: "Confidence",
      reasons: "Why it was flagged",
      nearest_official_meters: "Nearest official branch (meters)",
      latitude: "Latitude",
      longitude: "Longitude",
      official_names: "Official names",
      official_phones: "Official phones",
      official_websites: "Official websites",
      official_place_ids: "Official place IDs",
      domain: "Domain",
      host: "Host",
      url: "Website URL",
      title: "Page title",
      description: "Page description",
      signals: "Why it was flagged",
      score: "Risk score",
      fetch_status: "Page fetch status",
      page_excerpt: "Page excerpt",
      forms: "Forms found",
      has_login_form: "Login form detected",
      has_payment_form: "Payment form detected",
      claims_official: "Claims to be official",
      claims_agent: "Claims to be an agent/branch",
      brand_mentioned: "Brand mentioned on page",
      official_phone_found: "Official phone found",
      official_address_found: "Official address found",
      discovery: "Discovery sources",
      search_query: "Search query",
      official_domains: "Official domains",
      approved_domains: "Approved partner domains",
      registrar: "Registrar",
      abuse_email: "Registrar abuse email",
      domain_created_at: "Domain registered",
      domain_age_days: "Domain age (days)",
      domain_expires_at: "Domain expires",
      nameservers: "Nameservers",
      web_risk_flagged: "Google Web Risk flagged",
      http_status: "HTTP status",
      final_url: "Final URL",
      content_sha256: "Page content SHA-256",
      server: "Server",
    } as Record<string, string>,
    signalLabels: {
      brand_in_domain: "Brand name appears in the domain",
      brand_in_url_path: "Brand name appears in the URL path",
      brand_in_subdomain: "Brand name appears in the subdomain",
      homoglyph_domain: "Domain uses lookalike/homoglyph characters",
      shared_hosting: "Hosted on a free/shared hosting platform",
      typo_domain: "Domain resembles your brand (typo)",
      suspicious_keyword: "Domain contains a suspicious keyword",
      multiple_suspicious_keywords: "Domain contains multiple suspicious keywords",
      high_risk_keyword: "Domain contains a high-risk keyword",
      suspicious_tld: "Domain uses a frequently abused TLD",
      hyphenated_domain: "Domain uses hyphenated brand wording",
      brand_mentioned_on_page: "Page mentions your brand",
      brand_in_title: "Brand appears in the page title",
      login_form: "Page contains a login form or password field",
      payment_form: "Page contains payment/card fields",
      otp_form: "Page asks for an OTP/verification code",
      official_claim: "Page claims to be the official website",
      agent_claim: "Page claims to be an official branch/agent/dealer",
      official_phone_found: "Page shows an official phone number",
      official_address_found: "Page shows an official address",
      favicon_matches_official: "Favicon matches your official website",
      page_cloned_from_official: "Page text is similar to your official website",
      newly_registered_domain: "Domain was registered recently (under 90 days)",
      parked_domain: "Domain appears to be parked or for sale",
      no_mx_record: "Domain has no mail (MX) record",
      redirects_to_official: "Website redirects to your official domain",
      web_risk_flagged: "Google Web Risk flags this URL",
      unexpected_official_subdomain: "Subdomain of your official domain found in Certificate Transparency logs",
    } as Record<string, string>,
    reviewReasons: {
      shadow_mode: "Shadow mode",
      parked_domain: "Parked or for-sale domain",
      redirects_to_official: "Redirects to your official domain",
      lookalike_missing_brand_domain: "No brand evidence in the domain",
      lookalike_score_too_low: "Lookalike score below threshold",
      lookalike_evidence_too_weak: "Lookalike evidence too weak",
      agent_confidence_too_low: "Agent-site confidence below threshold",
      agent_missing_brand_or_claim: "Missing brand mention or agent claim",
      impersonation_confidence_too_low: "Impersonation confidence below threshold",
      impersonation_missing_brand_mention: "Page does not mention your brand",
      impersonation_missing_strong_signal: "No login/payment/official-site signal",
      impersonation_unverified: "Page could not be verified",
      unknown_alert_type: "Unrecognized finding type",
      unverified_typo_domain:
        "Typo lookalike unverified (unreachable, no extra evidence)",
      fetch_limit_reached: "Not fetched: per-scan fetch limit",
      no_risk_signals: "No risk signals",
      official_domain: "Official domain",
      approved_domain: "Approved partner domain",
      matches_official_branch: "Matches an official branch",
      brand_name_mismatch: "Name did not match your brand",
      scan_limit_reached: "Per-scan limit reached",
    } as Record<string, string>,
    reasons: {
      brand_name_match: "Brand name matched",
      unknown_place_id: "Not an official branch",
      phone_not_official: "Phone is not an official number",
      website_not_official: "Website is not an official domain",
      phone_missing: "No phone shown",
      website_missing: "No website shown",
      no_official_phone_to_compare: "No official phone configured to compare",
      no_official_website_to_compare: "No official website configured to compare",
    } as Record<string, string>,
  },
  ar: {
    eyebrow: "حماية النشاط · فحص",
    title: "تفاصيل الفحص",
    back: "العودة إلى حماية النشاط",
    loading: "جارٍ تحميل تفاصيل الفحص…",
    loadFailed: "تعذّر تحميل هذا الفحص.",
    retry: "إعادة المحاولة",
    brand: "النشاط",
    when: "الوقت",
    trigger: "المصدر",
    status: "الحالة",
    keywords: "الاستعلامات المنفذة",
    candidates: "النتائج المفحوصة",
    websiteQueries: "استعلامات المواقع",
    websiteCandidates: "مرشحو المواقع",
    mediaChecked: "الصور المفحوصة",
    mediaBaselined: "الصور المسجّلة كخط أساس (أول مزامنة)",
    mediaFlagged: "الصور المُشار إليها",
    newAlerts: "تنبيهات جديدة",
    sourceManual: "يدوي",
    sourceScheduled: "مجدول",
    sourceMcp: "MCP",
    statusOk: "مكتمل",
    statusFailed: "فشل",
    errorTitle: "خطأ الفحص",
    websiteWarningTitle: "تحذير حماية المواقع",
    mediaWarningTitle: "تحذير حماية الصور",
    alertsTitle: "التنبيهات التي أنشأها هذا الفحص",
    alertsCount: "{n} تنبيه",
    noAlerts: "لم يُنشئ هذا الفحص أي تنبيهات جديدة.",
    noAlertsHint: "لم تُعثر في هذا التشغيل على قوائم أو مواقع مشبوهة جديدة أو تعديلات غير مصرح بها.",
    openBrandProtection: "فتح حماية النشاط",
    fakeListing: "قائمة مزيفة محتملة",
    duplicateListing: "قائمة مكررة",
    reviewAnomaly: "خلل في التقييمات",
    mediaAlert: "صورة مشبوهة",
    tampered: "تعديل غير مصرح به",
    lookalike: "نطاق مشابه",
    impersonation: "موقع انتحال",
    agentSite: "موقع وكيل غير مصرح به",
    unexpectedSubdomain: "نطاق فرعي غير متوقع",
    websiteReviewTitle: "مرشحو مواقع لم يتم التنبيه عنها",
    websiteReviewHint:
      "تم استبعادها بواسطة فحص التقييم الحتمي أو تسجيلها في وضع الظل للمعايرة.",
    websiteReviewReasonShadow: "وضع الظل",
    candidateLogTitle: "جميع المرشحين المفحوصين",
    candidateLogHint:
      "كل قائمة أو موقع فحصه هذا التشغيل مع النتيجة. هذا السجل في لوحة التحكم فقط؛ البريد والتنبيهات تبقى ملخصة.",
    candidateLogLocations: "القوائم",
    candidateLogWebsites: "المواقع",
    candidateLogMedia: "صور المعرض والتقييمات",
    candidateLogFilterAll: "الكل",
    candidateLogFilterAlerts: "التنبيهات",
    candidateLogFilterSuppressed: "المستبعدة",
    candidateLogFilterOk: "سليم / غير مشبوه",
    candidateLogTruncated: "تم حذف بعض الصفوف عند حد الفحص.",
    candidateLogEmpty: "لا توجد نتائج مطابقة لهذا التصفية.",
    candidateLogStatPermutations: "احتمال نطاق",
    candidateLogStatRegistered: "مسجل",
    candidateLogStatSubdomains: "نطاق فرعي رسمي",
    candidateLogStatSearch: "استعلام بحث",
    candidateLogStatCt: "استعلام شفافية",
    candidateLogFetchOk: "تم التحميل",
    candidateLogFetchUnreachable: "غير قابل للوصول",
    candidateLogFetchNotFetched: "لم يُجلب",
    candidateLogFetchNonHtml: "ليس صفحة",
    candidateLogFetchTooLarge: "كبير جداً",
    candidateLogParked: "موقوف",
    alertStatuses: {
      created: "تنبيه جديد",
      already_open: "تنبيه قائم",
      escalated: "تم التصعيد",
    } as Record<string, string>,
    candidateLogHost: "المضيف / المكان",
    candidateLogVerdict: "النتيجة",
    candidateLogType: "النوع",
    candidateLogScore: "الدرجة",
    candidateLogReason: "السبب",
    candidateLogFetch: "الجلب",
    candidateLogSources: "المصادر",
    mediaSource: "المصدر",
    mediaSourceGallery: "صورة من المعرض/الملف",
    mediaSourceReview: "صورة تقييم",
    mediaEvidence: "أدلة الصورة",
    mediaCategories: "ما يبدو أنه في الصورة",
    mediaConfidence: "درجة الثقة في التصنيف",
    mediaFingerprint: "بصمة الصورة SHA-256",
    previewWithheld: "تم حجب المعاينة: تصنيف حساس",
    mediaCategoryLabels: {
      spam_contact: "بيانات تواصل / رسائل مزعجة",
      scam_fraud: "احتيال أو نصب أو رسائل مزعجة",
      impersonation: "انتحال هوية العلامة",
      abusive_hate: "محتوى مسيء أو خطاب كراهية",
      nsfw: "عُري أو محتوى جنسي",
      illegal_goods: "سلع أو محتوى غير قانوني",
    } as Record<string, string>,
    verdicts: {
      alert: "تنبيه",
      shadow: "وضع الظل",
      suppressed: "مستبعد",
      official: "رسمي",
      approved_partner: "شريك معتمد",
      not_brand: "ليس علامتك",
      not_suspicious: "غير مشبوه",
      skipped: "تم التخطي (الحد)",
      baseline: "خط أساس",
      pending: "قيد الانتظار",
      clean: "سليم",
      failed: "فشل",
    } as Record<string, string>,
    severity: "الخطورة",
    placeId: "معرّف المكان",
    sourceKeyword: "كلمة البحث",
    domain: "النطاق",
    websiteUrl: "رابط الموقع",
    openWebsite: "فتح الموقع",
    reportSafeBrowsing: "الإبلاغ إلى Google Safe Browsing",
    websiteEvidence: "أدلة الموقع",
    expectedWebsites: "المواقع الرسمية/المعتمدة",
    firstSeen: "أول ظهور",
    lastSeen: "آخر ظهور",
    detectedTitle: "تفاصيل القائمة المشبوهة",
    expectedTitle: "تفاصيل الملف الرسمي",
    changesTitle: "الحقول المتغيرة",
    googleMaps: "فتح في Google Maps",
    googleReport: "فتح نموذج بلاغ Google",
    reportGuide: "دليل الإبلاغ",
    worldwide: "جميع أنحاء العالم",
    noDetails: "لا توجد تفاصيل إضافية مسجلة.",
    statusOpen: "مفتوح",
    statusReported: "تم الإبلاغ",
    statusResolved: "تم الحل",
    statusIgnored: "متجاهل",
    labels: {
      name: "الاسم",
      phone: "الهاتف",
      website: "الموقع",
      address: "العنوان",
      matched_alias: "الاسم البديل المطابق",
      search_keyword: "كلمة البحث",
      search_country: "دولة البحث",
      confidence: "درجة الثقة",
      reasons: "سبب الإشارة",
      nearest_official_meters: "أقرب فرع رسمي (متر)",
      latitude: "خط العرض",
      longitude: "خط الطول",
      official_names: "الأسماء الرسمية",
      official_phones: "الهواتف الرسمية",
      official_websites: "المواقع الرسمية",
      official_place_ids: "معرّفات الأماكن الرسمية",
      domain: "النطاق",
      host: "المضيف",
      url: "رابط الموقع",
      title: "عنوان الصفحة",
      description: "وصف الصفحة",
      signals: "سبب التصنيف",
      score: "درجة الخطورة",
      fetch_status: "حالة جلب الصفحة",
      page_excerpt: "مقتطف الصفحة",
      forms: "النماذج الموجودة",
      has_login_form: "وُجد نموذج دخول",
      has_payment_form: "وُجد نموذج دفع",
      claims_official: "تدّعي أنها رسمية",
      claims_agent: "تدّعي أنها وكيل/فرع",
      brand_mentioned: "العلامة مذكورة في الصفحة",
      official_phone_found: "وُجد هاتف رسمي",
      official_address_found: "وُجد عنوان رسمي",
      discovery: "مصادر الاكتشاف",
      search_query: "استعلام البحث",
      official_domains: "النطاقات الرسمية",
      approved_domains: "نطاقات الشركاء المعتمدة",
      registrar: "المسجّل",
      abuse_email: "بريد الإساءة لدى المسجّل",
      domain_created_at: "تاريخ تسجيل النطاق",
      domain_age_days: "عمر النطاق (أيام)",
      domain_expires_at: "انتهاء النطاق",
      nameservers: "خوادم الأسماء",
      web_risk_flagged: "مُشار إليه من Google Web Risk",
      http_status: "رمز HTTP",
      final_url: "الرابط النهائي",
      content_sha256: "بصمة محتوى الصفحة SHA-256",
      server: "الخادم",
    } as Record<string, string>,
    signalLabels: {
      brand_in_domain: "اسم العلامة يظهر في النطاق",
      brand_in_url_path: "اسم العلامة يظهر في مسار الرابط",
      brand_in_subdomain: "اسم العلامة يظهر في النطاق الفرعي",
      homoglyph_domain: "النطاق يستخدم حروفاً متشابهة (homoglyph)",
      shared_hosting: "مستضاف على منصة استضافة مجانية/مشتركة",
      typo_domain: "النطاق يشبه علامتك (خطأ إملائي)",
      suspicious_keyword: "النطاق يحتوي كلمة مشبوهة",
      multiple_suspicious_keywords: "النطاق يحتوي عدة كلمات مشبوهة",
      high_risk_keyword: "النطاق يحتوي كلمة عالية الخطورة",
      suspicious_tld: "النطاق يستخدم امتداداً كثير الإساءة",
      hyphenated_domain: "النطاق يستخدم صياغة العلامة بشرطة",
      brand_mentioned_on_page: "الصفحة تذكر علامتك",
      brand_in_title: "العلامة تظهر في عنوان الصفحة",
      login_form: "الصفحة تحتوي نموذج دخول أو حقل كلمة مرور",
      payment_form: "الصفحة تحتوي حقول دفع/بطاقة",
      otp_form: "الصفحة تطلب رمز تحقق (OTP)",
      official_claim: "الصفحة تدّعي أنها الموقع الرسمي",
      agent_claim: "الصفحة تدّعي أنها فرع/وكيل/موزع رسمي",
      official_phone_found: "الصفحة تعرض هاتفاً رسمياً",
      official_address_found: "الصفحة تعرض عنواناً رسمياً",
      favicon_matches_official: "أيقونة الموقع تطابق موقعك الرسمي",
      page_cloned_from_official: "نص الصفحة مشابه لموقعك الرسمي",
      newly_registered_domain: "النطاق مسجّل حديثاً (أقل من 90 يوماً)",
      parked_domain: "النطاق يبدو موقوفاً أو معروضاً للبيع",
      no_mx_record: "لا يوجد سجل بريد (MX) للنطاق",
      redirects_to_official: "الموقع يعيد التوجيه إلى نطاقك الرسمي",
      web_risk_flagged: "Google Web Risk يشير إلى أن الرابط خطر",
      unexpected_official_subdomain: "نطاق فرعي على نطاقك الرسمي وُجد في سجلات الشفافية",
    } as Record<string, string>,
    reviewReasons: {
      shadow_mode: "وضع الظل",
      parked_domain: "نطاق موقوف أو معروض للبيع",
      redirects_to_official: "يعيد التوجيه إلى موقعك الرسمي",
      lookalike_missing_brand_domain: "لا يوجد دليل على العلامة في النطاق",
      lookalike_score_too_low: "درجة التشابه أقل من الحد المطلوب",
      lookalike_evidence_too_weak: "أدلة التشابه ضعيفة",
      agent_confidence_too_low: "ثقة موقع الوكيل أقل من الحد",
      agent_missing_brand_or_claim: "لا توجد إشارة للعلامة أو ادعاء وكالة",
      impersonation_confidence_too_low: "ثقة الانتحال أقل من الحد",
      impersonation_missing_brand_mention: "الصفحة لا تذكر علامتك",
      impersonation_missing_strong_signal: "لا يوجد نموذج دخول/دفع أو ادعاء رسمي",
      impersonation_unverified: "تعذّر التحقق من الصفحة",
      unknown_alert_type: "نوع تنبيه غير معروف",
      unverified_typo_domain: "تشابه إملائي غير مؤكد (غير قابل للوصول، دون أدلة إضافية)",
      fetch_limit_reached: "لم تُجلب: بلغ التشغيل حد الجلب",
      no_risk_signals: "لا توجد إشارات خطر",
      official_domain: "نطاق رسمي",
      approved_domain: "نطاق شريك معتمد",
      matches_official_branch: "يطابق فرعاً رسمياً",
      brand_name_mismatch: "الاسم لا يطابق علامتك",
      scan_limit_reached: "بلغ التشغيل الحد الأقصى",
    } as Record<string, string>,
    reasons: {
      brand_name_match: "تطابق اسم العلامة",
      unknown_place_id: "ليس فرعاً رسمياً",
      phone_not_official: "الهاتف ليس رقماً رسمياً",
      website_not_official: "الموقع ليس نطاقاً رسمياً",
      phone_missing: "لا يوجد هاتف ظاهر",
      website_missing: "لا يوجد موقع ظاهر",
      no_official_phone_to_compare: "لا يوجد هاتف رسمي للمقارنة",
      no_official_website_to_compare: "لا يوجد موقع رسمي للمقارنة",
    } as Record<string, string>,
  },
} as const;

type Copy = {
  [K in keyof (typeof COPY)["en"]]: K extends
    | "labels"
    | "reasons"
    | "signalLabels"
    | "reviewReasons"
    | "verdicts"
    | "alertStatuses"
    | "mediaCategoryLabels"
    ? Record<string, string>
    : string;
};

function formatWhen(value: string | null, locale: string): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function statusKey(value: string): keyof Pick<
  Copy,
  "statusOpen" | "statusReported" | "statusResolved" | "statusIgnored"
> {
  switch (value.toUpperCase()) {
    case "REPORTED":
      return "statusReported";
    case "RESOLVED":
      return "statusResolved";
    case "IGNORED":
      return "statusIgnored";
    default:
      return "statusOpen";
  }
}

function labelForKey(key: string, copy: Copy): string {
  return copy.labels[key] || key.replace(/_/g, " ");
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) {
    return value.length ? value.map((item) => String(item)).join(" · ") : "—";
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function hasValue(value: unknown): boolean {
  if (value === null || value === undefined || value === "") return false;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value as object).length > 0;
  return true;
}

function DetailBlock({
  title,
  data,
  copy,
}: {
  title: string;
  data: Record<string, unknown>;
  copy: Copy;
}) {
  const entries = Object.entries(data).filter(
    ([key, value]) =>
      key !== "changes" &&
      key !== "signal_labels" &&
      key !== "rules" &&
      key !== "evidence" &&
      value !== false &&
      hasValue(value),
  );
  return (
    <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
      <h4 className="text-[11.5px] font-bold text-[var(--ui-text)]">{title}</h4>
      {entries.length === 0 ? (
        <p className="mt-1.5 text-[11px] text-[var(--ui-ink-2)]">{copy.noDetails}</p>
      ) : (
        <dl className="mt-2 grid gap-1.5 text-[11px]">
          {entries.map(([key, value]) => (
            <div key={key} className="flex gap-2">
              <dt className="w-[120px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                {labelForKey(key, copy)}
              </dt>
              <dd className="min-w-0 break-words text-[var(--ui-text)]">
                {(key === "reasons" || key === "signals") && Array.isArray(value) ? (
                  <span className="flex flex-wrap gap-1">
                    {value.map((item) => (
                      <span
                        key={String(item)}
                        className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-800"
                      >
                        {key === "signals"
                          ? copy.signalLabels[String(item)] || String(item)
                          : copy.reasons[String(item)] || String(item)}
                      </span>
                    ))}
                  </span>
                ) : key === "search_country" &&
                  String(value) === "worldwide" ? (
                  copy.worldwide
                ) : (key === "url" || key === "website_url") &&
                  typeof value === "string" &&
                  /^https?:\/\//.test(value) ? (
                  <a
                    href={value}
                    target="_blank"
                    rel="noreferrer"
                    className="text-deep-violet hover:underline"
                  >
                    {value}
                  </a>
                ) : (
                  formatValue(value)
                )}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

type CandidateFilter = "all" | "alerts" | "suppressed" | "ok";

function candidateMatchesFilter(row: CandidateRow, filter: CandidateFilter): boolean {
  const verdict = String(row.verdict || "");
  if (filter === "all") return true;
  if (filter === "alerts") return verdict === "alert" || verdict === "shadow";
  if (filter === "suppressed") return verdict === "suppressed";
  return [
    "official",
    "approved_partner",
    "not_brand",
    "not_suspicious",
    "skipped",
    "clean",
    "baseline",
  ].includes(verdict);
}

function verdictChipClass(verdict: string): string {
  if (verdict === "alert") return "bg-red-600 text-white";
  if (verdict === "shadow") return "bg-amber-500 text-white";
  if (verdict === "suppressed") return "bg-amber-100 text-amber-900";
  if (verdict === "failed") return "bg-red-100 text-red-800";
  if (verdict === "pending") return "bg-amber-100 text-amber-900";
  if (verdict === "clean") return "bg-emerald-100 text-emerald-900";
  if (verdict === "baseline") return "bg-violet-100 text-violet-900";
  if (verdict === "official" || verdict === "approved_partner") {
    return "bg-violet-100 text-violet-900";
  }
  return "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]";
}

const VERDICT_RANK: Record<string, number> = {
  alert: 0,
  shadow: 1,
  failed: 2,
  pending: 3,
  suppressed: 4,
  clean: 5,
  baseline: 6,
  not_suspicious: 7,
  official: 8,
  approved_partner: 9,
  not_brand: 10,
  skipped: 11,
};

function sortCandidateRows(rows: CandidateRow[]): CandidateRow[] {
  return [...rows].sort(
    (a, b) =>
      (VERDICT_RANK[String(a.verdict)] ?? 9) -
        (VERDICT_RANK[String(b.verdict)] ?? 9) ||
      Number(b.score ?? 0) - Number(a.score ?? 0),
  );
}

function fetchChipClass(status?: string | null): string {
  if (status === "ok") return "bg-emerald-100 text-emerald-900";
  if (status === "unreachable") return "bg-red-100 text-red-800";
  if (status === "not_fetched") {
    return "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]";
  }
  return "bg-amber-100 text-amber-900";
}

function fetchLabel(status: string | null | undefined, copy: Copy): string {
  switch (status) {
    case "ok":
      return copy.candidateLogFetchOk;
    case "unreachable":
      return copy.candidateLogFetchUnreachable;
    case "not_fetched":
      return copy.candidateLogFetchNotFetched;
    case "non_html":
      return copy.candidateLogFetchNonHtml;
    case "too_large":
      return copy.candidateLogFetchTooLarge;
    default:
      return status || "—";
  }
}

function CandidateLogSection({
  log,
  copy,
}: {
  log: CandidateLog;
  copy: Copy;
}) {
  const [filter, setFilter] = useState<CandidateFilter>("all");
  const locationsAll = log.locations ?? [];
  const websitesAll = (log.websites ?? []).filter(
    (row) => row.verdict !== "summary",
  );
  const mediaAll = (log.media ?? []).filter((row) => row.kind === "media");
  const summary =
    (log.websites ?? []).find((row) => row.verdict === "summary") ?? null;
  const mediaSourceLabel = (source?: string | null) =>
    source === "review" ? copy.mediaSourceReview : copy.mediaSourceGallery;
  if (!locationsAll.length && !websitesAll.length && !mediaAll.length) return null;
  const locations = sortCandidateRows(
    locationsAll.filter((row) => candidateMatchesFilter(row, filter)),
  );
  const websites = sortCandidateRows(
    websitesAll.filter((row) => candidateMatchesFilter(row, filter)),
  );
  const media = sortCandidateRows(
    mediaAll.filter((row) => candidateMatchesFilter(row, filter)),
  );
  const allRows = [...locationsAll, ...websitesAll, ...mediaAll];
  const countFor = (value: CandidateFilter) =>
    allRows.filter((row) => candidateMatchesFilter(row, value)).length;
  const filters: Array<[CandidateFilter, string]> = [
    ["all", copy.candidateLogFilterAll],
    ["alerts", copy.candidateLogFilterAlerts],
    ["suppressed", copy.candidateLogFilterSuppressed],
    ["ok", copy.candidateLogFilterOk],
  ];
  const verdictLabel = (verdict?: string) =>
    (verdict && copy.verdicts[verdict]) || verdict || "—";
  const reasonLabel = (reason?: string | null) =>
    (reason && copy.reviewReasons[reason]) || reason || "—";
  return (
    <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h2 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-text)]">
          {copy.candidateLogTitle}
        </h2>
        <span className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
          {locationsAll.length + websitesAll.length + mediaAll.length}
        </span>
      </div>
      <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
        {copy.candidateLogHint}
      </p>
      {summary && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {(
            [
              [summary.permutations_generated, copy.candidateLogStatPermutations],
              [summary.permutations_resolved, copy.candidateLogStatRegistered],
              [summary.official_subdomains_checked, copy.candidateLogStatSubdomains],
              [summary.search_queries, copy.candidateLogStatSearch],
              [summary.ct_queries, copy.candidateLogStatCt],
            ] as Array<[number | undefined, string]>
          ).map(([value, label]) => (
            <span
              key={label}
              className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-semibold text-[var(--ui-ink-2)]"
            >
              {Number(value ?? 0)} {label}
            </span>
          ))}
        </div>
      )}
      <div className="mt-3 flex flex-wrap gap-1.5">
        {filters.map(([value, label]) => (
          <button
            key={value}
            type="button"
            onClick={() => setFilter(value)}
            aria-pressed={filter === value}
            className={`h-7 rounded-full px-2.5 text-[10.5px] font-bold transition ${
              filter === value
                ? "bg-deep-violet text-white"
                : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
            }`}
          >
            {label}
            <span className="ms-1 opacity-70">{countFor(value)}</span>
          </button>
        ))}
      </div>

      {locations.length > 0 && (
        <div className="mt-3">
          <h3 className="text-[11.5px] font-bold text-[var(--ui-text)]">
            {copy.candidateLogLocations}
          </h3>
          <div className="mt-1.5 overflow-x-auto rounded-[8px] border border-[var(--ui-line)]">
            <table className="w-full min-w-[640px] border-collapse text-start text-[11.5px]">
              <thead className="bg-[var(--ui-sunken)]/50">
                <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogHost}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogVerdict}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogType}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogReason}</th>
                </tr>
              </thead>
              <tbody>
                {locations.map((row, index) => (
                  <tr
                    key={`loc-${row.place_id || index}-${row.verdict || ""}`}
                    className="border-b border-[var(--ui-line)]/70 last:border-0"
                  >
                    <td className="break-all px-3 py-2 align-top text-[var(--ui-text)]">
                      <p className="font-semibold">{row.name || row.place_id || "—"}</p>
                      {row.place_id && row.name && (
                        <p className="text-[10px] text-[var(--ui-ink-2)]">{row.place_id}</p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top">
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${verdictChipClass(String(row.verdict || ""))}`}>
                        {verdictLabel(row.verdict)}
                      </span>
                      {row.alert_status && (
                        <p className="mt-1 text-[10px] text-[var(--ui-ink-2)]">
                          {copy.alertStatuses[String(row.alert_status)] ||
                            row.alert_status}
                        </p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      {row.alert_type || "—"}
                      {row.severity ? ` · ${row.severity}` : ""}
                    </td>
                    <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      <p>{reasonLabel(row.reason)}</p>
                      {Array.isArray(row.reasons) && row.reasons.length > 0 && (
                        <p className="mt-0.5">
                          {row.reasons
                            .map((item) => copy.reasons[item] || item)
                            .join(" · ")}
                        </p>
                      )}
                      {Array.isArray(row.changes) && row.changes.length > 0 && (
                        <p className="mt-0.5">{row.changes.join(" · ")}</p>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {websites.length > 0 && (
        <div className="mt-3">
          <h3 className="text-[11.5px] font-bold text-[var(--ui-text)]">
            {copy.candidateLogWebsites}
          </h3>
          <div className="mt-1.5 overflow-x-auto rounded-[8px] border border-[var(--ui-line)]">
            <table className="w-full min-w-[720px] border-collapse text-start text-[11.5px]">
              <thead className="bg-[var(--ui-sunken)]/50">
                <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogHost}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogVerdict}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogScore}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogReason}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogFetch}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogSources}</th>
                </tr>
              </thead>
              <tbody>
                {websites.map((row, index) => (
                  <tr
                    key={`web-${row.host || row.domain || index}-${row.verdict || ""}`}
                    className="border-b border-[var(--ui-line)]/70 last:border-0"
                  >
                    <td className="break-all px-3 py-2 align-top text-[var(--ui-text)]">
                      <p className="font-semibold">{row.host || row.domain || "—"}</p>
                      {row.registrar && (
                        <p className="text-[10px] text-[var(--ui-ink-2)]">{row.registrar}</p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top">
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${verdictChipClass(String(row.verdict || ""))}`}>
                        {verdictLabel(row.verdict)}
                      </span>
                      {row.alert_status && (
                        <p className="mt-1 text-[10px] text-[var(--ui-ink-2)]">
                          {copy.alertStatuses[String(row.alert_status)] ||
                            row.alert_status}
                        </p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top font-semibold text-[var(--ui-text)]">
                      {row.score ?? 0}
                    </td>
                    <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      <p>{reasonLabel(row.reason)}</p>
                      {row.alert_type && (
                        <p className="mt-0.5">{row.alert_type}</p>
                      )}
                      {row.parked && (
                        <span className="mt-1 inline-block rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                          {copy.candidateLogParked}
                        </span>
                      )}
                    </td>
                    <td className="break-all px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${fetchChipClass(row.fetch_status)}`}
                      >
                        {fetchLabel(row.fetch_status, copy)}
                      </span>
                      {row.fetch_fallback_url && (
                        <p className="mt-1 text-[10px]">{row.fetch_fallback_url}</p>
                      )}
                      {row.fetch_error && (
                        <p className="mt-1 text-[10px] text-amber-800">{row.fetch_error}</p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      {(row.sources ?? []).join(" · ") || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {media.length > 0 && (
        <div className="mt-3">
          <h3 className="text-[11.5px] font-bold text-[var(--ui-text)]">
            {copy.candidateLogMedia}
          </h3>
          <div className="mt-1.5 overflow-x-auto rounded-[8px] border border-[var(--ui-line)]">
            <table className="w-full min-w-[760px] border-collapse text-start text-[11.5px]">
              <thead className="bg-[var(--ui-sunken)]/50">
                <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogHost}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogVerdict}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.mediaSource}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.candidateLogReason}</th>
                  <th className="px-3 py-2 text-start font-bold">{copy.mediaFingerprint}</th>
                </tr>
              </thead>
              <tbody>
                {media.map((row, index) => (
                  <tr
                    key={`media-${row.media_name || row.place_id || index}-${row.verdict || ""}`}
                    className="border-b border-[var(--ui-line)]/70 last:border-0"
                  >
                    <td className="break-all px-3 py-2 align-top text-[var(--ui-text)]">
                      <p className="font-semibold">
                        {row.branch || row.place_id || "—"}
                        {row.count ? ` ×${row.count}` : ""}
                      </p>
                      {row.media_name && (
                        <p className="text-[10px] text-[var(--ui-ink-2)]">{row.media_name}</p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top">
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${verdictChipClass(String(row.verdict || ""))}`}>
                        {verdictLabel(row.verdict)}
                      </span>
                      {row.alert_status && (
                        <p className="mt-1 text-[10px] text-[var(--ui-ink-2)]">
                          {copy.alertStatuses[String(row.alert_status)] || row.alert_status}
                        </p>
                      )}
                    </td>
                    <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      {row.source ? mediaSourceLabel(row.source) : "—"}
                      {row.media_kind && row.media_kind !== "image" ? ` · ${row.media_kind}` : ""}
                    </td>
                    <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                      <p>{reasonLabel(row.reason)}</p>
                      {Array.isArray(row.categories) && row.categories.length > 0 && (
                        <p className="mt-0.5">
                          {row.categories
                            .map((item) => copy.mediaCategoryLabels[item] || item)
                            .join(" · ")}
                        </p>
                      )}
                      {typeof row.confidence === "number" && (
                        <p className="mt-0.5">
                          {copy.mediaConfidence}: {Math.round(row.confidence * 100)}%
                        </p>
                      )}
                      {row.error && (
                        <p className="mt-0.5 text-amber-800">{row.error}</p>
                      )}
                    </td>
                    <td className="break-all px-3 py-2 align-top font-sans text-[10px] text-[var(--ui-ink-2)]">
                      {row.content_sha256 ? row.content_sha256.slice(0, 16) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {locations.length === 0 && websites.length === 0 && media.length === 0 && (
        <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] p-3 text-center text-[11.5px] text-[var(--ui-ink-2)]">
          {copy.candidateLogEmpty}
        </p>
      )}
      {(log.truncated?.locations || log.truncated?.websites || log.truncated?.media) && (
        <p className="mt-2 text-[10.5px] text-[var(--ui-ink-2)]">
          {copy.candidateLogTruncated}
        </p>
      )}
    </section>
  );
}

export default function GuardScanDetailPage({
  scanId: scanIdProp,
}: {
  /** Set when rendered inside Protection → Scanning & monitoring. */
  scanId?: string;
} = {}) {
  const params = useParams<{ scanId?: string }>();
  const scanId =
    scanIdProp ||
    (typeof params?.scanId === "string" ? params.scanId : "");
  const { locale } = useI18n();
  const rawCopy = locale === "ar" ? COPY.ar : COPY.en;
  const copy = rawCopy as unknown as Copy;

  const scanQuery = useQuery({
    queryKey: ["guard", "scan", scanId],
    enabled: Boolean(scanId),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/brand/scans/${encodeURIComponent(scanId)}`,
      ) as Promise<ScanDetail>,
  });
  const scan = scanQuery.data;

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
              {copy.eyebrow}
            </p>
            <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[24px]">
              {copy.title}
            </h1>
            {scan && (
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink-2)]">
                {scan.brand_name} · {formatWhen(scan.created_at, locale)}
              </p>
            )}
          </div>
          <Link
            href="/dashboard/guard#brand-protection"
            className="inline-flex h-8 items-center rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-deep-violet hover:bg-[var(--ui-sunken)]"
          >
            ← {copy.back}
          </Link>
        </div>

        {scanQuery.isPending ? (
          <div className="h-40 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-label={copy.loading} />
        ) : scanQuery.isError ? (
          <div className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] text-red-700">
            {copy.loadFailed}{" "}
            <button
              type="button"
              onClick={() => void scanQuery.refetch()}
              className="font-bold underline"
            >
              {copy.retry}
            </button>
          </div>
        ) : !scan ? null : (
          <>
            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.status}
                  </p>
                  <p className="mt-1 text-[12.5px] font-bold text-[var(--ui-text)]">
                    {scan.status === "ok" ? copy.statusOk : copy.statusFailed}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.trigger}
                  </p>
                  <p className="mt-1 text-[12.5px] font-bold text-[var(--ui-text)]">
                    {scan.source === "manual"
                      ? copy.sourceManual
                      : scan.source === "mcp"
                        ? copy.sourceMcp
                        : copy.sourceScheduled}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.when}
                  </p>
                  <p className="mt-1 text-[12px] font-semibold text-[var(--ui-text)]">
                    {formatWhen(scan.created_at, locale)}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.newAlerts}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.alerts_created}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.keywords}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.queries}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.candidates}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.candidates}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.websiteQueries}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.website_queries ?? 0}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.websiteCandidates}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.website_candidates ?? 0}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.mediaChecked}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.media_checked ?? 0}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.mediaBaselined}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.media_baselined ?? 0}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.mediaFlagged}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-text)]">
                    {scan.media_flagged ?? 0}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5 sm:col-span-2">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.brand}
                  </p>
                  <p className="mt-1 text-[12.5px] font-bold text-[var(--ui-text)]">
                    {scan.brand_name}
                  </p>
                </div>
              </div>
              {scan.error && (
                <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] text-red-700">
                  <p className="font-bold">{copy.errorTitle}</p>
                  <p className="mt-0.5 break-words">{scan.error}</p>
                </div>
              )}
              {scan.website_error && (
                <div className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] text-amber-900">
                  <p className="font-bold">{copy.websiteWarningTitle}</p>
                  <p className="mt-0.5 break-words">{scan.website_error}</p>
                </div>
              )}
              {scan.media_error && (
                <div className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] text-amber-900">
                  <p className="font-bold">{copy.mediaWarningTitle}</p>
                  <p className="mt-0.5 break-words">{scan.media_error}</p>
                </div>
              )}
            </section>

            {!(scan.candidate_log &&
              ((scan.candidate_log.locations?.length ?? 0) > 0 ||
                (scan.candidate_log.websites?.length ?? 0) > 0)) &&
              (scan.website_review?.length ?? 0) > 0 && (
              <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <h2 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-text)]">
                    {copy.websiteReviewTitle}
                  </h2>
                  <span className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
                    {scan.website_review?.length ?? 0}
                  </span>
                </div>
                <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {copy.websiteReviewHint}
                </p>
                <div className="mt-3 overflow-x-auto rounded-[8px] border border-[var(--ui-line)]">
                  <table className="w-full min-w-[560px] border-collapse text-start text-[11.5px]">
                    <thead className="bg-[var(--ui-sunken)]/50">
                      <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                        <th className="px-3 py-2 text-start font-bold">Host</th>
                        <th className="px-3 py-2 text-start font-bold">Type</th>
                        <th className="px-3 py-2 text-start font-bold">Score</th>
                        <th className="px-3 py-2 text-start font-bold">Reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(scan.website_review ?? []).map((item, index) => (
                        <tr
                          key={`${item.host || item.domain || index}`}
                          className="border-b border-[var(--ui-line)]/70 last:border-0"
                        >
                          <td className="break-all px-3 py-2 align-top text-[var(--ui-text)]">
                            {item.host || item.domain || "—"}
                          </td>
                          <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                            {item.alert_type || "—"}
                          </td>
                          <td className="px-3 py-2 align-top font-semibold text-[var(--ui-text)]">
                            {item.score ?? 0}
                          </td>
                          <td className="px-3 py-2 align-top text-[var(--ui-ink-2)]">
                            {copy.reviewReasons[String(item.reason || "")] ||
                              item.reason ||
                              "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            {scan.candidate_log && (
              <CandidateLogSection log={scan.candidate_log} copy={copy} />
            )}

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <h2 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-text)]">
                  {copy.alertsTitle}
                </h2>
                <span className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
                  {copy.alertsCount.replace("{n}", String(scan.alerts.length))}
                </span>
              </div>

              {scan.alerts.length === 0 ? (
                <div className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center">
                  <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">
                    {copy.noAlerts}
                  </p>
                  <p className="mt-1 text-[11.5px] text-[var(--ui-ink-2)]">
                    {copy.noAlertsHint}
                  </p>
                </div>
              ) : (
                <ul className="mt-4 space-y-3">
                  {scan.alerts.map((alert) => {
                    const fake = alert.alert_type === "FAKE_LISTING";
                    const duplicate = alert.alert_type === "DUPLICATE_LISTING";
                    const isMedia = alert.alert_type === "SUSPICIOUS_MEDIA";
                    const isWebsite = [
                      "LOOKALIKE_DOMAIN",
                      "WEBSITE_IMPERSONATION",
                      "UNAUTHORIZED_AGENT_SITE",
                      "UNEXPECTED_SUBDOMAIN",
                    ].includes(alert.alert_type);
                    const impersonation =
                      alert.alert_type === "WEBSITE_IMPERSONATION";
                    const typeLabel =
                      alert.alert_type === "FAKE_LISTING"
                        ? copy.fakeListing
                        : alert.alert_type === "DUPLICATE_LISTING"
                          ? copy.duplicateListing
                          : alert.alert_type === "REVIEW_ANOMALY"
                            ? copy.reviewAnomaly
                            : alert.alert_type === "SUSPICIOUS_MEDIA"
                              ? copy.mediaAlert
                              : alert.alert_type === "DATA_TAMPERED"
                                ? copy.tampered
                          : alert.alert_type === "LOOKALIKE_DOMAIN"
                            ? copy.lookalike
                            : alert.alert_type === "WEBSITE_IMPERSONATION"
                              ? copy.impersonation
                              : alert.alert_type === "UNAUTHORIZED_AGENT_SITE"
                                ? copy.agentSite
                                : alert.alert_type === "UNEXPECTED_SUBDOMAIN"
                                  ? copy.unexpectedSubdomain
                                  : alert.alert_type;
                    const detected = alert.detected_value || {};
                    const expected = alert.expected_value || {};
                    const mediaBranchPlaceId =
                      typeof detected.branch_place_id === "string"
                        ? detected.branch_place_id
                        : "";
                    const rawMediaUrl =
                      typeof detected.media_url === "string" ? detected.media_url : null;
                    const mediaUrl =
                      isMedia &&
                      rawMediaUrl &&
                      (rawMediaUrl.startsWith("/media-files/") ||
                        rawMediaUrl.startsWith("https://"))
                        ? resolveMediaUrl(rawMediaUrl)
                        : null;
                    const mediaSource = String(detected.media_source || "");
                    const mediaSourceLabel =
                      mediaSource === "review"
                        ? copy.mediaSourceReview
                        : copy.mediaSourceGallery;
                    const mediaCategories = Array.isArray(detected.categories)
                      ? (detected.categories as unknown[]).map((item) => String(item))
                      : [];
                    const mediaSummary =
                      typeof detected.summary === "string" ? detected.summary : "";
                    const mediaReasons = Array.isArray(detected.reasons)
                      ? (detected.reasons as unknown[]).map((item) => String(item))
                      : [];
                    const mediaConfidence =
                      typeof detected.confidence === "number"
                        ? detected.confidence
                        : null;
                    const mediaSha =
                      typeof detected.content_sha256 === "string"
                        ? detected.content_sha256
                        : "";
                    const previewWithheld = Boolean(detected.preview_withheld);
                    const websiteDomain = String(
                      detected.domain || (alert.place_id || "").replace(/^web:/, ""),
                    );
                    const websiteUrl =
                      (alert.website_url ??
                        (typeof detected.url === "string" ? detected.url : null)) &&
                      /^https?:\/\//.test(
                        alert.website_url ??
                          (typeof detected.url === "string" ? detected.url : ""),
                      )
                        ? (alert.website_url ??
                          (typeof detected.url === "string" ? detected.url : null))
                        : null;
                    const changes = Array.isArray(detected.changes)
                      ? (detected.changes as {
                          field?: string;
                          label?: string;
                          old?: unknown;
                          new?: unknown;
                        }[])
                      : [];
                    const maps = isWebsite
                      ? null
                      : mapsPlaceUrl(isMedia ? mediaBranchPlaceId : alert.place_id) ||
                        (alert.google_maps_uri &&
                        /^https?:\/\//.test(alert.google_maps_uri)
                          ? alert.google_maps_uri
                          : null);
                    const report =
                      alert.report_url && /^https?:\/\//.test(alert.report_url)
                        ? alert.report_url
                        : null;
                    return (
                      <li
                        key={alert.id}
                        style={{
                          borderInlineStartColor:
                            fake || impersonation || isMedia ? "#B42318" : "#d97706",
                        }}
                        className="rounded-[8px] border border-s-4 border-[var(--ui-line)] bg-[var(--ui-surface)] p-4"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                  fake || impersonation || isMedia
                                    ? "bg-red-600 text-white"
                                    : "bg-amber-600 text-white"
                                }`}
                              >
                                {typeLabel}
                              </span>
                              <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                                {copy[statusKey(alert.status)]}
                              </span>
                              <span className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                                {copy.severity}: {alert.severity}
                              </span>
                            </div>
                            <p className="mt-2 text-[13.5px] font-bold text-[var(--ui-text)]">
                              {alert.listing_name ||
                                (isWebsite ? websiteDomain : alert.place_id)}
                            </p>
                            {isWebsite ? (
                              <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">
                                {websiteDomain}
                              </p>
                            ) : (
                              alert.address && (
                                <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">
                                  {alert.address}
                                </p>
                              )
                            )}
                            <p className="mt-1 break-all text-[10.5px] text-[var(--ui-ink-2)]">
                              {isMedia
                                ? `${copy.placeId}: ${
                                    mediaBranchPlaceId || alert.listing_name || "—"
                                  } · ${mediaSourceLabel}`
                                : isWebsite
                                  ? `${copy.domain}: ${websiteDomain}`
                                  : `${copy.placeId}: ${alert.place_id}`}
                              {alert.source_keyword
                                ? ` · ${copy.sourceKeyword}: ${alert.source_keyword}`
                                : ""}
                            </p>
                          </div>
                          <div className="shrink-0 text-end text-[10.5px] text-[var(--ui-ink-2)]">
                            <p>
                              {copy.firstSeen}: {formatWhen(alert.first_seen_at, locale)}
                            </p>
                            <p>
                              {copy.lastSeen}: {formatWhen(alert.last_seen_at, locale)}
                            </p>
                          </div>
                        </div>

                        {isMedia && (
                          <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px]">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                              <p className="font-bold text-[var(--ui-text)]">
                                {copy.mediaEvidence}
                              </p>
                              <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                                {mediaSourceLabel}
                              </span>
                            </div>
                            <div className="mt-2 grid gap-3 sm:grid-cols-[minmax(0,160px)_minmax(0,1fr)]">
                              {mediaUrl && (
                                <img
                                  src={mediaUrl}
                                  alt={copy.mediaEvidence}
                                  className="max-h-40 w-full rounded-[6px] border border-[var(--ui-line)] object-contain"
                                />
                              )}
                              <div className="min-w-0">
                                {previewWithheld && (
                                  <p className="mb-1 text-[10.5px] font-semibold text-amber-800">
                                    {copy.previewWithheld}
                                  </p>
                                )}
                                <p className="text-[10px] font-bold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                                  {copy.mediaCategories}
                                </p>
                                <div className="mt-1 flex flex-wrap gap-1">
                                  {mediaCategories.length > 0 ? (
                                    mediaCategories.map((category) => (
                                      <span
                                        key={category}
                                        className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-800"
                                      >
                                        {copy.mediaCategoryLabels[category] || category}
                                      </span>
                                    ))
                                  ) : (
                                    <span className="text-[var(--ui-ink-2)]">—</span>
                                  )}
                                </div>
                                {mediaSummary && (
                                  <p className="mt-2 leading-relaxed text-[var(--ui-text)]">
                                    {mediaSummary}
                                  </p>
                                )}
                                {mediaReasons.length > 0 && (
                                  <ul className="mt-1.5 list-disc space-y-0.5 ps-4 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                                    {mediaReasons.slice(0, 4).map((item, idx) => (
                                      <li key={`${alert.id}-media-${idx}`}>{item}</li>
                                    ))}
                                  </ul>
                                )}
                                <dl className="mt-2 grid gap-1.5 sm:grid-cols-2">
                                  {mediaConfidence !== null && (
                                    <div>
                                      <dt className="font-bold text-[var(--ui-text)]">
                                        {copy.mediaConfidence}
                                      </dt>
                                      <dd className="text-[var(--ui-ink-2)]">
                                        {Math.round(mediaConfidence * 100)}%
                                      </dd>
                                    </div>
                                  )}
                                  {mediaSha && (
                                    <div className="min-w-0">
                                      <dt className="font-bold text-[var(--ui-text)]">
                                        {copy.mediaFingerprint}
                                      </dt>
                                      <dd className="break-all font-sans text-[10px] text-[var(--ui-ink-2)]">
                                        {mediaSha}
                                      </dd>
                                    </div>
                                  )}
                                </dl>
                              </div>
                            </div>
                          </div>
                        )}

                        {!isMedia && !fake && !isWebsite && changes.length > 0 && (
                          <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
                            <h4 className="text-[11.5px] font-bold text-[var(--ui-text)]">
                              {copy.changesTitle}
                            </h4>
                            <ul className="mt-2 space-y-1.5 text-[11.5px]">
                              {changes.map((item, idx) => (
                                <li key={`${alert.id}-${idx}`} className="text-[var(--ui-text)]">
                                  <strong>{item.label || item.field}:</strong>{" "}
                                  <span className="text-red-700 line-through">
                                    {String(item.old ?? "—")}
                                  </span>{" "}
                                  → <span className="font-semibold">{String(item.new ?? "—")}</span>
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}

                        <div className="mt-3 grid gap-3 lg:grid-cols-2">
                          <DetailBlock
                            title={
                              fake
                                ? copy.detectedTitle
                                : isWebsite
                                  ? copy.websiteEvidence
                                  : isMedia
                                    ? copy.mediaEvidence
                                    : copy.changesTitle + " · " + copy.detectedTitle
                            }
                            data={
                              fake
                                ? detected
                                : isWebsite
                                  ? detected
                                  : isMedia
                                    ? { ...detected, media_url: undefined }
                                    : { ...detected, changes: undefined }
                            }
                            copy={copy}
                          />
                          <DetailBlock
                            title={isWebsite ? copy.expectedWebsites : copy.expectedTitle}
                            data={expected}
                            copy={copy}
                          />
                        </div>

                        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-3 text-[11.5px]">
                          {isWebsite ? (
                            <>
                              <Link
                                href={`/dashboard/guard/alerts/${encodeURIComponent(alert.id)}/report-guide`}
                                className="inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)]"
                              >
                                {copy.reportGuide}
                              </Link>
                              {websiteUrl && (
                                <a
                                  href={websiteUrl}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)]"
                                >
                                  {copy.openWebsite}
                                </a>
                              )}
                              {report && (
                                <a
                                  href={report}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90"
                                >
                                  {copy.reportSafeBrowsing}
                                </a>
                              )}
                            </>
                          ) : (
                            <>
                              <Link
                                href={`/dashboard/guard/alerts/${encodeURIComponent(alert.id)}/report-guide`}
                                className="inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)]"
                              >
                                {copy.reportGuide}
                              </Link>
                              {maps && (
                                <a
                                  href={maps}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)]"
                                >
                                  {copy.googleMaps}
                                </a>
                              )}
                              {report && !duplicate && (
                                <a
                                  href={report}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90"
                                >
                                  {copy.googleReport}
                                </a>
                              )}
                            </>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>

            <Link
              href="/dashboard/guard#brand-protection"
              className="inline-flex h-8 items-center rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-deep-violet hover:bg-[var(--ui-sunken)]"
            >
              ← {copy.openBrandProtection}
            </Link>
          </>
        )}
      </div>
    </div>
  );
}
