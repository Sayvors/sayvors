"use client";

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardBrand {
  id: string;
  name: string;
  region_code: string;
  center_lat: number | null;
  center_lng: number | null;
  radius_meters: number;
  official_domains: string[];
  alert_email: string | null;
  scan_enabled: boolean;
  scan_interval_hours: number;
  last_scan_at: string | null;
  next_scan_at: string | null;
  last_scan_error: string | null;
  consecutive_failures: number;
  places_configured: boolean;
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

const COPY = {
  en: {
    eyebrow: "BRAND PROTECTION",
    title: "Brand protection — fake listings & unauthorized edits",
    sub: "Sayvors watches Google Places for other listings using your brand name and alerts you when an official branch's name, phone or website changes.",
    loading: "Loading brand protection…",
    loadFailed: "Could not load brand protection.",
    retry: "Retry",
    placesOff:
      "Google Places API is not configured on this deployment. Add GOOGLE_PLACES_API_KEY on the server to enable scheduled scans and Scan Google now. You can still configure your brand and official branches below.",
    howTitle: "How brand protection works",
    howSteps: [
      "Set your brand name and search keywords/aliases in Configuration below.",
      "Your official branches are the connected Google locations plus any branch you add manually. Listings using your brand name that are not on this list are treated as suspicious.",
      "Sayvors scans Google Places on your schedule, or manually when you click Scan Google now. Each scan is saved under Scans & results.",
      "Review alerts under Suspicious listings. Report fake listings or unauthorized edits to Google yourself, then mark the alert reported or resolved. Sayvors never auto-reports.",
    ],
    openFake: "Open fake listings",
    openTampered: "Open unauthorized edits",
    branchesTitle: "Official branches under your brand",
    branchesHint:
      "Connected Google locations are added automatically as official branches. Add official branches that are not connected to Sayvors yet so they are protected and never flagged as fake.",
    branchesCount: "{n} official branch(es)",
    branchesEmpty:
      "No official branches yet. Connect a Google location or add one manually below.",
    connected: "Connected Google branch",
    manual: "Added manually",
    remove: "Remove",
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
    configTitle: "Configuration",
    settingsTitle: "Brand settings",
    brandName: "Brand / business name",
    alertEmail: "Alert email",
    alertEmailHint:
      "New alerts appear in the dashboard and are also queued to this address when email delivery is configured on the server.",
    domains: "Official website domains (comma separated)",
    domainsHint: "Websites on these domains are treated as official.",
    interval: "Scan every",
    hours: "{n} hours",
    scanEnabled: "Scheduled scanning",
    save: "Save settings",
    saving: "Saving…",
    saved: "Brand settings saved.",
    keywordsTitle: "Search keywords & aliases",
    keywordsHint:
      "Arabic and English names, abbreviations and common misspellings. Each keyword is one Google Places query per scan.",
    keywordInputAria: "New search keyword or alias",
    keywordPh: "e.g. تمكين HR or Tamkeen",
    addKeyword: "Add keyword",
    keywordAdded: "Keyword added.",
    keywordRemoved: "Keyword removed.",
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
    notScannedYet: "Not scanned yet",
    never: "Never",
    scheduledOff:
      "Scheduled scanning is off. Turn it on in Brand settings or run a manual scan.",
    scheduleUnavailable:
      "Scheduled scans are unavailable until Google Places API is configured.",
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
    alertsTitle: "Suspicious listings & unauthorized edits",
    alertsHint:
      "Suspected fake listings using your brand name and unauthorized changes to official branches. Report to Google manually; Sayvors never auto-reports.",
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
      "واجهة Google Places غير مهيأة على هذا النشر. أضف GOOGLE_PLACES_API_KEY على الخادم لتفعيل المسح المجدول وزر «افحص Google الآن». يمكنك ضبط النشاط والفروع الرسمية من الأسفل.",
    howTitle: "كيف تعمل حماية النشاط",
    howSteps: [
      "اضبط اسم النشاط وكلمات البحث والأسماء البديلة في الإعدادات بالأسفل.",
      "الفروع الرسمية هي مواقع Google المتصلة بالإضافة إلى أي فرع تضيفه يدوياً. أي قائمة تستخدم اسم نشاطك وليست ضمن هذه القائمة تُعتبر مشبوهة.",
      "تفحص سيفورز Google Places حسب الجدول، أو يدوياً عند الضغط على «افحص Google الآن». يُحفظ كل فحص في «الفحوصات ونتائجها».",
      "راجع التنبيهات في «القوائم المشبوهة». أبلغ Google بنفسك عن القوائم المزيفة أو التعديلات غير المصرح بها ثم حدّد التنبيه كمُبلَغ أو محلول. سيفورز لا يرسل بلاغات تلقائياً.",
    ],
    openFake: "قوائم مزيفة مفتوحة",
    openTampered: "تعديلات غير مصرح بها",
    branchesTitle: "الفروع الرسمية تحت نشاطك",
    branchesHint:
      "تُضاف مواقع Google المتصلة تلقائياً كفروع رسمية. أضف الفروع الرسمية غير المتصلة بسيفورز بعد حتى تكون محمية ولا تُصنّف كقوائم مزيفة.",
    branchesCount: "{n} فرع رسمي",
    branchesEmpty:
      "لا توجد فروع رسمية بعد. اربط موقع Google أو أضف فرعاً يدوياً بالأسفل.",
    connected: "فرع Google متصل",
    manual: "مضاف يدوياً",
    remove: "إزالة",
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
    configTitle: "الإعدادات",
    settingsTitle: "إعدادات النشاط",
    brandName: "اسم النشاط / العلامة",
    alertEmail: "بريد التنبيهات",
    alertEmailHint:
      "تظهر التنبيهات الجديدة في لوحة التحكم وتُضاف أيضاً إلى هذا البريد عند تهيئة إرسال البريد على الخادم.",
    domains: "نطاقات الموقع الرسمي (مفصولة بفاصلة)",
    domainsHint: "تُعتبر المواقع على هذه النطاقات رسمية.",
    interval: "المسح كل",
    hours: "{n} ساعة",
    scanEnabled: "المسح المجدول",
    save: "حفظ الإعدادات",
    saving: "جارٍ الحفظ…",
    saved: "تم حفظ إعدادات النشاط.",
    keywordsTitle: "كلمات البحث والأسماء البديلة",
    keywordsHint:
      "الأسماء العربية والإنجليزية والاختصارات والأخطاء الشائعة. كل كلمة تعني استعلام Google Places واحداً في كل فحص.",
    keywordInputAria: "كلمة بحث أو اسم بديل جديد",
    keywordPh: "مثال: تمكين HR أو Tamkeen",
    addKeyword: "إضافة كلمة",
    keywordAdded: "تمت إضافة الكلمة.",
    keywordRemoved: "تمت إزالة الكلمة.",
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
    notScannedYet: "لم يُفحص بعد",
    never: "أبداً",
    scheduledOff:
      "المسح المجدول متوقف. فعّله من إعدادات النشاط أو شغّل فحصاً يدوياً.",
    scheduleUnavailable:
      "المسح المجدول غير متاح حتى يتم ضبط Google Places API.",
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
    alertsTitle: "القوائم المشبوهة والتعديلات غير المصرح بها",
    alertsHint:
      "قوائم مزيفة محتملة تستخدم اسم نشاطك وتغييرات غير مصرح بها على الفروع الرسمية. أبلغ Google يدوياً؛ سيفورز لا يرسل بلاغات تلقائياً.",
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
  const [intervalHours, setIntervalHours] = useState<number | null>(null);
  const [scanEnabled, setScanEnabled] = useState<boolean | null>(null);
  const [keyword, setKeyword] = useState("");
  const [branchPlaceId, setBranchPlaceId] = useState("");
  const [branchName, setBranchName] = useState("");
  const [branchPhone, setBranchPhone] = useState("");
  const [branchWebsite, setBranchWebsite] = useState("");
  const [alertStatus, setAlertStatus] = useState<string>("OPEN");
  const [alertType, setAlertType] = useState<string>("");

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

  const overview = brandQuery.data;
  const brand = overview?.brand;
  const alerts = alertsQuery.data?.items ?? [];
  const summary = overview?.alerts_summary;

  const formName = name ?? brand?.name ?? "";
  const formEmail = alertEmail ?? brand?.alert_email ?? "";
  const formDomains = domains ?? (brand?.official_domains ?? []).join(", ");
  const formInterval = intervalHours ?? brand?.scan_interval_hours ?? 12;
  const formScanEnabled = scanEnabled ?? brand?.scan_enabled ?? true;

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
            scan_interval_hours: Number(formInterval),
            scan_enabled: formScanEnabled,
          }),
        });
        setName(null);
        setAlertEmail(null);
        setDomains(null);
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
        className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4"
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
  const filteredAlerts =
    (alertStatus && alertStatus !== "OPEN") || Boolean(alertType);

  return (
    <section id="brand-protection" aria-label={c.title} className="space-y-4">
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--ui-ink-2)]">
              {c.eyebrow}
            </p>
            <h2 className="mt-0.5 text-[15px] font-bold text-[var(--ui-ink)]">{c.title}</h2>
            <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.sub}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="rounded-full bg-red-50 px-2.5 py-1 font-bold text-red-700">
              {c.openFake}: {summary?.open_fake ?? 0}
            </span>
            <span className="rounded-full bg-amber-50 px-2.5 py-1 font-bold text-amber-800">
              {c.openTampered}: {summary?.open_tampered ?? 0}
            </span>
          </div>
        </div>
      </div>

      {!brand.places_configured && (
        <p className="rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-900">
          {c.placesOff}
        </p>
      )}
      {notice && (
        <p
          role="status"
          className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] font-semibold text-emerald-700"
        >
          {notice}
        </p>
      )}
      {error && (
        <p
          role="alert"
          className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700"
        >
          {error}
        </p>
      )}

      {/* 1. How it works */}
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{c.howTitle}</h3>
        <ol className="mt-2 grid gap-2 md:grid-cols-2">
          {c.howSteps.map((step, index) => (
            <li key={step} className="flex gap-2 text-[11.5px] leading-relaxed">
              <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-deep-violet text-[10.5px] font-bold text-white">
                {index + 1}
              </span>
              <span className="text-[var(--ui-ink-2)]">{step}</span>
            </li>
          ))}
        </ol>
      </div>

      {/* 2. Official branches */}
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{c.branchesTitle}</h3>
            <p className="mt-1 max-w-3xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.branchesHint}
            </p>
          </div>
          <span className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
            {c.branchesCount.replace("{n}", String(whitelistRows.length))}
          </span>
        </div>

        {whitelistRows.length === 0 ? (
          <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] p-4 text-center text-[11.5px] text-[var(--ui-ink-2)]">
            {c.branchesEmpty}
          </p>
        ) : (
          <ul className="mt-2 space-y-1.5">
            {whitelistRows.map((row) => (
              <li
                key={row.id}
                className="flex flex-wrap items-start justify-between gap-2 rounded-[8px] border border-[var(--ui-line)] px-3 py-2 text-[11.5px]"
              >
                <span className="min-w-0">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <strong className="text-[var(--ui-ink)]">
                      {row.official_name || row.place_id}
                    </strong>
                    <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-semibold text-[var(--ui-ink-2)]">
                      {row.source === "google_channel" ? c.connected : c.manual}
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate font-mono text-[10.5px] text-[var(--ui-ink-2)]">
                    {row.place_id}
                  </span>
                  {(row.official_phone || row.official_website || row.address) && (
                    <span className="mt-0.5 block break-words text-[10.5px] text-[var(--ui-ink-2)]">
                      {[row.official_phone, row.official_website, row.address]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  )}
                </span>
                {row.removable && (
                  <button
                    type="button"
                    onClick={() => void removeBranch(row.id)}
                    disabled={busy !== null}
                    className="text-[10.5px] font-bold text-red-600 hover:underline disabled:opacity-50"
                  >
                    {c.remove}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}

        <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)] p-3">
          <h4 className="text-[12px] font-bold text-[var(--ui-ink)]">{c.addBranchTitle}</h4>
          <p className="mt-1 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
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
            className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-4"
            onSubmit={(e) => {
              e.preventDefault();
              void addBranch();
            }}
          >
            <label className="block text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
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
            <label className="block text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
              {c.officialNameLabel}
              <input
                value={branchName}
                onChange={(e) => setBranchName(e.target.value)}
                placeholder={c.officialNamePh}
                className="input-field mt-1 w-full"
                maxLength={255}
              />
            </label>
            <label className="block text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
              {c.officialPhoneLabel}
              <input
                value={branchPhone}
                onChange={(e) => setBranchPhone(e.target.value)}
                placeholder={c.officialPhonePh}
                className="input-field mt-1 w-full"
                maxLength={40}
              />
            </label>
            <label className="block text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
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
                className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-bold text-white disabled:opacity-50"
              >
                {c.addBranch}
              </button>
            </div>
          </form>
        </div>
      </div>

      {/* 3. Configuration */}
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{c.configTitle}</h3>
        <div className="mt-2 grid gap-3 lg:grid-cols-2">
          <div className="rounded-[8px] border border-[var(--ui-line)] p-3">
            <h4 className="text-[12px] font-bold text-[var(--ui-ink)]">{c.settingsTitle}</h4>
            <div className="mt-2 space-y-2">
              <label className="block text-[11px] font-semibold text-[var(--ui-ink-2)]">
                {c.brandName}
                <input
                  value={formName}
                  onChange={(e) => setName(e.target.value)}
                  className="input-field mt-1 w-full"
                  maxLength={160}
                />
              </label>
              <label className="block text-[11px] font-semibold text-[var(--ui-ink-2)]">
                {c.alertEmail}
                <input
                  type="email"
                  value={formEmail}
                  onChange={(e) => setAlertEmail(e.target.value)}
                  className="input-field mt-1 w-full"
                  maxLength={254}
                />
                <span className="mt-1 block text-[10.5px] font-normal leading-relaxed text-[var(--ui-ink-2)]">
                  {c.alertEmailHint}
                </span>
              </label>
              <label className="block text-[11px] font-semibold text-[var(--ui-ink-2)]">
                {c.domains}
                <input
                  value={formDomains}
                  onChange={(e) => setDomains(e.target.value)}
                  className="input-field mt-1 w-full"
                  placeholder="example.com, www.example.com"
                />
                <span className="mt-1 block text-[10.5px] font-normal leading-relaxed text-[var(--ui-ink-2)]">
                  {c.domainsHint}
                </span>
              </label>
              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-ink)]">
                  <input
                    type="checkbox"
                    checked={formScanEnabled}
                    onChange={(e) => setScanEnabled(e.target.checked)}
                  />
                  {c.scanEnabled}
                </label>
                <label className="text-[11px] text-[var(--ui-ink-2)]">
                  {c.interval}
                  <select
                    value={formInterval}
                    onChange={(e) => setIntervalHours(Number(e.target.value))}
                    className="input-field ms-2 inline-block w-auto"
                  >
                    {[6, 12, 24, 48].map((hours) => (
                      <option key={hours} value={hours}>
                        {c.hours.replace("{n}", String(hours))}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <button
                type="button"
                onClick={() => void saveSettings()}
                disabled={busy !== null}
                className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-bold text-white disabled:opacity-50"
              >
                {busy === "brand-save" ? c.saving : c.save}
              </button>
            </div>
          </div>

          <div className="rounded-[8px] border border-[var(--ui-line)] p-3">
            <h4 className="text-[12px] font-bold text-[var(--ui-ink)]">{c.keywordsTitle}</h4>
            <p className="mt-1 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.keywordsHint}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {keywordRows.map((row) => (
                <span
                  key={row.id}
                  className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-ink)]"
                >
                  {row.keyword}
                  <button
                    type="button"
                    aria-label={`${c.remove} ${row.keyword}`}
                    onClick={() => void removeKeyword(row.id)}
                    disabled={busy !== null}
                    className="text-ink/45 hover:text-red-600 disabled:opacity-40"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
            <div className="mt-2 flex gap-2">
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
                className="rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-bold text-[var(--ui-ink)] disabled:opacity-50"
              >
                {c.addKeyword}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* 4. Scans & results */}
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{c.scansTitle}</h3>
            <p className="mt-1 max-w-3xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.scansHint}
            </p>
          </div>
          <button
            type="button"
            onClick={() => void scanNow()}
            disabled={busy !== null || !brand.places_configured}
            className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-bold text-white disabled:opacity-50"
          >
            {busy === "brand-scan" ? c.scanning : c.scanNow}
          </button>
        </div>

        <div className="mt-2.5 space-y-1 text-[11px] text-[var(--ui-ink-2)]">
          {!brand.places_configured ? (
            <p>{c.scheduleUnavailable}</p>
          ) : (
            <>
              <p className="flex flex-wrap gap-x-4 gap-y-1">
                <span>
                  {c.lastScan}: {formatWhen(brand.last_scan_at, c.notScannedYet, locale)}
                </span>
                {brand.scan_enabled && brand.next_scan_at && (
                  <span>
                    {c.nextScan}: {formatWhen(brand.next_scan_at, c.never, locale)}
                  </span>
                )}
              </p>
              {!brand.scan_enabled && <p>{c.scheduledOff}</p>}
            </>
          )}
          {brand.last_scan_error && (
            <p className="text-red-600">
              {c.scanFailed} {brand.last_scan_error}
            </p>
          )}
        </div>

        {scans.length === 0 ? (
          <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] p-4 text-center text-[11.5px] text-[var(--ui-ink-2)]">
            {c.scansEmpty}
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[760px] border-collapse text-start text-[11.5px]">
              <thead>
                <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  <th className="px-2 py-2 text-start">{c.scanWhen}</th>
                  <th className="px-2 py-2 text-start">{c.scanSource}</th>
                  <th className="px-2 py-2 text-start">{c.scanStatus}</th>
                  <th className="px-2 py-2 text-start">{c.scanQueries}</th>
                  <th className="px-2 py-2 text-start">{c.scanCandidates}</th>
                  <th className="px-2 py-2 text-start">{c.scanNewAlerts}</th>
                  <th className="px-2 py-2 text-start">{c.scanResult}</th>
                </tr>
              </thead>
              <tbody>
                {scans.map((scan) => {
                  const ok = scan.status === "ok";
                  return (
                    <tr
                      key={scan.id}
                      className="border-b border-[var(--ui-line)]/70 last:border-0"
                    >
                      <td className="whitespace-nowrap px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                        {formatWhen(scan.created_at, c.never, locale)}
                      </td>
                      <td className="px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                        {sourceLabel(scan.source)}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2.5 align-top">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            ok
                              ? "bg-emerald-500/10 text-emerald-700"
                              : "bg-red-100 text-red-700"
                          }`}
                        >
                          {ok ? c.statusOk : c.statusFailed}
                        </span>
                      </td>
                      <td className="px-2 py-2.5 align-top text-[var(--ui-ink)]">
                        {scan.queries}
                      </td>
                      <td className="px-2 py-2.5 align-top text-[var(--ui-ink)]">
                        {scan.candidates}
                      </td>
                      <td className="px-2 py-2.5 align-top font-semibold text-[var(--ui-ink)]">
                        {scan.alerts_created}
                      </td>
                      <td className="max-w-[320px] px-2 py-2.5 align-top">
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
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 5. Suspicious listings */}
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{c.alertsTitle}</h3>
            <p className="mt-1 max-w-3xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.alertsHint}
            </p>
          </div>
          <div className="flex flex-wrap gap-1">
            {[
              ["", c.all],
              ["FAKE_LISTING", c.fakeListing],
              ["DATA_TAMPERED", c.tampered],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setAlertType(value)}
                className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold ${
                  alertType === value
                    ? "bg-deep-violet text-white"
                    : "border border-[var(--ui-line)] text-[var(--ui-ink-2)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="mt-2 flex flex-wrap gap-1">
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
              className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold ${
                alertStatus === value
                  ? "bg-ink text-white dark:bg-fog dark:text-ink"
                  : "border border-[var(--ui-line)] text-[var(--ui-ink-2)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {alertsQuery.isPending ? (
          <p className="mt-3 text-[11.5px] text-[var(--ui-ink-2)]">{c.loading}</p>
        ) : alertsQuery.isError ? (
          <p className="mt-3 text-[11.5px] text-red-600">
            {c.loadFailed}{" "}
            <button type="button" onClick={() => void alertsQuery.refetch()} className="font-bold underline">
              {c.retry}
            </button>
          </p>
        ) : alerts.length === 0 ? (
          <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] p-4 text-center text-[11.5px] text-[var(--ui-ink-2)]">
            {filteredAlerts ? c.noAlertsFiltered : c.noAlerts}
          </p>
        ) : (
          <ul className="mt-3 space-y-2.5">
            {alerts.map((alert) => {
              const detected = alert.detected_value || {};
              const expected = alert.expected_value || {};
              const changes = Array.isArray(detected.changes)
                ? (detected.changes as { field?: string; label?: string; old?: unknown; new?: unknown }[])
                : [];
              const maps = safeHttpUrl(alert.google_maps_uri);
              const report = safeHttpUrl(alert.report_url);
              const fake = alert.alert_type === "FAKE_LISTING";
              return (
                <li
                  key={alert.id}
                  className={`rounded-[8px] border p-3 ${
                    fake ? "border-red-200 bg-red-50/40" : "border-amber-200 bg-amber-50/40"
                  }`}
                >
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
                        <span className="rounded-full bg-white/70 px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                          {statusLabel(alert.status)}
                        </span>
                        <span className="text-[10px] font-semibold uppercase text-[var(--ui-ink-2)]">
                          {alert.severity}
                        </span>
                      </div>
                      <p className="mt-1.5 text-[12.5px] font-bold text-[var(--ui-ink)]">
                        {alert.listing_name || alert.place_id}
                      </p>
                      {alert.address && (
                        <p className="text-[11px] text-[var(--ui-ink-2)]">{alert.address}</p>
                      )}
                      <p className="mt-1 text-[10.5px] text-[var(--ui-ink-2)]">
                        {alert.place_id}
                        {alert.source_keyword ? ` · ${alert.source_keyword}` : ""}
                      </p>
                    </div>
                    <span className="text-[10px] text-[var(--ui-ink-2)]">
                      {formatWhen(alert.last_seen_at, c.never, locale)}
                    </span>
                  </div>

                  {fake ? (
                    <dl className="mt-2 grid gap-1 text-[11px] sm:grid-cols-2">
                      <div>
                        <dt className="font-semibold text-[var(--ui-ink)]">{c.detected}</dt>
                        <dd className="text-[var(--ui-ink-2)]">
                          {[
                            detected.phone ? `${c.phone}: ${String(detected.phone)}` : null,
                            detected.website ? `${c.website}: ${String(detected.website)}` : null,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-semibold text-[var(--ui-ink)]">{c.expected}</dt>
                        <dd className="break-words text-[var(--ui-ink-2)]">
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
                    <ul className="mt-2 space-y-1 text-[11px]">
                      {changes.map((item, idx) => (
                        <li key={`${alert.id}-${idx}`} className="rounded bg-white/70 px-2 py-1 text-[var(--ui-ink)]">
                          <strong>{item.label || item.field}:</strong>{" "}
                          <span className="text-red-700 line-through">{String(item.old ?? "—")}</span>{" "}
                          → <span className="font-semibold">{String(item.new ?? "—")}</span>
                        </li>
                      ))}
                    </ul>
                  ) : null}

                  <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]">
                    {maps && (
                      <a
                        href={maps}
                        target="_blank"
                        rel="noreferrer"
                        className="rounded-[8px] border border-[var(--ui-line)] bg-white px-2.5 py-1.5 font-bold text-[var(--ui-ink)] hover:underline"
                      >
                        {c.googleMaps}
                      </a>
                    )}
                    {report && (
                      <a
                        href={report}
                        target="_blank"
                        rel="noreferrer"
                        className="rounded-[8px] bg-deep-violet px-2.5 py-1.5 font-bold text-white hover:underline"
                      >
                        {c.googleReport}
                      </a>
                    )}
                    {alert.status === "OPEN" && (
                      <button
                        type="button"
                        onClick={() => void setAlert(alert.id, "REPORTED")}
                        disabled={busy !== null}
                        className="rounded-[8px] border border-[var(--ui-line)] bg-white px-2.5 py-1.5 font-bold text-[var(--ui-ink)] disabled:opacity-50"
                      >
                        {c.markReported}
                      </button>
                    )}
                    {alert.status !== "RESOLVED" && alert.status !== "IGNORED" && (
                      <button
                        type="button"
                        onClick={() => void setAlert(alert.id, "RESOLVED")}
                        disabled={busy !== null}
                        className="rounded-[8px] border border-[var(--ui-line)] bg-white px-2.5 py-1.5 font-bold text-emerald-700 disabled:opacity-50"
                      >
                        {c.markResolved}
                      </button>
                    )}
                    {fake && alert.status !== "IGNORED" && alert.status !== "RESOLVED" && (
                      <button
                        type="button"
                        onClick={() => void whitelistAlert(alert.id)}
                        disabled={busy !== null}
                        className="rounded-[8px] border border-[var(--ui-line)] bg-white px-2.5 py-1.5 font-bold text-[var(--ui-ink-2)] disabled:opacity-50"
                      >
                        {c.whitelistAlert}
                      </button>
                    )}
                    {!fake && alert.channel_id && (
                      <a
                        href={`/dashboard/guard?channel=${encodeURIComponent(alert.channel_id)}`}
                        className="font-bold text-deep-violet hover:underline"
                      >
                        {c.viewChanges}
                      </a>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
