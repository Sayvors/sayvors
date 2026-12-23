"use client";

import { type ReactNode, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { GUARD_COUNTRY_CODES, guardCountryLabel } from "@/lib/guard-countries";
import { mapsPlaceUrl } from "@/lib/google-links";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardBrand {
  id: string;
  name: string;
  region_code: string;
  center_lat: number | null;
  center_lng: number | null;
  radius_meters: number;
  official_domains: string[];
  region_codes?: string[];
  alert_email: string | null;
  scan_enabled: boolean;
  scan_interval_hours: number;
  last_scan_at: string | null;
  next_scan_at: string | null;
  last_scan_error: string | null;
  consecutive_failures: number;
  places_configured: boolean;
  free_fallback_enabled?: boolean;
}

interface BrandKeyword {
  id: string;
  keyword: string;
  language: string | null;
  enabled: boolean;
  created_at: string;
}

interface WhitelistLocation {
  id: string;
  place_id: string;
  channel_id: string | null;
  official_name: string | null;
  official_phone: string | null;
  official_website: string | null;
  address: string | null;
  source: string;
  is_active: boolean;
  removable: boolean;
}

interface BrandScanAlert {
  id?: string | null;
  type?: string | null;
  place_id?: string | null;
  name?: string | null;
}

interface BrandScan {
  id: string;
  source: string;
  status: string;
  queries: number;
  candidates: number;
  alerts_created: number;
  alerts: BrandScanAlert[];
  error: string | null;
  created_at: string;
}

interface AlertRow {
  id: string;
  alert_type: "FAKE_LISTING" | "DATA_TAMPERED" | string;
  status: "OPEN" | "REPORTED" | "RESOLVED" | "IGNORED" | string;
  place_id: string;
  channel_id: string | null;
  guard_change_id: string | null;
  listing_name: string | null;
  address: string | null;
  google_maps_uri: string | null;
  report_url: string;
  detected_value: Record<string, unknown>;
  expected_value: Record<string, unknown>;
  severity: string;
  confidence: number | null;
  source_keyword: string | null;
  first_seen_at: string;
  last_seen_at: string;
  reported_at: string | null;
  resolved_at: string | null;
  notes: string | null;
}

interface BrandOverview {
  brand: GuardBrand;
  keywords: BrandKeyword[];
  whitelist: WhitelistLocation[];
  scans: BrandScan[];
  alerts_summary: {
    total: number;
    open: number;
    open_fake: number;
    open_tampered: number;
  };
}

interface AlertsResponse {
  items: AlertRow[];
  total: number;
  limit: number;
  offset: number;
}

const PLACE_ID_FINDER_URL =
  "https://developers.google.com/maps/documentation/places/web-service/place-id";

const CARD_CLASS =
  "rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none";
const INNER_CARD_CLASS =
  "rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 p-4";
const PRIMARY_BUTTON =
  "inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 active:translate-y-px disabled:opacity-50";
const SECONDARY_BUTTON =
  "inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-ink)] transition hover:bg-[var(--ui-sunken)] active:translate-y-px disabled:opacity-50";
const FIELD_LABEL =
  "block text-[11px] font-bold tracking-[0.01em] text-[var(--ui-ink)]";
const FIELD_HINT = "mt-1 block text-[10.5px] font-normal leading-relaxed text-[var(--ui-ink-2)]";

const COPY = {
  en: {
    eyebrow: "BRAND PROTECTION",
    title: "Brand protection — fake listings & unauthorized edits",
    sub: "Sayvors watches Google Places for other listings using your brand name and alerts you when an official branch's name, phone or website changes.",
    loading: "Loading brand protection…",
    loadFailed: "Could not load brand protection.",
    retry: "Retry",
    placesOff:
      "Neither Google Places API nor the free Maps fallback is enabled on this deployment. Set GOOGLE_PLACES_API_KEY on the server to enable scans. You can still configure your brand and official branches below.",
    placesOffFallback:
      "Google Places API is not configured on this deployment. Scans will use the free Google Maps estimate fallback — fewer details (no phone/website) and less reliable. Add GOOGLE_PLACES_API_KEY for official Google Places data.",
    fallbackActive:
      "Using the free Google Maps estimate fallback. Add GOOGLE_PLACES_API_KEY for official Google Places results.",
    howTitle: "How brand protection works",
    howSteps: [
      "Set your brand name and search keywords/aliases in Configuration below.",
      "Your official branches are the connected Google locations plus any branch you add manually. Listings using your brand name that are not on this list are treated as suspicious.",
      "Sayvors scans Google Places on your schedule, or manually when you click Scan Google now. Each scan is saved under Scans & results.",
      "Review alerts under Suspicious listings. Report fake listings or unauthorized edits to Google yourself, then mark the alert reported or resolved.",
    ],
    howFootnote:
      "Sayvors never reports on your behalf. You review each alert and decide what to submit to Google.",
    openFake: "Open fake listings",
    openTampered: "Open unauthorized edits",
    branchesTitle: "Official branches under your brand",
    branchesHint:
      "Connected Google locations are added automatically as official branches. Add official branches that are not connected to Sayvors yet so they are protected and never flagged as fake.",
    branchesCountOne: "1 official branch",
    branchesCountMany: "{n} official branches",
    branchesEmpty:
      "No official branches yet. Connect a Google location or add one manually below.",
    connected: "Connected Google branch",
    manual: "Added manually",
    remove: "Remove",
    removeBranchAria: "Remove official branch {name}",
    placeIdShort: "Place ID",
    addBranchTitle: "Add a new official branch",
    addBranchHow:
      "To find the branch's Google Place ID, open Google's Place ID Finder, search the branch name and address, then copy the Place ID that starts with “ChIJ”.",
    placeIdFinder: "Open Google Place ID Finder",
    placeIdLabel: "Google Place ID (required)",
    placeIdPh: "e.g. ChIJ...",
    officialNameLabel: "Official name",
    officialNamePh: "Branch name on Google",
    officialPhoneLabel: "Official phone",
    officialPhonePh: "e.g. +966 5X XXX XXXX",
    officialWebsiteLabel: "Official website",
    officialWebsitePh: "https://example.com",
    addBranch: "Add official branch",
    branchAdded: "Official branch added.",
    branchRemoved: "Official branch removed.",
    configTitle: "Brand profile",
    configHint:
      "Tell Sayvors who your brand is, where alerts go, and how often to scan Google. Your brand name is always searched automatically — extra search names below are optional.",
    settingsTitle: "Brand details",
    brandName: "Brand / business name",
    alertEmail: "Alert email",
    alertEmailHint:
      "New alerts appear in the dashboard and are also queued to this address when email delivery is configured on the server.",
    domains: "Official website domains (comma separated)",
    domainsHint: "Websites on these domains are treated as official.",
    searchCountries: "Search countries",
    searchCountriesHint:
      "Brand protection searches worldwide by default with no area or radius limit. Add specific countries below to limit scans to them — each selected country runs every keyword separately.",
    worldwide: "Worldwide",
    addCountry: "Add country…",
    addCountryAria: "Add a search country",
    removeCountryAria: "Remove {name}",
    scanEstimate:
      "Up to {queries} search queries per scan ({keywords} keyword(s) × {countries}).",
    interval: "Scan every",
    hours: "{n} hours",
    scanEnabled: "Scheduled scanning",
    save: "Save settings",
    saving: "Saving…",
    saved: "Brand settings saved.",
    keywordsTitle: "Extra search names",
    keywordsHint:
      "Your brand name is always searched. Add only other names someone might use on a Google listing: Arabic or English translations, abbreviations, or common misspellings. Each extra name adds one Google Places query per scan.",
    keywordsEmpty: "No extra names yet. Your brand name alone is already searched.",
    alwaysSearched: "Always searched",
    keywordInputAria: "New extra search name or alias",
    keywordPh: "e.g. تمكين HR or Tamkeen",
    addKeyword: "Add name",
    keywordAdded: "Extra search name added.",
    keywordRemoved: "Extra search name removed.",
    scansTitle: "Scans & results",
    scansHint:
      "Each scan searches Google Places with your keywords, compares results with your official branches, and records any new alerts under Suspicious listings below.",
    scanNow: "Scan Google now",
    scanning: "Scanning…",
    scanFailed: "Brand scan failed.",
    scanNotConfigured: "Places API is not configured.",
    scanQueued:
      "Scan finished: {q} keyword(s) searched, {c} candidate(s) checked, {a} new alert(s).",
    lastScan: "Last scan",
    nextScan: "Next scan",
    scanEvery: "Scan schedule",
    notScannedYet: "Not scanned yet",
    never: "Never",
    scheduleOffValue: "Off",
    scheduledOff:
      "Scheduled scanning is off. Turn it on in Brand settings or run a manual scan.",
    scheduleUnavailable:
      "Scanning is unavailable until a Google search provider is configured.",
    scansEmpty: "No scans yet. Run Scan Google now to check Google Places.",
    scanWhen: "When",
    scanSource: "Trigger",
    scanStatus: "Status",
    scanQueries: "Keywords",
    scanCandidates: "Candidates",
    scanNewAlerts: "New alerts",
    scanResult: "Result",
    sourceManual: "Manual",
    sourceScheduled: "Scheduled",
    statusOk: "Completed",
    statusFailed: "Failed",
    scanResultClean: "No new alerts",
    scanResultAlerts: "{n} new alert(s)",
    scanDetails: "Details",
    viewScanDetails: "View details",
    alertsTitle: "Suspicious listings & unauthorized edits",
    alertsHint:
      "Suspected fake listings using your brand name and unauthorized changes to official branches. Report to Google manually; Sayvors never auto-reports.",
    actionsInfoTitle: "Alert actions",
    actionsInfo:
      "Open on Google Maps shows the exact listing. Open Google report form opens Google's form — you submit it yourself. Mark reported records that you reported it; Mark resolved closes it; This is my official branch whitelists the listing and ignores future alerts.",
    tipGoogleMaps: "Opens this exact place on Google Maps in a new tab",
    tipGoogleReport:
      "Opens Google's Business Redressal Complaint Form in a new tab — you submit the report yourself",
    tipMarkReported: "Mark this alert as reported to Google and keep it on record",
    tipMarkResolved: "Mark this alert as handled/resolved",
    tipWhitelist:
      "This listing is actually your official branch — add it to the whitelist and stop future alerts",
    tipViewChanges: "Open this branch in Monitoring & edits to see its change history",
    selectAlertAria: "Select {name}",
    selectAll: "Select all",
    clearSelection: "Clear selection",
    selectedCount: "{n} selected",
    bulkHint: "Select alerts to apply an action to several at once.",
    bulkReported: "{n} alert(s) marked reported.",
    bulkResolved: "{n} alert(s) marked resolved.",
    bulkWhitelisted: "{n} listing(s) whitelisted as official branches.",
    bulkPartial: "{m} skipped (already handled or not eligible).",
    filterType: "Type",
    filterStatus: "Status",
    all: "All",
    open: "Open",
    reported: "Reported",
    resolved: "Resolved",
    ignored: "Ignored",
    noAlerts: "No suspicious listings or unauthorized edits yet.",
    noAlertsFiltered: "No alerts match these filters.",
    fakeListing: "Suspected fake listing",
    tampered: "Unauthorized edit",
    googleMaps: "Open on Google Maps",
    googleReport: "Open Google report form",
    markReported: "Mark reported",
    markResolved: "Mark resolved",
    whitelistAlert: "This is my official branch",
    viewChanges: "View change history",
    detected: "Suspicious listing",
    expected: "Your official profile",
    phone: "Phone",
    website: "Website",
    address: "Address",
    actionFailed: "That action failed.",
  },
  ar: {
    eyebrow: "حماية النشاط",
    title: "حماية النشاط — القوائم المزيفة والتعديلات غير المصرح بها",
    sub: "تراقب سيفورز Google Places بحثاً عن قوائم أخرى تستخدم اسم نشاطك، وتنبّهك إذا تغيّر اسم أو هاتف أو موقع فرع رسمي.",
    loading: "جارٍ تحميل حماية النشاط…",
    loadFailed: "تعذّر تحميل حماية النشاط.",
    retry: "إعادة المحاولة",
    placesOff:
      "واجهة Google Places وبديل Google Maps المجاني غير مفعّلين على هذا النشر. اضبط GOOGLE_PLACES_API_KEY على الخادم لتفعيل المسح. يمكنك ضبط النشاط والفروع الرسمية من الأسفل.",
    placesOffFallback:
      "واجهة Google Places غير مهيأة على هذا النشر. سيستخدم المسح بديل تقدير Google Maps المجاني — تفاصيل أقل (بدون الهاتف/الموقع) وموثوقية أقل. أضف GOOGLE_PLACES_API_KEY للحصول على بيانات Google Places الرسمية.",
    fallbackActive:
      "يُستخدم بديل تقدير Google Maps المجاني حالياً. أضف GOOGLE_PLACES_API_KEY للحصول على نتائج Google Places الرسمية.",
    howTitle: "كيف تعمل حماية النشاط",
    howSteps: [
      "اضبط اسم النشاط وكلمات البحث والأسماء البديلة في الإعدادات بالأسفل.",
      "الفروع الرسمية هي مواقع Google المتصلة بالإضافة إلى أي فرع تضيفه يدوياً. أي قائمة تستخدم اسم نشاطك وليست ضمن هذه القائمة تُعتبر مشبوهة.",
      "تفحص سيفورز Google Places حسب الجدول، أو يدوياً عند الضغط على «افحص Google الآن». يُحفظ كل فحص في «الفحوصات ونتائجها».",
      "راجع التنبيهات في «القوائم المشبوهة». أبلغ Google بنفسك عن القوائم المزيفة أو التعديلات غير المصرح بها ثم حدّد التنبيه كمُبلَغ أو محلول.",
    ],
    howFootnote:
      "سيفورز لا يرسل بلاغات نيابة عنك. أنت تراجع كل تنبيه وتقرر ما ترسله إلى Google.",
    openFake: "قوائم مزيفة مفتوحة",
    openTampered: "تعديلات غير مصرح بها",
    branchesTitle: "الفروع الرسمية تحت نشاطك",
    branchesHint:
      "تُضاف مواقع Google المتصلة تلقائياً كفروع رسمية. أضف الفروع الرسمية غير المتصلة بسيفورز بعد حتى تكون محمية ولا تُصنّف كقوائم مزيفة.",
    branchesCountOne: "فرع رسمي واحد",
    branchesCountMany: "{n} فروع رسمية",
    branchesEmpty:
      "لا توجد فروع رسمية بعد. اربط موقع Google أو أضف فرعاً يدوياً بالأسفل.",
    connected: "فرع Google متصل",
    manual: "مضاف يدوياً",
    remove: "إزالة",
    removeBranchAria: "إزالة الفرع الرسمي {name}",
    placeIdShort: "المعرّف",
    addBranchTitle: "إضافة فرع رسمي جديد",
    addBranchHow:
      "لمعرفة معرّف Google Place ID للفرع: افتح أداة Google Place ID Finder، وابحث باسم الفرع وعنوانه، ثم انسخ المعرّف الذي يبدأ بـ «ChIJ».",
    placeIdFinder: "فتح أداة Google Place ID Finder",
    placeIdLabel: "معرّف Google Place ID (مطلوب)",
    placeIdPh: "مثال: ChIJ...",
    officialNameLabel: "الاسم الرسمي",
    officialNamePh: "اسم الفرع على Google",
    officialPhoneLabel: "الهاتف الرسمي",
    officialPhonePh: "مثال: ‎+966 5X XXX XXXX",
    officialWebsiteLabel: "الموقع الرسمي",
    officialWebsitePh: "https://example.com",
    addBranch: "إضافة فرع رسمي",
    branchAdded: "تمت إضافة الفرع الرسمي.",
    branchRemoved: "تمت إزالة الفرع الرسمي.",
    configTitle: "ملف النشاط التجاري",
    configHint:
      "أخبر سيفورز باسم نشاطك، وأين تُرسل التنبيهات، وكم مرة تفحص Google. يُبحث عن اسم نشاطك تلقائياً دائماً — الأسماء الإضافية بالأسفل اختيارية.",
    settingsTitle: "بيانات النشاط",
    brandName: "اسم النشاط / العلامة",
    alertEmail: "بريد التنبيهات",
    alertEmailHint:
      "تظهر التنبيهات الجديدة في لوحة التحكم وتُضاف أيضاً إلى هذا البريد عند تهيئة إرسال البريد على الخادم.",
    domains: "نطاقات الموقع الرسمي (مفصولة بفاصلة)",
    domainsHint: "تُعتبر المواقع على هذه النطاقات رسمية.",
    searchCountries: "دول البحث",
    searchCountriesHint:
      "تبحث حماية النشاط في جميع أنحاء العالم افتراضياً بدون حد للمساحة أو النطاق. أضف دولاً محددة بالأسفل لتقييد البحث بها — كل دولة مختارة تُشغّل كل كلمة بحث بشكل منفصل.",
    worldwide: "جميع أنحاء العالم",
    addCountry: "إضافة دولة…",
    addCountryAria: "إضافة دولة للبحث",
    removeCountryAria: "إزالة {name}",
    scanEstimate:
      "حتى {queries} استعلام بحث في كل فحص ({keywords} كلمة × {countries}).",
    interval: "المسح كل",
    hours: "{n} ساعة",
    scanEnabled: "المسح المجدول",
    save: "حفظ الإعدادات",
    saving: "جارٍ الحفظ…",
    saved: "تم حفظ إعدادات النشاط.",
    keywordsTitle: "أسماء بحث إضافية",
    keywordsHint:
      "يُبحث عن اسم نشاطك تلقائياً دائماً. أضف فقط أسماء أخرى قد يستخدمها أحدهم في قائمة Google: ترجمة عربية أو إنجليزية، اختصار، أو خطأ شائع. كل اسم إضافي يضيف استعلام Google Places واحداً في كل فحص.",
    keywordsEmpty: "لا توجد أسماء إضافية بعد. اسم نشاطك وحده يُبحث عنه تلقائياً.",
    alwaysSearched: "يُبحث دائماً",
    keywordInputAria: "اسم بحث إضافي أو اسم بديل جديد",
    keywordPh: "مثال: تمكين HR أو Tamkeen",
    addKeyword: "إضافة اسم",
    keywordAdded: "تمت إضافة اسم البحث الإضافي.",
    keywordRemoved: "تمت إزالة اسم البحث الإضافي.",
    scansTitle: "الفحوصات ونتائجها",
    scansHint:
      "يبحث كل فحص في Google Places بكلماتك، ويقارن النتائج بالفروع الرسمية، ويسجّل أي تنبيهات جديدة تحت «القوائم المشبوهة» بالأسفل.",
    scanNow: "افحص Google الآن",
    scanning: "جارٍ الفحص…",
    scanFailed: "فشل فحص النشاط.",
    scanNotConfigured: "واجهة Places غير مهيأة.",
    scanQueued:
      "اكتمل الفحص: {q} كلمة بحث، {c} نتيجة مفحوصة، {a} تنبيه جديد.",
    lastScan: "آخر فحص",
    nextScan: "الفحص القادم",
    scanEvery: "جدول الفحص",
    notScannedYet: "لم يُفحص بعد",
    never: "أبداً",
    scheduleOffValue: "متوقف",
    scheduledOff:
      "المسح المجدول متوقف. فعّله من إعدادات النشاط أو شغّل فحصاً يدوياً.",
    scheduleUnavailable:
      "المسح غير متاح حتى يتم ضبط مزوّد بحث Google.",
    scansEmpty: "لا توجد فحوصات بعد. اضغط «افحص Google الآن» لفحص Google Places.",
    scanWhen: "الوقت",
    scanSource: "المصدر",
    scanStatus: "الحالة",
    scanQueries: "الكلمات",
    scanCandidates: "النتائج",
    scanNewAlerts: "تنبيهات جديدة",
    scanResult: "النتيجة",
    sourceManual: "يدوي",
    sourceScheduled: "مجدول",
    statusOk: "مكتمل",
    statusFailed: "فشل",
    scanResultClean: "لا توجد تنبيهات جديدة",
    scanResultAlerts: "{n} تنبيه جديد",
    scanDetails: "التفاصيل",
    viewScanDetails: "عرض التفاصيل",
    alertsTitle: "القوائم المشبوهة والتعديلات غير المصرح بها",
    alertsHint:
      "قوائم مزيفة محتملة تستخدم اسم نشاطك وتغييرات غير مصرح بها على الفروع الرسمية. أبلغ Google يدوياً؛ سيفورز لا يرسل بلاغات تلقائياً.",
    actionsInfoTitle: "إجراءات التنبيه",
    actionsInfo:
      "«فتح في Google Maps» يعرض القائمة المحددة. «فتح نموذج بلاغ Google» يفتح نموذج Google — أنت ترسل البلاغ بنفسك. «تحديد كمُبلَغ» يسجّل أنك أبلغت عنه؛ «تحديد كمحلول» يغلقه؛ «هذا فرعي الرسمي» يضيفه للقائمة البيضاء ويتجاهل التنبيهات المستقبلية.",
    tipGoogleMaps: "يفتح هذا الموقع تحديداً في Google Maps في تبويب جديد",
    tipGoogleReport:
      "يفتح نموذج شكوى Google Business في تبويب جديد — أنت ترسل البلاغ بنفسك",
    tipMarkReported: "حدّد هذا التنبيه كمُبلَغ إلى Google مع إبقائه في السجل",
    tipMarkResolved: "حدّد هذا التنبيه كمُعالَج/محلول",
    tipWhitelist:
      "هذه القائمة فرعك الرسمي فعلاً — أضفها للقائمة البيضاء لإيقاف التنبيهات المستقبلية",
    tipViewChanges: "افتح هذا الفرع في «المراقبة والتعديلات» لرؤية سجل تغييراته",
    selectAlertAria: "تحديد {name}",
    selectAll: "تحديد الكل",
    clearSelection: "إلغاء التحديد",
    selectedCount: "{n} محدّد",
    bulkHint: "حدّد التنبيهات لتطبيق إجراء على عدة عناصر معاً.",
    bulkReported: "تم تحديد {n} تنبيه كمُبلَغ.",
    bulkResolved: "تم تحديد {n} تنبيه كمحلول.",
    bulkWhitelisted: "تمت إضافة {n} قائمة كفروع رسمية.",
    bulkPartial: "تم تخطي {m} (مُعالَج مسبقاً أو غير مؤهل).",
    filterType: "النوع",
    filterStatus: "الحالة",
    all: "الكل",
    open: "مفتوح",
    reported: "تم الإبلاغ",
    resolved: "تم الحل",
    ignored: "متجاهل",
    noAlerts: "لا توجد قوائم مشبوهة أو تعديلات غير مصرح بها بعد.",
    noAlertsFiltered: "لا توجد تنبيهات تطابق هذه الفلاتر.",
    fakeListing: "قائمة مزيفة محتملة",
    tampered: "تعديل غير مصرح به",
    googleMaps: "فتح في Google Maps",
    googleReport: "فتح نموذج بلاغ Google",
    markReported: "تحديد كمُبلَغ",
    markResolved: "تحديد كمحلول",
    whitelistAlert: "هذا فرعي الرسمي",
    viewChanges: "عرض سجل التغييرات",
    detected: "القائمة المشبوهة",
    expected: "ملفك الرسمي",
    phone: "الهاتف",
    website: "الموقع",
    address: "العنوان",
    actionFailed: "فشل الإجراء.",
  },
} as const;

function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch {
    return null;
  }
}

function formatWhen(value: string | null, never: string, locale: string): string {
  if (!value) return never;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return never;
  return date.toLocaleString(locale === "ar" ? "ar-SA" : "en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function ShieldIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      className="h-5 w-5"
      aria-hidden="true"
    >
      <path
        d="M12 3 5 6v5c0 4.5 2.9 8.4 7 10 4.1-1.6 7-5.5 7-10V6l-7-3Z"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="m9 12 2 2 4-4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function SectionHeader({
  step,
  title,
  description,
  action,
}: {
  step?: string;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-0 items-start gap-3">
        {step && (
          <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet/10 text-[10.5px] font-bold tracking-[0.04em] text-deep-violet">
            {step}
          </span>
        )}
        <div className="min-w-0">
          <h3 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-ink)]">
            {title}
          </h3>
          {description && (
            <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
              {description}
            </p>
          )}
        </div>
      </div>
      {action}
    </div>
  );
}

export default function GuardBrandProtection() {
  const { locale } = useI18n();
  const c = locale === "ar" ? COPY.ar : COPY.en;
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  const [alertEmail, setAlertEmail] = useState<string | null>(null);
  const [domains, setDomains] = useState<string | null>(null);
  const [regionCodes, setRegionCodes] = useState<string[] | null>(null);
  const [intervalHours, setIntervalHours] = useState<number | null>(null);
  const [scanEnabled, setScanEnabled] = useState<boolean | null>(null);
  const [keyword, setKeyword] = useState("");
  const [branchPlaceId, setBranchPlaceId] = useState("");
  const [branchName, setBranchName] = useState("");
  const [branchPhone, setBranchPhone] = useState("");
  const [branchWebsite, setBranchWebsite] = useState("");
  const [alertStatus, setAlertStatus] = useState<string>("OPEN");
  const [alertType, setAlertType] = useState<string>("");
  const [selectedAlertIds, setSelectedAlertIds] = useState<Set<string>>(new Set());

  const brandQuery = useQuery({
    queryKey: ["guard", "brand"],
    queryFn: () => apiFetch("/api/v1/guard/brand") as Promise<BrandOverview>,
  });
  const alertsQuery = useQuery({
    queryKey: ["guard", "brand-alerts", alertStatus, alertType],
    queryFn: () => {
      const params = new URLSearchParams({ limit: "100" });
      if (alertStatus && alertStatus !== "ALL") params.set("status", alertStatus);
      if (alertType) params.set("alert_type", alertType);
      return apiFetch(`/api/v1/guard/alerts?${params.toString()}`) as Promise<AlertsResponse>;
    },
  });

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 6000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    setSelectedAlertIds(new Set());
  }, [alertStatus, alertType]);

  const overview = brandQuery.data;
  const brand = overview?.brand;
  const alerts = alertsQuery.data?.items ?? [];
  const summary = overview?.alerts_summary;
  const fallbackEnabled = brand?.free_fallback_enabled !== false;
  const canScan = Boolean(brand?.places_configured || fallbackEnabled);
  const selectableAlerts = alerts.filter(
    (alert) => alert.status !== "RESOLVED" && alert.status !== "IGNORED",
  );
  const selectedVisible = selectableAlerts.filter((alert) =>
    selectedAlertIds.has(alert.id),
  );
  const selectedCount = selectedVisible.length;
  const selectedOpenCount = selectedVisible.filter((alert) => alert.status === "OPEN").length;
  const selectedFakeCount = selectedVisible.filter(
    (alert) => alert.alert_type === "FAKE_LISTING",
  ).length;
  const allSelected =
    selectableAlerts.length > 0 && selectedCount === selectableAlerts.length;

  const formName = name ?? brand?.name ?? "";
  const formEmail = alertEmail ?? brand?.alert_email ?? "";
  const formDomains = domains ?? (brand?.official_domains ?? []).join(", ");
  const formRegionCodes = regionCodes ?? brand?.region_codes ?? [];
  const formInterval = intervalHours ?? brand?.scan_interval_hours ?? 12;
  const formScanEnabled = scanEnabled ?? brand?.scan_enabled ?? true;
  const countryOptions = useMemo(
    () =>
      GUARD_COUNTRY_CODES.map((code) => ({
        code,
        label: guardCountryLabel(code, locale),
      })).sort((a, b) =>
        a.label.localeCompare(b.label, locale === "ar" ? "ar" : "en"),
      ),
    [locale],
  );

  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ["guard"] });
  };

  const run = async (key: string, action: () => Promise<void>, success?: string) => {
    setBusy(key);
    setError(null);
    setNotice(null);
    try {
      await action();
      if (success) setNotice(success);
      await invalidate();
    } catch (e) {
      setError(e instanceof Error ? e.message : c.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const saveSettings = () =>
    run(
      "brand-save",
      async () => {
        await apiFetch("/api/v1/guard/brand", {
          method: "PUT",
          body: JSON.stringify({
            name: formName.trim(),
            alert_email: formEmail.trim(),
            official_domains: formDomains
              .split(",")
              .map((value) => value.trim())
              .filter(Boolean),
            region_codes: formRegionCodes,
            scan_interval_hours: Number(formInterval),
            scan_enabled: formScanEnabled,
          }),
        });
        setName(null);
        setAlertEmail(null);
        setDomains(null);
        setRegionCodes(null);
        setIntervalHours(null);
        setScanEnabled(null);
      },
      c.saved,
    );

  const scanNow = () =>
    run("brand-scan", async () => {
      const out = (await apiFetch("/api/v1/guard/brand/scan-now", {
        method: "POST",
      })) as {
        configured?: boolean;
        queries?: number;
        candidates?: number;
        alerts_created?: number;
        reason?: string | null;
      };
      if (!out.configured) {
        throw new Error(out.reason || c.scanNotConfigured);
      }
      setNotice(
        c.scanQueued
          .replace("{q}", String(out.queries ?? 0))
          .replace("{c}", String(out.candidates ?? 0))
          .replace("{a}", String(out.alerts_created ?? 0)),
      );
    });

  const addKeyword = () =>
    run(
      "keyword-add",
      async () => {
        const value = keyword.trim();
        if (!value) return;
        await apiFetch("/api/v1/guard/brand/keywords", {
          method: "POST",
          body: JSON.stringify({ keyword: value }),
        });
        setKeyword("");
      },
      c.keywordAdded,
    );

  const removeKeyword = (id: string) =>
    run(
      `keyword-${id}`,
      async () => {
        await apiFetch(`/api/v1/guard/brand/keywords/${encodeURIComponent(id)}`, {
          method: "DELETE",
        });
      },
      c.keywordRemoved,
    );

  const addBranch = () =>
    run(
      "branch-add",
      async () => {
        if (!branchPlaceId.trim()) return;
        await apiFetch("/api/v1/guard/brand/whitelist", {
          method: "POST",
          body: JSON.stringify({
            place_id: branchPlaceId.trim(),
            official_name: branchName.trim() || null,
            official_phone: branchPhone.trim() || null,
            official_website: branchWebsite.trim() || null,
          }),
        });
        setBranchPlaceId("");
        setBranchName("");
        setBranchPhone("");
        setBranchWebsite("");
      },
      c.branchAdded,
    );

  const removeBranch = (id: string) =>
    run(
      `branch-${id}`,
      async () => {
        await apiFetch(`/api/v1/guard/brand/whitelist/${encodeURIComponent(id)}`, {
          method: "DELETE",
        });
      },
      c.branchRemoved,
    );

  const setAlert = (id: string, status: "REPORTED" | "RESOLVED" | "IGNORED") =>
    run(`alert-${id}-${status}`, async () => {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(id)}/status`, {
        method: "POST",
        body: JSON.stringify({ status }),
      });
    });

  const whitelistAlert = (id: string) =>
    run(`alert-${id}-white`, async () => {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(id)}/whitelist`, {
        method: "POST",
      });
    });

  const toggleAlertSelection = (id: string) =>
    setSelectedAlertIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const toggleSelectAll = () =>
    setSelectedAlertIds(
      allSelected ? new Set() : new Set(selectableAlerts.map((alert) => alert.id)),
    );

  const bulkUpdateStatus = (status: "REPORTED" | "RESOLVED") =>
    run(
      `bulk-${status.toLowerCase()}`,
      async () => {
        const ids = selectedVisible.map((alert) => alert.id);
        if (!ids.length) return;
        const out = (await apiFetch("/api/v1/guard/alerts/bulk-status", {
          method: "POST",
          body: JSON.stringify({ alert_ids: ids, status }),
        })) as { updated?: number; skipped?: number };
        setSelectedAlertIds(new Set());
        const base = (status === "REPORTED" ? c.bulkReported : c.bulkResolved).replace(
          "{n}",
          String(out.updated ?? 0),
        );
        const skipped = out.skipped ?? 0;
        setNotice(
          skipped > 0
            ? `${base} ${c.bulkPartial.replace("{m}", String(skipped))}`
            : base,
        );
      },
    );

  const bulkWhitelist = () =>
    run("bulk-whitelist", async () => {
      const ids = selectedVisible.map((alert) => alert.id);
      if (!ids.length) return;
      const out = (await apiFetch("/api/v1/guard/alerts/bulk-whitelist", {
        method: "POST",
        body: JSON.stringify({ alert_ids: ids }),
      })) as { updated?: number; skipped?: number };
      setSelectedAlertIds(new Set());
      const base = c.bulkWhitelisted.replace("{n}", String(out.updated ?? 0));
      const skipped = out.skipped ?? 0;
      setNotice(
        skipped > 0
          ? `${base} ${c.bulkPartial.replace("{m}", String(skipped))}`
          : base,
      );
    });

  const statusLabel = (value: string): string => {
    switch (value.toUpperCase()) {
      case "OPEN":
        return c.open;
      case "REPORTED":
        return c.reported;
      case "RESOLVED":
        return c.resolved;
      case "IGNORED":
        return c.ignored;
      default:
        return value;
    }
  };

  const sourceLabel = (value: string): string =>
    value === "manual" ? c.sourceManual : c.sourceScheduled;

  if (brandQuery.isPending) {
    return (
      <section
        id="brand-protection"
        className={CARD_CLASS}
      >
        <p className="text-[12px] text-[var(--ui-ink-2)]">{c.loading}</p>
      </section>
    );
  }
  if (brandQuery.isError || !brand) {
    return (
      <section
        id="brand-protection"
        className="rounded-[8px] border border-red-200 bg-red-50 p-4 text-[12px] text-red-700"
      >
        {c.loadFailed}{" "}
        <button type="button" onClick={() => void brandQuery.refetch()} className="font-bold underline">
          {c.retry}
        </button>
      </section>
    );
  }

  const keywordRows = overview?.keywords ?? [];
  const whitelistRows = overview?.whitelist ?? [];
  const scans = overview?.scans ?? [];
  const filteredAlerts = (alertStatus && alertStatus !== "OPEN") || Boolean(alertType);
  const branchCountLabel =
    whitelistRows.length === 1
      ? c.branchesCountOne
      : c.branchesCountMany.replace("{n}", String(whitelistRows.length));

  return (
    <section id="brand-protection" aria-label={c.title} className="space-y-4">
      {/* Hero summary */}
      <div className={CARD_CLASS}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3.5">
            <span className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet text-white">
              <ShieldIcon />
            </span>
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
                {c.eyebrow}
              </p>
              <h2 className="mt-0.5 text-[16px] font-bold tracking-tight text-[var(--ui-ink)] sm:text-[18px]">
                {c.title}
              </h2>
              <p className="mt-1 max-w-3xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {c.sub}
              </p>
            </div>
          </div>
          <div className="grid w-full grid-cols-2 gap-2.5 sm:w-auto">
            <div className="min-w-[128px] rounded-[8px] border border-red-200 bg-red-50 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-red-700/85">
                {c.openFake}
              </p>
              <p className="mt-1 text-[22px] font-bold leading-none text-red-700">
                {summary?.open_fake ?? 0}
              </p>
            </div>
            <div className="min-w-[128px] rounded-[8px] border border-amber-200 bg-amber-50 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-amber-800/85">
                {c.openTampered}
              </p>
              <p className="mt-1 text-[22px] font-bold leading-none text-amber-800">
                {summary?.open_tampered ?? 0}
              </p>
            </div>
          </div>
        </div>
      </div>

      {!brand.places_configured && (
        <p className="rounded-[8px] border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-[12px] leading-relaxed text-amber-900">
          {fallbackEnabled ? c.placesOffFallback : c.placesOff}
        </p>
      )}
      {notice && (
        <p
          role="status"
          className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-[12px] font-semibold text-emerald-700"
        >
          {notice}
        </p>
      )}
      {error && (
        <p
          role="alert"
          className="rounded-[8px] border border-red-200 bg-red-50 px-3.5 py-2.5 text-[12px] font-semibold text-red-700"
        >
          {error}
        </p>
      )}

      {/* 01. Official branches */}
      <div className={CARD_CLASS}>
        <SectionHeader
          step="01"
          title={c.branchesTitle}
          description={c.branchesHint}
          action={
            <span className="ui-chip shrink-0 px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
              {branchCountLabel}
            </span>
          }
        />

        {whitelistRows.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center text-[12px] text-[var(--ui-ink-2)]">
            {c.branchesEmpty}
          </p>
        ) : (
          <ul className="mt-4 grid gap-2.5 md:grid-cols-2">
            {whitelistRows.map((row) => {
              const displayName = row.official_name || row.place_id;
              const initial = displayName.trim().charAt(0).toUpperCase() || "B";
              return (
                <li key={row.id} className={INNER_CARD_CLASS}>
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex min-w-0 items-start gap-2.5">
                      <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet/10 text-[12px] font-bold text-deep-violet">
                        {initial}
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-[12.5px] font-bold text-[var(--ui-ink)]">
                          {displayName}
                        </p>
                        <span
                          className={`mt-1 inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            row.source === "google_channel"
                              ? "bg-emerald-500/10 text-emerald-700"
                              : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                          }`}
                        >
                          {row.source === "google_channel" ? c.connected : c.manual}
                        </span>
                      </div>
                    </div>
                    {row.removable && (
                      <button
                        type="button"
                        aria-label={c.removeBranchAria.replace("{name}", displayName)}
                        onClick={() => void removeBranch(row.id)}
                        disabled={busy !== null}
                        className="rounded-[8px] px-2 py-1 text-[10.5px] font-bold text-red-600 transition hover:bg-red-50 disabled:opacity-50"
                      >
                        {c.remove}
                      </button>
                    )}
                  </div>
                  <dl className="mt-3 space-y-1.5 border-t border-[var(--ui-line)] pt-2.5 text-[11px]">
                    <div className="flex gap-2">
                      <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                        {c.placeIdShort}
                      </dt>
                      <dd className="min-w-0 break-all font-mono text-[10.5px] text-[var(--ui-ink)]">
                        {row.place_id}
                      </dd>
                    </div>
                    {row.official_phone && (
                      <div className="flex gap-2">
                        <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                          {c.phone}
                        </dt>
                        <dd className="min-w-0 break-words text-[var(--ui-ink)]">
                          {row.official_phone}
                        </dd>
                      </div>
                    )}
                    {row.official_website && (
                      <div className="flex gap-2">
                        <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                          {c.website}
                        </dt>
                        <dd className="min-w-0 break-all text-[var(--ui-ink)]">
                          {row.official_website}
                        </dd>
                      </div>
                    )}
                    {row.address && (
                      <div className="flex gap-2">
                        <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                          {c.address}
                        </dt>
                        <dd className="min-w-0 break-words text-[var(--ui-ink-2)]">
                          {row.address}
                        </dd>
                      </div>
                    )}
                  </dl>
                </li>
              );
            })}
          </ul>
        )}

        <div className={`mt-4 ${INNER_CARD_CLASS}`}>
          <h4 className="flex items-center gap-2 text-[12.5px] font-bold text-[var(--ui-ink)]">
            <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-deep-violet text-[13px] font-bold leading-none text-white">
              +
            </span>
            {c.addBranchTitle}
          </h4>
          <p className="mt-1.5 max-w-3xl text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
            {c.addBranchHow}{" "}
            <a
              href={PLACE_ID_FINDER_URL}
              target="_blank"
              rel="noreferrer"
              className="font-bold text-deep-violet hover:underline"
            >
              {c.placeIdFinder} ↗
            </a>
          </p>
          <form
            className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
            onSubmit={(e) => {
              e.preventDefault();
              void addBranch();
            }}
          >
            <label className={FIELD_LABEL}>
              {c.placeIdLabel}
              <input
                value={branchPlaceId}
                onChange={(e) => setBranchPlaceId(e.target.value)}
                placeholder={c.placeIdPh}
                className="input-field mt-1 w-full"
                maxLength={255}
                required
              />
            </label>
            <label className={FIELD_LABEL}>
              {c.officialNameLabel}
              <input
                value={branchName}
                onChange={(e) => setBranchName(e.target.value)}
                placeholder={c.officialNamePh}
                className="input-field mt-1 w-full"
                maxLength={255}
              />
            </label>
            <label className={FIELD_LABEL}>
              {c.officialPhoneLabel}
              <input
                value={branchPhone}
                onChange={(e) => setBranchPhone(e.target.value)}
                placeholder={c.officialPhonePh}
                className="input-field mt-1 w-full"
                maxLength={40}
              />
            </label>
            <label className={FIELD_LABEL}>
              {c.officialWebsiteLabel}
              <input
                value={branchWebsite}
                onChange={(e) => setBranchWebsite(e.target.value)}
                placeholder={c.officialWebsitePh}
                className="input-field mt-1 w-full"
                maxLength={500}
              />
            </label>
            <div className="sm:col-span-2 lg:col-span-4">
              <button
                type="submit"
                disabled={busy !== null || !branchPlaceId.trim()}
                className={PRIMARY_BUTTON}
              >
                {c.addBranch}
              </button>
            </div>
          </form>
        </div>
      </div>

      {/* 02. Configuration */}
      <div className={CARD_CLASS}>
        <SectionHeader step="02" title={c.configTitle} description={c.configHint} />
        <div className="mt-4 grid gap-3 lg:grid-cols-5">
          <div className={`${INNER_CARD_CLASS} lg:col-span-3`}>
            <h4 className="text-[12.5px] font-bold text-[var(--ui-ink)]">{c.settingsTitle}</h4>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <label className={FIELD_LABEL}>
                {c.brandName}
                <input
                  value={formName}
                  onChange={(e) => setName(e.target.value)}
                  className="input-field mt-1 w-full"
                  maxLength={160}
                />
              </label>
              <label className={FIELD_LABEL}>
                {c.alertEmail}
                <input
                  type="email"
                  value={formEmail}
                  onChange={(e) => setAlertEmail(e.target.value)}
                  className="input-field mt-1 w-full"
                  maxLength={254}
                />
                <span className={FIELD_HINT}>{c.alertEmailHint}</span>
              </label>
              <label className={`${FIELD_LABEL} sm:col-span-2`}>
                {c.domains}
                <input
                  value={formDomains}
                  onChange={(e) => setDomains(e.target.value)}
                  className="input-field mt-1 w-full"
                  placeholder="example.com, www.example.com"
                />
                <span className={FIELD_HINT}>{c.domainsHint}</span>
              </label>
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 sm:col-span-2">
                <p className="text-[11.5px] font-bold text-[var(--ui-ink)]">
                  {c.searchCountries}
                </p>
                <p className="mt-1 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {c.searchCountriesHint}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setRegionCodes([])}
                    aria-pressed={formRegionCodes.length === 0}
                    className={`rounded-full border px-2.5 py-1 text-[11px] font-bold transition ${
                      formRegionCodes.length === 0
                        ? "border-deep-violet bg-deep-violet text-white"
                        : "border-[var(--ui-line)] bg-[var(--ui-surface)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                    }`}
                  >
                    {c.worldwide}
                  </button>
                  {formRegionCodes.map((code) => (
                    <span
                      key={code}
                      className="inline-flex items-center gap-1.5 rounded-full border border-deep-violet/15 bg-deep-violet/[0.06] px-2.5 py-1 text-[11px] font-semibold text-deep-violet"
                    >
                      {guardCountryLabel(code, locale)}
                      <button
                        type="button"
                        aria-label={c.removeCountryAria.replace(
                          "{name}",
                          guardCountryLabel(code, locale),
                        )}
                        onClick={() =>
                          setRegionCodes(formRegionCodes.filter((item) => item !== code))
                        }
                        className="text-deep-violet/50 transition hover:text-red-600"
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <select
                    value=""
                    aria-label={c.addCountryAria}
                    onChange={(e) => {
                      const code = e.target.value;
                      e.target.value = "";
                      if (!code || formRegionCodes.includes(code)) return;
                      setRegionCodes([...formRegionCodes, code]);
                    }}
                    className="input-field w-auto max-w-full py-1.5"
                  >
                    <option value="">{c.addCountry}</option>
                    {countryOptions
                      .filter((option) => !formRegionCodes.includes(option.code))
                      .map((option) => (
                        <option key={option.code} value={option.code}>
                          {option.label}
                        </option>
                      ))}
                  </select>
                  <span className="text-[10.5px] text-[var(--ui-ink-2)]">
                    {c.scanEstimate
                      .replace(
                        "{queries}",
                        String(
                          Math.min(
                            40,
                            Math.max(1, 1 + keywordRows.length) *
                              Math.max(1, formRegionCodes.length),
                          ),
                        ),
                      )
                      .replace("{keywords}", String(Math.max(1, 1 + keywordRows.length)))
                      .replace(
                        "{countries}",
                        String(Math.max(1, formRegionCodes.length)),
                      )}
                  </span>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5 sm:col-span-2">
                <label className="inline-flex items-center gap-2 text-[12px] font-semibold text-[var(--ui-ink)]">
                  <input
                    type="checkbox"
                    checked={formScanEnabled}
                    onChange={(e) => setScanEnabled(e.target.checked)}
                    className="h-4 w-4 accent-[#3d1d6e]"
                  />
                  {c.scanEnabled}
                </label>
                <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-ink-2)]">
                  {c.interval}
                  <select
                    value={formInterval}
                    onChange={(e) => setIntervalHours(Number(e.target.value))}
                    className="input-field w-auto py-1.5"
                  >
                    {[6, 12, 24, 48].map((hours) => (
                      <option key={hours} value={hours}>
                        {c.hours.replace("{n}", String(hours))}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="sm:col-span-2">
                <button
                  type="button"
                  onClick={() => void saveSettings()}
                  disabled={busy !== null}
                  className={PRIMARY_BUTTON}
                >
                  {busy === "brand-save" ? c.saving : c.save}
                </button>
              </div>
            </div>
          </div>

          <div className={`${INNER_CARD_CLASS} flex flex-col lg:col-span-2`}>
            <h4 className="text-[12.5px] font-bold text-[var(--ui-ink)]">{c.keywordsTitle}</h4>
            <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.keywordsHint}
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-deep-violet/15 bg-deep-violet/[0.06] px-2.5 py-1 text-[11px] font-semibold text-deep-violet">
                {brand.name}
                <span className="rounded-full bg-[var(--ui-surface)] px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-[0.04em] text-[var(--ui-ink-2)]">
                  {c.alwaysSearched}
                </span>
              </span>
              {keywordRows.map((row) => (
                <span
                  key={row.id}
                  className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-ink)]"
                >
                  {row.keyword}
                  <button
                    type="button"
                    aria-label={`${c.remove} ${row.keyword}`}
                    onClick={() => void removeKeyword(row.id)}
                    disabled={busy !== null}
                    className="text-ink/40 transition hover:text-red-600 disabled:opacity-40"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
            {keywordRows.length === 0 && (
              <p className="mt-2 text-[10.5px] text-[var(--ui-ink-2)]">
                {c.keywordsEmpty}
              </p>
            )}
            <div className="mt-4 flex gap-2">
              <input
                value={keyword}
                aria-label={c.keywordInputAria}
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void addKeyword();
                  }
                }}
                placeholder={c.keywordPh}
                maxLength={160}
                className="input-field min-w-0 flex-1"
              />
              <button
                type="button"
                onClick={() => void addKeyword()}
                disabled={busy !== null || !keyword.trim()}
                className={SECONDARY_BUTTON}
              >
                {c.addKeyword}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* 03. Scans & results */}
      <div className={CARD_CLASS}>
        <SectionHeader
          step="03"
          title={c.scansTitle}
          description={c.scansHint}
          action={
            <button
              type="button"
              onClick={() => void scanNow()}
              disabled={busy !== null || !canScan}
              className={PRIMARY_BUTTON}
            >
              {busy === "brand-scan" ? c.scanning : c.scanNow}
            </button>
          }
        />

        {!canScan ? (
          <p className="mt-3 text-[11.5px] text-[var(--ui-ink-2)]">
            {c.scheduleUnavailable}
          </p>
        ) : (
          <div className="mt-4 grid gap-2.5 sm:grid-cols-3">
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {c.lastScan}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink)]">
                {formatWhen(brand.last_scan_at, c.notScannedYet, locale)}
              </p>
            </div>
            {brand.scan_enabled && brand.next_scan_at && (
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  {c.nextScan}
                </p>
                <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink)]">
                  {formatWhen(brand.next_scan_at, c.never, locale)}
                </p>
              </div>
            )}
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {c.scanEvery}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink)]">
                {brand.scan_enabled
                  ? c.hours.replace("{n}", String(brand.scan_interval_hours))
                  : c.scheduleOffValue}
              </p>
            </div>
          </div>
        )}
        {canScan && !brand.places_configured && fallbackEnabled && (
          <p className="mt-2 text-[11.5px] text-[var(--ui-ink-2)]">{c.fallbackActive}</p>
        )}
        {canScan && !brand.scan_enabled && (
          <p className="mt-2 text-[11.5px] text-[var(--ui-ink-2)]">{c.scheduledOff}</p>
        )}
        {brand.last_scan_error && (
          <p className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700">
            {c.scanFailed} {brand.last_scan_error}
          </p>
        )}

        {scans.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center text-[12px] text-[var(--ui-ink-2)]">
            {c.scansEmpty}
          </p>
        ) : (
          <div className="mt-4 overflow-hidden rounded-[8px] border border-[var(--ui-line)]">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] border-collapse text-start text-[11.5px]">
                <thead className="bg-[var(--ui-sunken)]/50">
                  <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanWhen}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanSource}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanStatus}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanQueries}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanCandidates}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanNewAlerts}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanResult}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanDetails}</th>
                  </tr>
                </thead>
                <tbody>
                  {scans.map((scan) => {
                    const ok = scan.status === "ok";
                    return (
                      <tr
                        key={scan.id}
                        className="border-b border-[var(--ui-line)]/70 last:border-0 hover:bg-[var(--ui-sunken)]/20"
                      >
                        <td className="whitespace-nowrap px-3 py-2.5 align-top text-[var(--ui-ink-2)]">
                          {formatWhen(scan.created_at, c.never, locale)}
                        </td>
                        <td className="px-3 py-2.5 align-top text-[var(--ui-ink-2)]">
                          {sourceLabel(scan.source)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top">
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              ok
                                ? "bg-emerald-500/10 text-emerald-700"
                                : "bg-red-100 text-red-700"
                            }`}
                          >
                            {ok ? c.statusOk : c.statusFailed}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 align-top font-semibold text-[var(--ui-ink)]">
                          {scan.queries}
                        </td>
                        <td className="px-3 py-2.5 align-top font-semibold text-[var(--ui-ink)]">
                          {scan.candidates}
                        </td>
                        <td className="px-3 py-2.5 align-top font-semibold text-[var(--ui-ink)]">
                          {scan.alerts_created}
                        </td>
                        <td className="max-w-[340px] px-3 py-2.5 align-top">
                          {!ok ? (
                            <span className="break-words text-red-600">
                              {scan.error || c.scanFailed}
                            </span>
                          ) : scan.alerts_created === 0 ? (
                            <span className="text-[var(--ui-ink-2)]">{c.scanResultClean}</span>
                          ) : (
                            <div className="space-y-1">
                              <span className="block text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
                                {c.scanResultAlerts.replace(
                                  "{n}",
                                  String(scan.alerts_created),
                                )}
                              </span>
                              <ul className="space-y-0.5">
                                {scan.alerts.slice(0, 5).map((item, idx) => (
                                  <li
                                    key={`${scan.id}-${item.id || idx}`}
                                    className="text-[10.5px] text-[var(--ui-ink)]"
                                  >
                                    <strong>
                                      {item.type === "FAKE_LISTING"
                                        ? c.fakeListing
                                        : c.tampered}
                                    </strong>
                                    : {item.name || item.place_id || "—"}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top">
                          <Link
                            href={`/dashboard/guard/scans/${encodeURIComponent(scan.id)}`}
                            className="inline-flex h-8 items-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[11px] font-bold text-deep-violet transition hover:bg-deep-violet/5"
                          >
                            {c.viewScanDetails} →
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* 04. Suspicious listings */}
      <div className={CARD_CLASS}>
        <SectionHeader step="04" title={c.alertsTitle} description={c.alertsHint} />

        <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="me-1 text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
              {c.filterType}
            </span>
            {[
              ["", c.all],
              ["FAKE_LISTING", c.fakeListing],
              ["DATA_TAMPERED", c.tampered],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setAlertType(value)}
                aria-pressed={alertType === value}
                className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold transition ${
                  alertType === value
                    ? "bg-deep-violet text-white"
                    : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-surface)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="me-1 text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
              {c.filterStatus}
            </span>
            {[
              ["OPEN", c.open],
              ["REPORTED", c.reported],
              ["RESOLVED", c.resolved],
              ["IGNORED", c.ignored],
              ["ALL", c.all],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setAlertStatus(value)}
                aria-pressed={alertStatus === value}
                className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold transition ${
                  alertStatus === value
                    ? "bg-ink text-white dark:bg-fog dark:text-ink"
                    : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-surface)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          <p className="font-bold text-[var(--ui-ink)]">{c.actionsInfoTitle}</p>
          <p className="mt-1">{c.actionsInfo}</p>
        </div>

        {!alertsQuery.isPending && !alertsQuery.isError && alerts.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-2.5 shadow-[0_12px_30px_-28px_rgba(26,18,48,0.45)] dark:shadow-none">
            <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-ink)]">
              <input
                type="checkbox"
                checked={allSelected}
                onChange={toggleSelectAll}
                aria-label={c.selectAll}
                disabled={selectableAlerts.length === 0 || busy !== null}
                className="h-4 w-4 accent-[var(--ui-ink)] disabled:opacity-30"
              />
              {c.selectAll}
              <span className="font-normal text-[var(--ui-ink-2)]">
                ({selectableAlerts.length})
              </span>
            </label>
            {selectedCount > 0 ? (
              <div
                role="toolbar"
                aria-label={c.selectedCount.replace("{n}", String(selectedCount))}
                className="flex flex-wrap items-center gap-2"
              >
                <span className="rounded-full bg-deep-violet/10 px-2.5 py-1 text-[10.5px] font-bold text-deep-violet">
                  {c.selectedCount.replace("{n}", String(selectedCount))}
                </span>
                <button
                  type="button"
                  onClick={() => void bulkUpdateStatus("REPORTED")}
                  disabled={busy !== null || selectedOpenCount === 0}
                  className={SECONDARY_BUTTON}
                >
                  {c.markReported}
                </button>
                <button
                  type="button"
                  onClick={() => void bulkUpdateStatus("RESOLVED")}
                  disabled={busy !== null}
                  className="inline-flex h-8 items-center justify-center rounded-[8px] border border-emerald-300 bg-emerald-50 px-3 text-[11.5px] font-bold text-emerald-700 transition hover:bg-emerald-100 active:translate-y-px disabled:opacity-50"
                >
                  {c.markResolved}
                </button>
                <button
                  type="button"
                  onClick={() => void bulkWhitelist()}
                  disabled={busy !== null || selectedFakeCount === 0}
                  title={c.tipWhitelist}
                  className={SECONDARY_BUTTON}
                >
                  {c.whitelistAlert}
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedAlertIds(new Set())}
                  className="px-1 text-[11px] font-bold text-[var(--ui-ink-2)] hover:text-deep-violet hover:underline"
                >
                  {c.clearSelection}
                </button>
              </div>
            ) : (
              <span className="text-[10.5px] text-[var(--ui-ink-2)]">{c.bulkHint}</span>
            )}
          </div>
        )}

        {alertsQuery.isPending ? (
          <p className="mt-4 text-[12px] text-[var(--ui-ink-2)]">{c.loading}</p>
        ) : alertsQuery.isError ? (
          <p className="mt-4 text-[12px] text-red-600">
            {c.loadFailed}{" "}
            <button type="button" onClick={() => void alertsQuery.refetch()} className="font-bold underline">
              {c.retry}
            </button>
          </p>
        ) : alerts.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center text-[12px] text-[var(--ui-ink-2)]">
            {filteredAlerts ? c.noAlertsFiltered : c.noAlerts}
          </p>
        ) : (
          <ul className="mt-4 space-y-3">
            {alerts.map((alert) => {
              const detected = alert.detected_value || {};
              const expected = alert.expected_value || {};
              const changes = Array.isArray(detected.changes)
                ? (detected.changes as { field?: string; label?: string; old?: unknown; new?: unknown }[])
                : [];
              const maps =
                mapsPlaceUrl(alert.place_id) ?? safeHttpUrl(alert.google_maps_uri);
              const report = safeHttpUrl(alert.report_url);
              const fake = alert.alert_type === "FAKE_LISTING";
              return (
                <li
                  key={alert.id}
                  style={{ borderInlineStartColor: fake ? "#dc2626" : "#d97706" }}
                  className={`rounded-[8px] border border-s-4 border-[var(--ui-line)] p-4 transition ${
                    selectedAlertIds.has(alert.id)
                      ? "bg-deep-violet/[0.04] ring-1 ring-deep-violet/20"
                      : "bg-[var(--ui-surface)] hover:bg-[var(--ui-sunken)]/15"
                  }`}
                >
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      checked={selectedAlertIds.has(alert.id)}
                      onChange={() => toggleAlertSelection(alert.id)}
                      disabled={
                        alert.status === "RESOLVED" ||
                        alert.status === "IGNORED" ||
                        busy !== null
                      }
                      aria-label={c.selectAlertAria.replace(
                        "{name}",
                        alert.listing_name || alert.place_id,
                      )}
                      className="mt-1 h-4 w-4 shrink-0 accent-[var(--ui-ink)] disabled:opacity-30"
                    />
                    <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            fake ? "bg-red-600 text-white" : "bg-amber-600 text-white"
                          }`}
                        >
                          {fake ? c.fakeListing : c.tampered}
                        </span>
                        <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                          {statusLabel(alert.status)}
                        </span>
                        <span className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                          {alert.severity}
                        </span>
                      </div>
                      <p className="mt-2 text-[13px] font-bold text-[var(--ui-ink)]">
                        {alert.listing_name || alert.place_id}
                      </p>
                      {alert.address && (
                        <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">
                          {alert.address}
                        </p>
                      )}
                      <p className="mt-1 text-[10.5px] text-[var(--ui-ink-2)]">
                        {alert.place_id}
                        {alert.source_keyword ? ` · ${alert.source_keyword}` : ""}
                      </p>
                    </div>
                    <span className="shrink-0 text-[10.5px] text-[var(--ui-ink-2)]">
                      {formatWhen(alert.last_seen_at, c.never, locale)}
                    </span>
                  </div>

                  {fake ? (
                    <dl className="mt-3 grid gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px] sm:grid-cols-2">
                      <div>
                        <dt className="font-bold text-[var(--ui-ink)]">{c.detected}</dt>
                        <dd className="mt-0.5 leading-relaxed text-[var(--ui-ink-2)]">
                          {[
                            detected.phone ? `${c.phone}: ${String(detected.phone)}` : null,
                            detected.website ? `${c.website}: ${String(detected.website)}` : null,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-bold text-[var(--ui-ink)]">{c.expected}</dt>
                        <dd className="mt-0.5 break-words leading-relaxed text-[var(--ui-ink-2)]">
                          {[
                            Array.isArray(expected.official_phones) && expected.official_phones.length
                              ? `${c.phone}: ${(expected.official_phones as string[]).join(", ")}`
                              : null,
                            Array.isArray(expected.official_websites) && expected.official_websites.length
                              ? `${c.website}: ${(expected.official_websites as string[]).join(", ")}`
                              : null,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </dd>
                      </div>
                    </dl>
                  ) : changes.length > 0 ? (
                    <ul className="mt-3 space-y-1.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px]">
                      {changes.map((item, idx) => (
                        <li key={`${alert.id}-${idx}`} className="text-[var(--ui-ink)]">
                          <strong>{item.label || item.field}:</strong>{" "}
                          <span className="text-red-700 line-through">{String(item.old ?? "—")}</span>{" "}
                          → <span className="font-semibold">{String(item.new ?? "—")}</span>
                        </li>
                      ))}
                    </ul>
                  ) : null}

                  <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-3 text-[11.5px]">
                    {maps && (
                      <a
                        href={maps}
                        target="_blank"
                        rel="noreferrer"
                        title={c.tipGoogleMaps}
                        className={SECONDARY_BUTTON}
                      >
                        {c.googleMaps}
                      </a>
                    )}
                    {report && (
                      <a
                        href={report}
                        target="_blank"
                        rel="noreferrer"
                        title={c.tipGoogleReport}
                        className={PRIMARY_BUTTON}
                      >
                        {c.googleReport}
                      </a>
                    )}
                    {alert.status === "OPEN" && (
                      <button
                        type="button"
                        title={c.tipMarkReported}
                        onClick={() => void setAlert(alert.id, "REPORTED")}
                        disabled={busy !== null}
                        className={SECONDARY_BUTTON}
                      >
                        {c.markReported}
                      </button>
                    )}
                    {alert.status !== "RESOLVED" && alert.status !== "IGNORED" && (
                      <button
                        type="button"
                        title={c.tipMarkResolved}
                        onClick={() => void setAlert(alert.id, "RESOLVED")}
                        disabled={busy !== null}
                        className="inline-flex h-8 items-center justify-center rounded-[8px] border border-emerald-300 bg-emerald-50 px-3 text-[11.5px] font-bold text-emerald-700 transition hover:bg-emerald-100 active:translate-y-px disabled:opacity-50"
                      >
                        {c.markResolved}
                      </button>
                    )}
                    {fake && alert.status !== "IGNORED" && alert.status !== "RESOLVED" && (
                      <button
                        type="button"
                        title={c.tipWhitelist}
                        onClick={() => void whitelistAlert(alert.id)}
                        disabled={busy !== null}
                        className={SECONDARY_BUTTON}
                      >
                        {c.whitelistAlert}
                      </button>
                    )}
                    {!fake && alert.channel_id && (
                      <a
                        href={`/dashboard/guard?channel=${encodeURIComponent(alert.channel_id)}`}
                        title={c.tipViewChanges}
                        className="ms-1 font-bold text-deep-violet hover:underline"
                      >
                        {c.viewChanges}
                      </a>
                    )}
                  </div>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* Information at the bottom */}
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-4 sm:p-5">
        <SectionHeader title={c.howTitle} />
        <div className="mt-4 grid gap-3 md:grid-cols-2">
          {c.howSteps.map((step, index) => (
            <div
              key={step}
              className="flex gap-2.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3"
            >
              <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-deep-violet text-[10.5px] font-bold text-white">
                {index + 1}
              </span>
              <span className="text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {step}
              </span>
            </div>
          ))}
        </div>
        <p className="mt-3 border-t border-[var(--ui-line)] pt-3 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          {c.howFootnote}
        </p>
      </div>
    </section>
  );
}
