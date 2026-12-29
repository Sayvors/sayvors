"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import GuardBrandProtection, {
  BRAND_PROTECTION_HOW,
} from "@/components/dashboard/GuardBrandProtection";
import { getEntitlements } from "@/lib/api-billing";
import { apiFetch } from "@/lib/api-rag";
import { formatGuardValue } from "@/lib/guard-format";
import { queryKeys } from "@/lib/query-keys";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardMode {
  enabled: boolean;
  monitored_locations: number;
  total_locations: number;
  all_locations_enabled: boolean;
}

interface GuardLocation {
  channel_id: string;
  location_id: string;
  name: string;
  status: string;
  monitor_enabled: boolean;
  last_checked_at: string | null;
  next_check_at: string | null;
  last_changed_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  change_count: number;
  open_changes: number;
  performance: {
    available?: boolean;
    fetched_at?: string;
    window_days?: number;
    totals?: {
      impressions_maps?: number;
      impressions_search?: number;
      website_clicks?: number;
      calls?: number;
      directions?: number;
    };
  } | null;
  has_snapshot: boolean;
}

interface GuardCompetitorChange {
  id: string;
  place_id: string;
  competitor_name: string;
  field: string;
  label: string;
  old_value: unknown;
  new_value: unknown;
  source: string;
  detected_at: string;
}

type GuardPerformanceMetric =
  | "impressions_maps"
  | "impressions_search"
  | "calls"
  | "website_clicks"
  | "directions";

interface GuardPerformancePoint {
  date: string;
  impressions_maps: number;
  impressions_search: number;
  calls: number;
  website_clicks: number;
  directions: number;
}

interface GuardPerformanceResponse {
  items: GuardPerformancePoint[];
  days: number;
  totals: {
    impressions_maps: number;
    impressions_search: number;
    calls: number;
    website_clicks: number;
    directions: number;
  };
  has_data: boolean;
}

interface GuardChange {
  id: string;
  channel_id: string;
  location_id: string;
  field: string;
  label: string;
  old_value: unknown;
  new_value: unknown;
  source: string;
  detected_at: string;
  acknowledged_at: string | null;
  restored_at: string | null;
  restore_request_id: string | null;
  restorable: boolean;
}

const COPY = {
  en: {
    eyebrow: "LOCAL PRESENCE PROTECTION",
    title: "Sayvors Guard",
    sub: "Monitors your Google Business Profile for unexpected edits and watches Google Places for fake listings using your brand name.",
    tabsAria: "Guard sections",
    tabMonitoring: "Monitoring & edits",
    tabBrand: "Brand protection",
    guardMode: "Guard mode",
    guardModeOn: "ON",
    guardModeOff: "OFF",
    guardModePartial: "{on} of {total} locations monitored",
    guardModeOnTitle: "Guard is on. Your profiles are protected.",
    guardModeOnBody:
      "Every change is recorded and you get an alert. Nothing changes on Google without your approval.",
    guardModeOnTip:
      "Every monitored location is checked twice a day (about every 12 hours) across 28 profile fields.",
    guardModeOnPaused:
      "Locations you paused individually stay paused; resume them below if needed.",
    guardModeOffTitle: "Guard is OFF — what happens",
    guardModeOffBody:
      "Scheduled checks and change alerts are paused for all locations. Existing snapshots and change history are kept; nothing is deleted. Restore requests already created can still be processed, and manual Check now still works for one location.",
    guardModeOffResume:
      "Turn Guard mode back on to resume twice-daily checks.",
    modeTurnedOn: "Guard mode turned on. Twice-daily checks will resume.",
    modeTurnedOff:
      "Guard mode turned off. Scheduled checks are paused; history is kept.",
    guideEyebrow: "BEST USE CASE",
    guideTitle: "When a Google profile edit isn't yours, Guard catches it and helps you undo it",
    guideSub: "Built for multi-branch teams, agencies and shared Google Business Profile access: Guard compares your live Google profile with the last known snapshot and keeps a field-by-field history.",
    useCases: [
      {
        title: "Unauthorized or accidental edit",
        text: "A staff member, agency or shared login changes your hours, phone, description or website. Guard shows exactly what changed — previous value vs current value — on the next check.",
      },
      {
        title: "Silent change from Google's side",
        text: "Google, a customer suggested edit or a data partner updates categories, attributes or hours. You get an alert instead of discovering it from missed calls.",
      },
      {
        title: "Undo before it costs customers",
        text: "Wrong holiday hours or a broken link goes live. Select the change and request a restore; once approved, Sayvors puts the previous value back on Google.",
      },
    ],
    stepsTitle: "Best use case in practice",
    steps: [
      "Guard snapshots every connected location twice a day. The first check saves a silent baseline.",
      "A field changes on Google. On the next check Guard records the exact before → after difference and sends a notification.",
      "Open Change history: acknowledge the alert to keep it on record, or select the restorable change and choose Request restore.",
      "A human approves the request in Approvals. Sayvors then pushes the previous value to Google; anything Google rejects stays visible so you can fix it manually.",
    ],
    fieldsTitle: "What Guard watches",
    fieldsRestorableLabel: "Restore through approval",
    fieldsRestorable:
      "Business name · phone · website · description · primary & additional categories · address, city, region & postal code · regular, special & more hours · service area · attributes · opening date · open/closed status · labels · services",
    fieldsHistoryLabel: "Alert & history only (managed by Google)",
    fieldsHistory:
      "Map pin (latitude & longitude) · Place ID · Maps & review links",
    fieldsPerfLabel: "Performance context",
    fieldsPerf:
      "Latest 7 days of map views, calls, website clicks and directions beside each location.",
    safetyTitle: "Safe by design",
    safety: [
      "Nothing changes on Google from a restore request alone — it waits for a human approval.",
      "A failed check keeps the last good snapshot, shows the error and retries automatically with backoff.",
      "Change history is kept for 365 days; the current snapshot is never pruned.",
    ],
    guideNote:
      "Checks run every 12 hours. Every watched field is alerted and logged; fields marked History only need manual editing on Google.",
    locations: "Monitored locations",
    changes: "Change history",
    viewingLocation: "Viewing: {name}",
    changesFor: "Change history — {name}",
    openLocationPage: "Open location page",
    openLocationPageAria: "Open the Guard page for {name}",
    selectedLocation: "Selected",
    otherOpenTitle: "Open changes on other locations",
    otherOpenHint: "Select a location to review its changes, or open its dedicated page.",
    otherOpenCount: "{n} open",
    viewLocation: "View changes",
    performanceFor: "Performance trend — {name}",
    noLocations: "No Google locations are connected yet.",
    connect: "Connect Google",
    noChanges: "No profile changes detected in the last 90 days.",
    noChangesFor: "No changes detected for {name} in the last 90 days.",
    branch: "Branch",
    seeMore: "See more ({n})",
    showLess: "Show less",
    loading: "Loading…",
    refresh: "Refresh",
    checkNow: "Check now",
    checking: "Checking…",
    monitoringOn: "Monitoring on",
    monitoringOff: "Monitoring paused",
    pause: "Pause monitoring",
    resume: "Resume monitoring",
    lastChecked: "Last checked",
    nextCheck: "Next check",
    openChanges: "Open changes",
    lastError: "Last error",
    never: "Not checked yet",
    performance: "Last 7 days",
    performanceTrend: "Performance trend",
    performanceTrendHint:
      "Daily Google profile metrics already synced for this location. Google reports one day behind.",
    performanceNoData:
      "No daily performance history in this window yet. Metrics appear after the next sync.",
    searchViews: "Search views",
    impressions: "Map views",
    calls: "Calls",
    clicks: "Website clicks",
    directions: "Directions",
    when: "When",
    detectedBy: "Detected by",
    sourceScheduled: "Scheduled check",
    sourceManual: "Manual check (UI)",
    sourceMcp: "MCP check",
    field: "Field",
    previous: "Previous",
    current: "Current",
    status: "Status",
    actions: "Actions",
    open: "Open",
    acknowledged: "Acknowledged",
    restored: "Restored",
    restorable: "Restorable",
    historyOnly: "History only",
    acknowledge: "Acknowledge",
    select: "Select",
    restoreSelected: "Request restore ({n})",
    restoring: "Requesting…",
    restoreHint: "Select restorable changes from one location. A human still has to approve the restore in Approvals before anything changes on Google.",
    restoreRequested: "Restore request created. Approve it in Approvals before Google is changed.",
    openApprovals: "Open Approvals",
    checkDone: "Check complete: {n} field(s) changed.",
    checkFailed: "Check failed.",
    actionFailed: "Action failed.",
    loadFailed: "Could not load Guard status.",
    retry: "Retry",
    noValue: "(empty)",
    restoreLabel: "Restore",
    statusLoading: "Loading changes…",
    competitorChanges: "Competitor changes",
    competitorChangesHint:
      "Detected when saved nearby competitors are refreshed from Google Places — automatically once a day while Guard mode is on, or manually. Ratings, review counts, names, categories, addresses, hours and photos are compared; appearing or removed peers are recorded too.",
    noCompetitorChanges:
      "No competitor changes recorded yet. Click Refresh competitors to fetch nearby peers and start monitoring.",
    refreshCompetitors: "Refresh competitors",
    refreshingCompetitors: "Refreshing…",
    competitorRefreshDone:
      "Refreshed competitors: {n} peer(s) saved, {c} change(s) detected.",
    competitorRefreshFailed: "Could not refresh competitors.",
    competitorRefreshNotConfigured:
      "Competitor refresh is not configured on this server.",
    competitor: "Competitor",
  },
  ar: {
    eyebrow: "حماية حضورك المحلي",
    title: "Sayvors Guard",
    sub: "يراقب ملفك التجاري على Google للتعديلات غير المتوقعة، ويراقب Google Places بحثاً عن قوائم مزيفة تستخدم اسم نشاطك.",
    tabsAria: "أقسام الحارس",
    tabMonitoring: "المراقبة والتعديلات",
    tabBrand: "حماية النشاط",
    guardMode: "وضع الحارس",
    guardModeOn: "مفعّل",
    guardModeOff: "متوقف",
    guardModePartial: "{on} من {total} مواقع مراقبة",
    guardModeOnTitle: "الحارس مفعّل. ملفاتك محمية.",
    guardModeOnBody:
      "كل تغيير يُسجَّل ويصلك تنبيه. ولا يتغير شيء على Google دون موافقتك.",
    guardModeOnTip:
      "يُفحص كل موقع مُراقَب مرتين يوميًا (كل 12 ساعة تقريبًا) عبر 28 حقلًا من حقول الملف.",
    guardModeOnPaused:
      "المواقع التي أوقفتها بشكل فردي تبقى متوقفة؛ استأنفها من الأسفل عند الحاجة.",
    guardModeOffTitle: "الحارس متوقف — ماذا يحدث",
    guardModeOffBody:
      "تتوقف الفحوصات المجدولة وتنبيهات التغييرات لجميع المواقع. تُحفظ اللقطات السابقة وسجل التغييرات كما هي ولا يُحذف شيء. طلبات الاستعادة المنشأة سابقاً يمكن معالجتها، وزر «افحص الآن» اليدوي ما زال يعمل لموقع واحد.",
    guardModeOffResume:
      "أعد تفعيل وضع الحارس لاستئناف الفحص مرتين يومياً.",
    modeTurnedOn: "تم تفعيل وضع الحارس. ستستأنف الفحوصات مرتين يومياً.",
    modeTurnedOff: "تم إيقاف وضع الحارس. الفحوصات المجدولة متوقفة والسجل محفوظ.",
    guideEyebrow: "أفضل حالات الاستخدام",
    guideTitle: "عندما لا يكون تعديل ملف Google منك، يكتشفه الحارس ويساعدك على التراجع عنه",
    guideSub: "مصمّم للفرق متعددة الفروع والوكالات وحسابات Google Business Profile المشتركة: يقارن الحارس ملفك المباشر على Google بآخر نسخة محفوظة ويحفظ سجلاً لكل حقل.",
    useCases: [
      {
        title: "تعديل غير مصرّح به أو بالخطأ",
        text: "يغيّر موظف أو وكالة أو حساب مشترك ساعات العمل أو الهاتف أو الوصف أو الموقع الإلكتروني. يُظهر الحارس ما تغيّر بالضبط — القيمة السابقة مقابل الحالية — في الفحص التالي.",
      },
      {
        title: "تغيير صامت من جهة Google",
        text: "تحدّث Google أو اقتراح تعديل من عميل أو مزوّد بيانات الفئات أو السمات أو الساعات. يصلك تنبيه بدلاً من أن تكتشف ذلك من المكالمات الفائتة.",
      },
      {
        title: "تراجع قبل أن يكلّفك عملاء",
        text: "تُنشر ساعات عطلة خاطئة أو رابط معطّل. حدّد التغيير واطلب استعادته؛ وبعد الموافقة تعيد Sayvors القيمة السابقة إلى Google.",
      },
    ],
    stepsTitle: "أفضل حالة استخدام خطوة بخطوة",
    steps: [
      "يحفظ الحارس نسخة من كل موقع مربوط مرتين يومياً. الفحص الأول خط أساس صامت بلا تنبيه.",
      "يتغيّر حقل على Google. في الفحص التالي يسجّل الحارس الفرق بالضبط (قبل ← بعد) ويرسل إشعاراً.",
      "افتح سجل التغييرات: اطلّع على التنبيه ليبقى في السجل، أو حدّد التغيير القابل للاستعادة واختر طلب استعادة.",
      "يوافق شخص على الطلب في الموافقات. عندها تعيد Sayvors القيمة السابقة إلى Google؛ وأي حقل ترفضه Google يبقى ظاهراً لتعدّله يدوياً.",
    ],
    fieldsTitle: "ماذا يراقب الحارس",
    fieldsRestorableLabel: "استعادة بموافقة",
    fieldsRestorable:
      "اسم النشاط · الهاتف · الموقع الإلكتروني · الوصف · الفئة الأساسية والإضافية · العنوان والمدينة والمنطقة والرمز البريدي · ساعات العمل العادية والخاصة والإضافية · منطقة الخدمة · السمات · تاريخ الافتتاح · حالة الفتح/الإغلاق · التسميات · الخدمات",
    fieldsHistoryLabel: "تنبيه وسجل فقط (تديرها Google)",
    fieldsHistory:
      "دبوس الخريطة (خط العرض وخط الطول) · Place ID · روابط الخرائط والتقييم",
    fieldsPerfLabel: "سياق الأداء",
    fieldsPerf:
      "آخر 7 أيام من مشاهدات الخريطة والمكالمات ونقرات الموقع وطلبات الاتجاه بجانب كل موقع.",
    safetyTitle: "آمن بطبيعته",
    safety: [
      "لا يُعدّل Google بمجرد طلب الاستعادة — ينتظر موافقة بشرية.",
      "الفحص الفاشل يحتفظ بآخر نسخة سليمة ويعرض الخطأ ويعيد المحاولة تلقائياً بفواصل متزايدة.",
      "يبقى سجل التغييرات 365 يوماً، ولا تُحذف النسخة الحالية أبداً.",
    ],
    guideNote:
      "تتم الفحوصات كل 12 ساعة. كل حقل مراقَب يُسجّل ويصلك تنبيه به؛ والحقول المعلّمة «للسجل فقط» تحتاج تعديلاً يدوياً من Google.",
    locations: "المواقع المراقبة",
    changes: "سجل التغييرات",
    viewingLocation: "تعرض الآن: {name}",
    changesFor: "سجل التغييرات — {name}",
    openLocationPage: "صفحة الموقع",
    openLocationPageAria: "فتح صفحة الحارس للموقع {name}",
    selectedLocation: "المحدد",
    otherOpenTitle: "تغييرات مفتوحة في مواقع أخرى",
    otherOpenHint: "اختر موقعاً لتقييم تغييراته، أو افتح صفحته المخصصة.",
    otherOpenCount: "{n} مفتوح",
    viewLocation: "عرض التغييرات",
    performanceFor: "اتجاه الأداء — {name}",
    noLocations: "لم يتم ربط أي موقع Google بعد.",
    connect: "ربط Google",
    noChanges: "لم تُكتشف تغييرات على الملف خلال آخر 90 يوماً.",
    noChangesFor: "لا توجد تغييرات على {name} خلال آخر 90 يوماً.",
    branch: "الفرع",
    seeMore: "عرض المزيد ({n})",
    showLess: "عرض أقل",
    loading: "جارٍ التحميل…",
    refresh: "تحديث",
    checkNow: "افحص الآن",
    checking: "جارٍ الفحص…",
    monitoringOn: "المراقبة مفعّلة",
    monitoringOff: "المراقبة متوقفة",
    pause: "إيقاف المراقبة",
    resume: "استئناف المراقبة",
    lastChecked: "آخر فحص",
    nextCheck: "الفحص التالي",
    openChanges: "تغييرات مفتوحة",
    lastError: "آخر خطأ",
    never: "لم يُفحص بعد",
    performance: "آخر 7 أيام",
    performanceTrend: "اتجاه الأداء",
    performanceTrendHint:
      "مقاييس ملف Google اليومية المتزامنة لهذا الموقع. تُظهر Google البيانات متأخرة بيوم واحد.",
    performanceNoData:
      "لا يوجد سجل أداء يومي في هذه الفترة بعد. تظهر المقاييس بعد المزامنة التالية.",
    searchViews: "مشاهدات البحث",
    impressions: "مشاهدات الخريطة",
    calls: "المكالمات",
    clicks: "نقرات الموقع",
    directions: "طلبات الاتجاه",
    when: "الوقت",
    detectedBy: "اكتُشف عبر",
    sourceScheduled: "فحص مجدول",
    sourceManual: "فحص يدوي (الواجهة)",
    sourceMcp: "فحص عبر MCP",
    field: "الحقل",
    previous: "السابق",
    current: "الحالي",
    status: "الحالة",
    actions: "إجراءات",
    open: "مفتوح",
    acknowledged: "تم الاطلاع",
    restored: "تمت الاستعادة",
    restorable: "قابل للاستعادة",
    historyOnly: "للسجل فقط",
    acknowledge: "تم الاطلاع",
    select: "تحديد",
    restoreSelected: "طلب استعادة ({n})",
    restoring: "جارٍ الطلب…",
    restoreHint: "اختر تغييرات قابلة للاستعادة من موقع واحد. يجب أن يوافق شخص على الاستعادة في الموافقات قبل تغيير Google.",
    restoreRequested: "تم إنشاء طلب الاستعادة. وافق عليه في الموافقات قبل تغيير Google.",
    openApprovals: "فتح الموافقات",
    checkDone: "اكتمل الفحص: تغيّر {n} حقل.",
    checkFailed: "فشل الفحص.",
    actionFailed: "فشل الإجراء.",
    loadFailed: "تعذّر تحميل حالة الحارس.",
    retry: "إعادة المحاولة",
    noValue: "(فارغ)",
    restoreLabel: "استعادة",
    statusLoading: "جارٍ تحميل التغييرات…",
    competitorChanges: "تغييرات المنافسين",
    competitorChangesHint:
      "تُكتشف عند تحديث المنافسين المحفوظين من Google Places — تلقائياً مرة يومياً أثناء تفعيل وضع الحارس، أو يدوياً. تُقارن التقييمات وعدد التقييمات والأسماء والفئات والعناوين وساعات العمل والصور؛ وتُسجّل أيضاً المنافسون الجدد أو المحذوفون.",
    noCompetitorChanges:
      "لا توجد تغييرات مسجّلة على المنافسين بعد. اضغط «تحديث المنافسين» لجلب المنافسين القريبين وبدء المراقبة.",
    refreshCompetitors: "تحديث المنافسين",
    refreshingCompetitors: "جارٍ تحديث المنافسين…",
    competitorRefreshDone:
      "تم تحديث المنافسين: حُفظ {n} منافساً واكتُشف {c} تغيير.",
    competitorRefreshFailed: "تعذّر تحديث المنافسين.",
    competitorRefreshNotConfigured:
      "تحديث المنافسين غير مهيأ على هذا الخادم.",
    competitor: "المنافس",
  },
} as const;

function fmtWhen(value: string | null, never: string, locale: string): string {
  if (!value) return never;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function preview(value: unknown, empty: string): string {
  if (value === null || value === undefined || value === "" || value === "[]" || value === "{}") {
    return empty;
  }
  if (Array.isArray(value)) {
    return value.every((v) => typeof v === "string")
      ? value.join(", ")
      : JSON.stringify(value);
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

type GuardTab = "monitoring" | "brand";

type GuardCopy = (typeof COPY)["en"] | (typeof COPY)["ar"];

/** Documentation-only guide for the Protection → Info tab. */
function GuardGuide({
  copy,
  locale,
}: {
  copy: GuardCopy;
  locale: "en" | "ar";
}) {
  const brandDocs = BRAND_PROTECTION_HOW[locale];
  return (
    <>
    <section
      aria-labelledby="guard-guide-title"
      className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-4 sm:p-5"
    >
      <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
        {copy.guideEyebrow}
      </p>
      <h2
        id="guard-guide-title"
        className="mt-1 text-[15px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[16px]"
      >
        {copy.guideTitle}
      </h2>
      <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
        {copy.guideSub}
      </p>

      <div className="mt-3 grid gap-2.5 md:grid-cols-3">
        {copy.useCases.map((useCase, index) => (
          <article
            key={useCase.title}
            className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3"
          >
            <div className="flex items-center gap-2">
              <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-deep-violet text-[10.5px] font-bold text-white">
                {index + 1}
              </span>
              <h3 className="text-[12.5px] font-bold text-[var(--ui-text)]">
                {useCase.title}
              </h3>
            </div>
            <p className="mt-1.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {useCase.text}
            </p>
          </article>
        ))}
      </div>

      <div className="mt-3 grid gap-2.5 lg:grid-cols-2">
        <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3">
          <h3 className="text-[12.5px] font-bold text-[var(--ui-text)]">
            {copy.stepsTitle}
          </h3>
          <ol className="mt-2 space-y-2">
            {copy.steps.map((step, index) => (
              <li key={step} className="flex gap-2 text-[11.5px] leading-relaxed">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)]/40 text-[10.5px] font-bold text-[var(--ui-text)]">
                  {index + 1}
                </span>
                <span className="text-[var(--ui-ink-2)]">{step}</span>
              </li>
            ))}
          </ol>
        </div>

        <div className="space-y-2.5">
          <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3">
            <h3 className="text-[12.5px] font-bold text-[var(--ui-text)]">
              {copy.fieldsTitle}
            </h3>
            <dl className="mt-2 space-y-2 text-[11.5px] leading-relaxed">
              <div>
                <dt className="font-semibold text-[var(--ui-text)]">
                  {copy.fieldsRestorableLabel}
                </dt>
                <dd className="mt-0.5 text-[var(--ui-ink-2)]">
                  {copy.fieldsRestorable}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-[var(--ui-text)]">
                  {copy.fieldsHistoryLabel}
                </dt>
                <dd className="mt-0.5 text-[var(--ui-ink-2)]">
                  {copy.fieldsHistory}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-[var(--ui-text)]">
                  {copy.fieldsPerfLabel}
                </dt>
                <dd className="mt-0.5 text-[var(--ui-ink-2)]">
                  {copy.fieldsPerf}
                </dd>
              </div>
            </dl>
          </div>

          <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3">
            <h3 className="text-[12.5px] font-bold text-[var(--ui-text)]">
              {copy.safetyTitle}
            </h3>
            <ul className="mt-2 space-y-1.5 text-[11.5px] leading-relaxed">
              {copy.safety.map((item) => (
                <li key={item} className="flex gap-2">
                  <span
                    aria-hidden="true"
                    className="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-emerald-500/10 text-[10px] font-bold text-emerald-700"
                  >
                    ✓
                  </span>
                  <span className="text-[var(--ui-ink-2)]">{item}</span>
                </li>
              ))}
            </ul>
            <p className="mt-2 border-t border-[var(--ui-line)] pt-2 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {copy.guideNote}
            </p>
          </div>
        </div>
      </div>
    </section>
    <section
      aria-labelledby="brand-guide-title"
      className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-4 sm:p-5"
    >
      <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
        {copy.eyebrow}
      </p>
      <h2
        id="brand-guide-title"
        className="mt-1 text-[15px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[16px]"
      >
        {brandDocs.title}
      </h2>
      <div className="mt-3 grid gap-2.5 md:grid-cols-2">
        {brandDocs.steps.map((step, index) => (
          <div
            key={step}
            className="flex gap-2.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3"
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
        {brandDocs.footnote}
      </p>
    </section>
    </>
  );
}

export default function GuardPage({
  initialTab = "monitoring",
  initialChannel = "",
  embedded = false,
  changesOnly = false,
  infoOnly = false,
  docsOnly = false,
  brandShowAlerts = true,
  brandShowGuide = true,
}: {
  initialTab?: GuardTab;
  /** Branch/channel selected from a section deep link. */
  initialChannel?: string;
  embedded?: boolean;
  /** Protection → Branch changes focuses the panel on change history. */
  changesOnly?: boolean;
  /** Protection → Info shows the overview panels without the change history. */
  infoOnly?: boolean;
  /** Protection → Info documentation view: no live data, just the guide. */
  docsOnly?: boolean;
  /** Hide the brand alerts list when Alerts & cases already lists them. */
  brandShowAlerts?: boolean;
  /** Hide the brand how-it-works block when Info already documents it. */
  brandShowGuide?: boolean;
} = {}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const changeFieldLabel = (field: string | undefined, fallback: string): string => {
    const labels: Record<string, string> = locale === "ar"
      ? {
          title: "اسم النشاط",
          primary_category: "الفئة الأساسية",
          additional_categories: "فئات إضافية",
          phone_primary: "الهاتف الأساسي",
          phone_additional: "هاتف إضافي",
          website: "الموقع الإلكتروني",
          open_status: "حالة الفتح/الإغلاق",
          description: "الوصف",
          regular_hours: "ساعات العمل العادية",
          special_hours: "ساعات خاصة",
          more_hours: "ساعات إضافية",
          services: "الخدمات",
          attributes: "الخصائص",
          address_lines: "العنوان",
          labels: "التسميات",
        }
      : {};
    return labels[field || ""] || fallback;
  };
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<GuardTab>(initialTab);
  // Embedded views reuse this component across Protection tabs: keep local
  // state in sync when the shell changes which view it wants to show.
  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);
  const [selectedChannel, setSelectedChannel] = useState<string>(initialChannel);
  const [selectedChanges, setSelectedChanges] = useState<Set<string>>(new Set());
  const [perfDays, setPerfDays] = useState(30);
  const [perfMetric, setPerfMetric] = useState<GuardPerformanceMetric>("impressions_maps");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [approvalUrl, setApprovalUrl] = useState<string | null>(null);
  const [requestedKey, setRequestedKey] = useState(0);
  const [expandedChanges, setExpandedChanges] = useState(false);
  const entitlementsQuery = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
  });
  const brandAllowed =
    entitlementsQuery.data?.features?.brand_protection === true;

  useEffect(() => {
    if (!entitlementsQuery.data || brandAllowed || tab !== "brand") return;
    setTab("monitoring");
    const url = new URL(window.location.href);
    url.searchParams.delete("tab");
    url.hash = "";
    window.history.replaceState({}, "", `${url.pathname}${url.search}`);
  }, [brandAllowed, entitlementsQuery.data, tab]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const fromUrl = params.get("channel");
    if (fromUrl) setSelectedChannel(fromUrl);
    if (params.get("tab") === "brand" || window.location.hash === "#brand-protection") {
      setTab("brand");
    }
    const onHashChange = () => {
      if (window.location.hash === "#brand-protection") setTab("brand");
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const selectTab = useCallback(
    (next: GuardTab) => {
      setTab(next);
      setNotice(null);
      setError(null);
      setApprovalUrl(null);
      const url = new URL(window.location.href);
      url.searchParams.delete("tab");
      url.hash = next === "brand" ? "brand-protection" : "";
      window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
    },
    [],
  );

  const locationsQuery = useQuery({
    queryKey: ["guard", "locations"],
    enabled: !docsOnly,
    staleTime: 30_000,
    queryFn: () =>
      apiFetch("/api/v1/guard/locations?limit=200") as Promise<{
        items: GuardLocation[];
        total: number;
        mode?: GuardMode;
      }>,
  });
  const locations = locationsQuery.data?.items ?? [];
  const mode = locationsQuery.data?.mode;
  const modeEnabled = Boolean(mode?.enabled);

  useEffect(() => {
    if (!locations.length) return;
    if (!selectedChannel || !locations.some((l) => l.channel_id === selectedChannel)) {
      setSelectedChannel(locations[0].channel_id);
    }
  }, [locations, selectedChannel]);

  const changesQuery = useQuery({
    queryKey: ["guard", "changes", selectedChannel, requestedKey],
    enabled: !docsOnly && Boolean(selectedChannel),
    staleTime: 30_000,
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/changes?channel_id=${encodeURIComponent(selectedChannel)}&days=90&limit=100`,
      ) as Promise<{ items: GuardChange[]; total: number }>,
  });
  const changes = changesQuery.data?.items ?? [];
  const competitorChangesQuery = useQuery({
    queryKey: ["guard", "competitor-changes"],
    enabled: !docsOnly,
    staleTime: 30_000,
    queryFn: () =>
      apiFetch(
        "/api/v1/guard/competitor-changes?days=90&limit=50",
      ) as Promise<{ items: GuardCompetitorChange[]; total: number }>,
  });
  const performanceQuery = useQuery({
    queryKey: ["guard", "performance", selectedChannel, perfDays],
    enabled: !docsOnly && Boolean(selectedChannel),
    staleTime: 30_000,
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/performance?channel_id=${encodeURIComponent(selectedChannel)}&days=${perfDays}`,
      ) as Promise<GuardPerformanceResponse>,
  });
  const performanceHistory = performanceQuery.data;
  const performancePoints = performanceHistory?.items ?? [];
  const perfValues = performancePoints.map((point) => Number(point[perfMetric] || 0));
  const perfMax = Math.max(1, ...perfValues);
  const competitorChanges = competitorChangesQuery.data?.items ?? [];
  const selectedLocation = useMemo(
    () => locations.find((l) => l.channel_id === selectedChannel) ?? null,
    [locations, selectedChannel],
  );
  const otherOpenLocations = useMemo(
    () =>
      locations.filter(
        (l) => l.channel_id !== selectedChannel && Number(l.open_changes || 0) > 0,
      ),
    [locations, selectedChannel],
  );

  useEffect(() => {
    setSelectedChanges(new Set());
    setNotice(null);
    setApprovalUrl(null);
    setExpandedChanges(false);
  }, [selectedChannel]);

  const reload = useCallback(() => {
    setRequestedKey((n) => n + 1);
    void queryClient.invalidateQueries({ queryKey: ["guard"] });
  }, [queryClient]);

  const runAction = useCallback(
    async (key: string, action: () => Promise<void>, success?: string) => {
      setBusy(key);
      setError(null);
      setNotice(null);
      setApprovalUrl(null);
      try {
        await action();
        if (success) setNotice(success);
        reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : copy.actionFailed);
      } finally {
        setBusy(null);
      }
    },
    [copy.actionFailed, reload],
  );

  const toggleGuardMode = (enabled: boolean) =>
    runAction(
      "guard-mode",
      async () => {
        await apiFetch("/api/v1/guard/mode", {
          method: "PATCH",
          body: JSON.stringify({ enabled }),
        });
      },
      enabled ? copy.modeTurnedOn : copy.modeTurnedOff,
    );

  const toggleMonitoring = (loc: GuardLocation) =>
    runAction(
      `monitor-${loc.channel_id}`,
      async () => {
        await apiFetch(
          `/api/v1/guard/locations/${encodeURIComponent(loc.channel_id)}`,
          {
            method: "PATCH",
            body: JSON.stringify({ monitor_enabled: !loc.monitor_enabled }),
          },
        );
      },
    );

  const checkNow = (loc: GuardLocation) =>
    runAction(
      `check-${loc.channel_id}`,
      async () => {
        const out = (await apiFetch(
          `/api/v1/guard/locations/${encodeURIComponent(loc.channel_id)}/check`,
          { method: "POST" },
        )) as { changed?: number };
        setNotice(copy.checkDone.replace("{n}", String(out.changed ?? 0)));
      },
    );

  const acknowledge = (changeId: string) =>
    runAction(`ack-${changeId}`, async () => {
      await apiFetch("/api/v1/guard/changes/acknowledge", {
        method: "POST",
        body: JSON.stringify({ change_ids: [changeId] }),
      });
    });

  const toggleChange = (id: string) =>
    setSelectedChanges((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const refreshCompetitors = () =>
    runAction("refresh-competitors", async () => {
      const out = (await apiFetch("/api/v1/guard/competitors/refresh", {
        method: "POST",
      })) as {
        configured?: boolean;
        inserted?: number;
        changes?: number;
        reason?: string | null;
      };
      if (!out.configured) {
        throw new Error(out.reason || copy.competitorRefreshNotConfigured);
      }
      if (out.reason) {
        throw new Error(`${copy.competitorRefreshFailed} ${out.reason}`);
      }
      setNotice(
        copy.competitorRefreshDone
          .replace("{n}", String(out.inserted ?? 0))
          .replace("{c}", String(out.changes ?? 0)),
      );
    });

  const requestRestore = () =>
    runAction(
      "restore",
      async () => {
        const ids = [...selectedChanges];
        if (!ids.length) return;
        const out = (await apiFetch("/api/v1/guard/restore", {
          method: "POST",
          body: JSON.stringify({ change_ids: ids }),
        })) as { request_id: string; approvals_url: string };
        setSelectedChanges(new Set());
        setApprovalUrl(out.approvals_url || `/dashboard/approvals/${out.request_id}`);
        setNotice(copy.restoreRequested);
      },
    );

  const perf = selectedLocation?.performance?.available
    ? selectedLocation.performance.totals
    : null;
  const perfMetricOptions: { key: GuardPerformanceMetric; label: string }[] = [
    { key: "impressions_maps", label: copy.impressions },
    { key: "impressions_search", label: copy.searchViews },
    { key: "calls", label: copy.calls },
    { key: "website_clicks", label: copy.clicks },
    { key: "directions", label: copy.directions },
  ];

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        {!embedded ? (
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
                {copy.eyebrow}
              </p>
              <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[24px]">
                {copy.title}
              </h1>
              <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:text-[13px]">
                {copy.sub}
              </p>
            </div>
            {!docsOnly && (
            <button
              type="button"
              onClick={reload}
              disabled={locationsQuery.isFetching || changesQuery.isFetching}
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-50"
            >
              {copy.refresh}
            </button>
            )}
          </div>
        ) : (
          <div className="flex items-center justify-between gap-3">
            {changesOnly ? (
              <Link
                href="/dashboard/protection?tab=alertsCases"
                className="text-[12px] font-bold text-deep-violet hover:underline"
              >
                ← {locale === "ar" ? "رجوع" : "Back"}
              </Link>
            ) : (
              <span />
            )}
            {!docsOnly && (
            <button
              type="button"
              onClick={reload}
              disabled={locationsQuery.isFetching || changesQuery.isFetching}
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-50"
            >
              {copy.refresh}
            </button>
            )}
          </div>
        )}

        {!embedded && (
        <div
          role="tablist"
          aria-label={copy.tabsAria}
          className="inline-flex w-full flex-wrap gap-1 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-1 sm:w-auto"
        >
          <button
            type="button"
            role="tab"
            id="guard-tab-monitoring"
            aria-selected={tab === "monitoring"}
            aria-controls="guard-panel-monitoring"
            onClick={() => selectTab("monitoring")}
            className={`rounded-[8px] px-3 py-1.5 text-[12px] font-bold transition ${
              tab === "monitoring"
                ? "bg-deep-violet text-white"
                : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
            }`}
          >
            {copy.tabMonitoring}
          </button>
          {brandAllowed && (
            <button
              type="button"
              role="tab"
              id="guard-tab-brand"
              aria-selected={tab === "brand"}
              aria-controls="guard-panel-brand"
              onClick={() => selectTab("brand")}
              className={`rounded-[8px] px-3 py-1.5 text-[12px] font-bold transition ${
                tab === "brand"
                  ? "bg-deep-violet text-white"
                  : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
              }`}
            >
              {copy.tabBrand}
            </button>
          )}
        </div>
        )}

        {!docsOnly && tab === "brand" && brandAllowed ? (
          <div
            id="guard-panel-brand"
            role="tabpanel"
            aria-labelledby="guard-tab-brand"
            className="space-y-4"
          >
            <GuardBrandProtection
              showAlerts={brandShowAlerts}
              showGuide={brandShowGuide}
            />
          </div>
        ) : (
          <div
            id="guard-panel-monitoring"
            role="tabpanel"
            aria-labelledby="guard-tab-monitoring"
            className="space-y-4"
          >
        {docsOnly && <GuardGuide copy={copy} locale={locale === "ar" ? "ar" : "en"} />}
        {!docsOnly && !changesOnly && mode && (
          <section
            aria-label={copy.guardMode}
            className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-[15px] font-bold text-[var(--ui-text)]">
                  {copy.guardMode}
                </h2>
                <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">
                  {modeEnabled
                    ? copy.guardModePartial
                        .replace("{on}", String(mode.monitored_locations))
                        .replace("{total}", String(mode.total_locations))
                    : `${copy.guardModeOff} · ${mode.total_locations} location(s)`}
                </p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={modeEnabled}
                aria-label={copy.guardMode}
                disabled={busy !== null}
                onClick={() => void toggleGuardMode(!modeEnabled)}
                className={`inline-flex h-8 items-center gap-2 rounded-[8px] border px-2.5 text-[11px] font-bold transition disabled:opacity-50 ${
                  modeEnabled
                    ? "border-deep-violet/30 bg-deep-violet/[0.06] text-deep-violet dark:text-violet-soft"
                    : "border-[var(--ui-line)] bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition ${
                    modeEnabled ? "bg-deep-violet" : "bg-ink/25 dark:bg-fog/25"
                  }`}
                >
                  <span
                    className={`inline-block h-3 w-3 rounded-full bg-white transition ${
                      modeEnabled ? "translate-x-3.5" : "translate-x-0.5"
                    }`}
                  />
                </span>
                {modeEnabled ? copy.guardModeOn : copy.guardModeOff}
              </button>
            </div>
            <div
              className={`mt-2.5 rounded-[8px] border p-3 ${
                modeEnabled
                  ? "border-emerald-200 bg-emerald-50/60"
                  : "border-amber-200 bg-amber-50/60"
              }`}
            >
              <p
                className={`flex items-center gap-1.5 text-[12px] font-bold ${
                  modeEnabled ? "text-emerald-800" : "text-amber-900"
                }`}
              >
                {modeEnabled ? copy.guardModeOnTitle : copy.guardModeOffTitle}
                {modeEnabled && (
                  <span
                    role="note"
                    tabIndex={0}
                    title={copy.guardModeOnTip}
                    aria-label={copy.guardModeOnTip}
                    className="inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full border border-current/40 text-[9px] font-bold"
                  >
                    i
                  </span>
                )}
              </p>
              <p className="mt-0.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {modeEnabled ? copy.guardModeOnBody : copy.guardModeOffBody}
              </p>
              {modeEnabled && !mode.all_locations_enabled && (
                <p className="mt-1 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                  {copy.guardModeOnPaused}
                </p>
              )}
              {!modeEnabled && (
                <p className="mt-1 text-[11px] font-semibold leading-relaxed text-amber-900">
                  {copy.guardModeOffResume}
                </p>
              )}
            </div>
          </section>
        )}

        {notice && (
          <div role="status" className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] font-semibold text-emerald-700">
            {notice}
            {approvalUrl && (
              <Link href={approvalUrl} className="ms-2 underline">
                {copy.openApprovals} →
              </Link>
            )}
          </div>
        )}
        {error && (
          <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700">
            {error}
          </p>
        )}

        {!docsOnly && (locationsQuery.isPending ? (
          <div className="h-40 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-label={copy.loading} />
        ) : locationsQuery.isError ? (
          <div className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] text-red-700">
            {copy.loadFailed}{" "}
            <button type="button" onClick={() => void locationsQuery.refetch()} className="font-bold underline">
              {copy.retry}
            </button>
          </div>
        ) : locations.length === 0 ? (
          <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
            <p className="text-[14px] font-semibold text-[var(--ui-text)]">{copy.noLocations}</p>
            <Link href="/dashboard/locations" className="mt-3 inline-block rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white">
              {copy.connect}
            </Link>
          </div>
        ) : (
          <>
            {!changesOnly && (
            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
              <h2 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.locations}</h2>
              <div className="mt-2 grid gap-2.5 md:grid-cols-2">
                {locations.map((loc) => {
                  const active = loc.channel_id === selectedChannel;
                  return (
                    <div
                      key={loc.channel_id}
                      className={`relative rounded-[8px] border p-3 transition ${
                        active
                          ? "border-deep-violet bg-deep-violet/[0.06] shadow-[inset_3px_0_0_0_var(--color-deep-violet,#3d1d6e)]"
                          : "border-[var(--ui-line)] bg-[var(--ui-surface)] hover:border-[var(--ui-line-strong)]"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setSelectedChannel(loc.channel_id)}
                          aria-pressed={active}
                          className="min-w-0 text-start"
                        >
                          <p className="flex flex-wrap items-center gap-1.5 text-[13px] font-bold text-[var(--ui-text)]">
                            <span className="truncate">{loc.name}</span>
                            {active && (
                              <span className="shrink-0 rounded-full bg-deep-violet px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-wide text-white">
                                {copy.selectedLocation}
                              </span>
                            )}
                          </p>
                          <p className="mt-0.5 truncate font-sans text-[10.5px] text-[var(--ui-ink-2)]">
                            {loc.location_id}
                          </p>
                        </button>
                        <span
                          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            loc.monitor_enabled
                              ? "bg-emerald-500/10 text-emerald-700"
                              : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                          }`}
                        >
                          {loc.monitor_enabled ? copy.monitoringOn : copy.monitoringOff}
                        </span>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] text-[var(--ui-ink-2)]">
                        <span>
                          {copy.lastChecked}: {fmtWhen(loc.last_checked_at, copy.never, locale)}
                        </span>
                        <span>
                          {copy.openChanges}: <strong className="text-[var(--ui-text)]">{loc.open_changes}</strong>
                        </span>
                      </div>
                      {loc.last_error && (
                        <p className="mt-1.5 line-clamp-2 text-[11px] text-red-600">
                          {copy.lastError}: {loc.last_error}
                        </p>
                      )}
                      <div className="mt-2.5 flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void checkNow(loc)}
                          className="rounded-[8px] bg-deep-violet px-2.5 py-1.5 text-[11px] font-semibold text-white disabled:opacity-50"
                        >
                          {busy === `check-${loc.channel_id}` ? copy.checking : copy.checkNow}
                        </button>
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void toggleMonitoring(loc)}
                          className="rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--ui-text)] disabled:opacity-50"
                        >
                          {loc.monitor_enabled ? copy.pause : copy.resume}
                        </button>
                        <Link
                          href={`/dashboard/guard/locations/${encodeURIComponent(loc.channel_id)}`}
                          aria-label={copy.openLocationPageAria.replace("{name}", loc.name)}
                          className="ms-auto rounded-[8px] border border-deep-violet/30 bg-deep-violet/5 px-2.5 py-1.5 text-[11px] font-bold text-deep-violet transition hover:bg-deep-violet/10"
                        >
                          {copy.openLocationPage} →
                        </Link>
                      </div>
                    </div>
                  );
                })}
              </div>

              {selectedLocation && (
                <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 border-t border-[var(--ui-line)] pt-2.5 text-[11px] text-[var(--ui-ink-2)]">
                  <span className="font-bold text-deep-violet">
                    {copy.viewingLocation.replace("{name}", selectedLocation.name)}
                  </span>
                  <span>
                    {copy.nextCheck}: {fmtWhen(selectedLocation.next_check_at, copy.never, locale)}
                  </span>
                  {perf && (
                    <>
                      <span>{copy.performance}:</span>
                      <span>{copy.impressions} {perf.impressions_maps ?? 0}</span>
                      <span>{copy.calls} {perf.calls ?? 0}</span>
                      <span>{copy.clicks} {perf.website_clicks ?? 0}</span>
                      <span>{copy.directions} {perf.directions ?? 0}</span>
                    </>
                  )}
                </div>
              )}
            </section>
            )}

            {!changesOnly && (
            <section
              id="guard-performance"
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                    {copy.performanceTrend}
                  </h2>
                  <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                    {selectedLocation && (
                      <span className="me-1.5 font-bold text-deep-violet">
                        {selectedLocation.name} ·
                      </span>
                    )}
                    {copy.performanceTrendHint}
                  </p>
                </div>
                <div className="flex items-center gap-1" role="group" aria-label={copy.performanceTrend}>
                  {[7, 30, 90].map((days) => (
                    <button
                      key={days}
                      type="button"
                      onClick={() => setPerfDays(days)}
                      aria-pressed={perfDays === days}
                      className={`rounded-[8px] border px-2 py-1 text-[10.5px] font-semibold transition ${
                        perfDays === days
                          ? "border-deep-violet bg-deep-violet text-white"
                          : "border-[var(--ui-line)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                      }`}
                    >
                      {locale === "ar" ? `${days} يوم` : `${days}d`}
                    </button>
                  ))}
                </div>
              </div>
              <div className="mt-2.5 flex flex-wrap gap-1.5" role="group" aria-label={copy.performanceTrend}>
                {perfMetricOptions.map((option) => (
                  <button
                    key={option.key}
                    type="button"
                    onClick={() => setPerfMetric(option.key)}
                    aria-pressed={perfMetric === option.key}
                    className={`rounded-full border px-2.5 py-1 text-[10.5px] font-semibold transition ${
                      perfMetric === option.key
                        ? "border-deep-violet/40 bg-deep-violet/10 text-deep-violet"
                        : "border-[var(--ui-line)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                    }`}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
              {performanceQuery.isPending ? (
                <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">{copy.statusLoading}</p>
              ) : performanceQuery.isError ? (
                <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
                  {copy.loadFailed}{" "}
                  <button
                    type="button"
                    onClick={() => void performanceQuery.refetch()}
                    className="font-bold underline"
                  >
                    {copy.retry}
                  </button>
                </div>
              ) : !performanceHistory?.has_data ? (
                <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
                  {copy.performanceNoData}
                </p>
              ) : (
                <div className="mt-3">
                  <div
                    className="flex h-24 items-end gap-[2px] rounded-[8px] bg-[var(--ui-sunken)] p-2"
                    role="img"
                    aria-label={`${copy.performanceTrend}: ${perfMetricOptions.find((o) => o.key === perfMetric)?.label ?? ""}`}
                  >
                    {performancePoints.map((point, index) => {
                      const value = Number(point[perfMetric] || 0);
                      const pct = Math.max(2, Math.round((value / perfMax) * 100));
                      return (
                        <div
                          key={point.date}
                          title={`${point.date}: ${value}`}
                          className={`flex-1 rounded-t-[2px] ${
                            index === performancePoints.length - 1
                              ? "bg-deep-violet"
                              : "bg-deep-violet/65"
                          }`}
                          style={{ height: `${value > 0 ? pct : 2}%` }}
                        />
                      );
                    })}
                  </div>
                  <div className="mt-1.5 flex flex-wrap justify-between gap-2 text-[10.5px] text-[var(--ui-ink-2)]">
                    <span>{performancePoints[0]?.date}</span>
                    <span>
                      {perfMetricOptions.find((o) => o.key === perfMetric)?.label}:{" "}
                      {performanceHistory?.totals[perfMetric] ?? 0}
                    </span>
                    <span>{performancePoints[performancePoints.length - 1]?.date}</span>
                  </div>
                </div>
              )}
            </section>
            )}

            {!docsOnly && !infoOnly && (
            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                    {selectedLocation
                      ? copy.changesFor.replace("{name}", selectedLocation.name)
                      : copy.changes}
                  </h2>
                  <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                    {changesOnly && selectedLocation
                      ? `${copy.branch}: ${selectedLocation.name}`
                      : copy.restoreHint}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {changesOnly && locations.length > 1 && (
                    <label className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--ui-ink-2)]">
                      {copy.branch}
                      <select
                        value={selectedChannel}
                        onChange={(e) => setSelectedChannel(e.target.value)}
                        className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 py-1.5 text-[11.5px] text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                      >
                        {locations.map((loc) => (
                          <option key={loc.channel_id} value={loc.channel_id}>
                            {loc.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {selectedLocation && (
                    <Link
                      href={
                        changesOnly
                          ? `/dashboard/protection?tab=branchChanges&branch=${encodeURIComponent(
                              selectedLocation.channel_id,
                            )}`
                          : `/dashboard/guard/locations/${encodeURIComponent(
                              selectedLocation.channel_id,
                            )}`
                      }
                      className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-bold text-deep-violet transition hover:bg-[var(--ui-sunken)]"
                    >
                      {copy.openLocationPage} →
                    </Link>
                  )}
                  <button
                    type="button"
                    disabled={selectedChanges.size === 0 || busy !== null}
                    onClick={() => void requestRestore()}
                    className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-semibold text-white disabled:opacity-40"
                  >
                    {busy === "restore"
                      ? copy.restoring
                      : copy.restoreSelected.replace("{n}", String(selectedChanges.size))}
                  </button>
                </div>
              </div>

              {changesQuery.isPending ? (
                <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">{copy.statusLoading}</p>
              ) : changesQuery.isError ? (
                <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
                  {copy.loadFailed}{" "}
                  <button type="button" onClick={() => void changesQuery.refetch()} className="font-bold underline">
                    {copy.retry}
                  </button>
                </div>
              ) : changes.length === 0 ? (
                <div className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-4 py-6 text-center">
                  <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">
                    {selectedLocation
                      ? copy.noChangesFor.replace("{name}", selectedLocation.name)
                      : copy.noChanges}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--ui-ink-2)]">
                    {copy.monitoringOn}
                  </p>
                  {otherOpenLocations.length > 0 && (
                    <div className="mt-3 rounded-[8px] border border-deep-violet/25 bg-[var(--ui-surface)] p-3 text-start">
                      <p className="text-[11.5px] font-bold text-[var(--ui-text)]">
                        {copy.otherOpenTitle}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[var(--ui-ink-2)]">
                        {copy.otherOpenHint}
                      </p>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {otherOpenLocations.map((loc) => (
                          <button
                            key={loc.channel_id}
                            type="button"
                            onClick={() => setSelectedChannel(loc.channel_id)}
                            className="inline-flex items-center gap-1.5 rounded-full border border-deep-violet/30 bg-deep-violet/5 px-2.5 py-1 text-[11px] font-bold text-deep-violet transition hover:bg-deep-violet/10"
                          >
                            <span>{loc.name}</span>
                            <span className="rounded-full bg-deep-violet px-1.5 py-0.5 text-[9.5px] font-bold text-white">
                              {copy.otherOpenCount.replace(
                                "{n}",
                                String(loc.open_changes),
                              )}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[760px] border-collapse text-start text-[11.5px]">
                    <thead>
                      <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                        <th className="px-2 py-2 text-start">{copy.select}</th>
                        <th className="px-2 py-2 text-start">{copy.when}</th>
                        <th className="px-2 py-2 text-start">{copy.field}</th>
                        <th className="px-2 py-2 text-start">{copy.previous}</th>
                        <th className="px-2 py-2 text-start">{copy.current}</th>
                        <th className="px-2 py-2 text-start">{copy.status}</th>
                        <th className="px-2 py-2 text-start">{copy.actions}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(changesOnly && !expandedChanges ? changes.slice(0, 1) : changes).map((change) => {
                        const canRestore =
                          change.restorable && !change.restored_at;
                        const status = change.restored_at
                          ? copy.restored
                          : change.acknowledged_at
                            ? copy.acknowledged
                            : change.restorable
                              ? copy.restorable
                              : copy.historyOnly;
                        return (
                          <tr key={change.id} className="border-b border-[var(--ui-line)]/70 last:border-0">
                            <td className="px-2 py-2.5 align-top">
                              <input
                                type="checkbox"
                                aria-label={`${copy.select} ${changeFieldLabel(change.field, change.label)} ${change.id}`}
                                checked={selectedChanges.has(change.id)}
                                disabled={!canRestore}
                                onChange={() => toggleChange(change.id)}
                              />
                            </td>
                            <td className="whitespace-nowrap px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                              <span className="block">
                                {fmtWhen(change.detected_at, copy.never, locale)}
                              </span>
                              <span className="mt-0.5 block text-[10px]">
                                {copy.detectedBy}:{" "}
                                {change.source === "manual"
                                  ? copy.sourceManual
                                  : change.source === "mcp"
                                    ? copy.sourceMcp
                                    : copy.sourceScheduled}
                              </span>
                            </td>
                            <td className="px-2 py-2.5 align-top font-semibold text-[var(--ui-text)]">
                              {changeFieldLabel(change.field, change.label)}
                            </td>
                            <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-ink-2)]" dir="auto">
                              {formatGuardValue(
                                change.field,
                                change.old_value,
                                locale,
                              ) || copy.noValue}
                            </td>
                            <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-text)]" dir="auto">
                              {formatGuardValue(
                                change.field,
                                change.new_value,
                                locale,
                              ) || copy.noValue}
                            </td>
                            <td className="whitespace-nowrap px-2 py-2.5 align-top">
                              <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                                {status}
                              </span>
                            </td>
                            <td className="px-2 py-2.5 align-top">
                              {!change.acknowledged_at && !change.restored_at && (
                                <button
                                  type="button"
                                  disabled={busy !== null}
                                  onClick={() => void acknowledge(change.id)}
                                  className="rounded-[8px] border border-[var(--ui-line)] px-2 py-1 text-[10.5px] font-semibold text-[var(--ui-text)] disabled:opacity-50"
                                >
                                  {copy.acknowledge}
                                </button>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  {changesOnly && changes.length > 1 && (
                    <div className="mt-3 flex justify-center">
                      <button
                        type="button"
                        onClick={() => setExpandedChanges((v) => !v)}
                        className="rounded-[8px] border border-deep-violet/30 bg-deep-violet/5 px-3 py-1.5 text-[11.5px] font-bold text-deep-violet transition hover:bg-deep-violet/10"
                      >
                        {expandedChanges
                          ? copy.showLess
                          : copy.seeMore.replace("{n}", String(changes.length - 1))}
                      </button>
                    </div>
                  )}
                </div>
              )}
            </section>
            )}

            {!changesOnly && (
            <section
              id="competitor-changes"
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                    {copy.competitorChanges}
                  </h2>
                  <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                    {copy.competitorChangesHint}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void refreshCompetitors()}
                  className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-50"
                >
                  {busy === "refresh-competitors"
                    ? copy.refreshingCompetitors
                    : copy.refreshCompetitors}
                </button>
              </div>
              {competitorChangesQuery.isPending ? (
                <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">
                  {copy.statusLoading}
                </p>
              ) : competitorChangesQuery.isError ? (
                <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
                  {copy.loadFailed}{" "}
                  <button
                    type="button"
                    onClick={() => void competitorChangesQuery.refetch()}
                    className="font-bold underline"
                  >
                    {copy.retry}
                  </button>
                </div>
              ) : competitorChanges.length === 0 ? (
                <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
                  {copy.noCompetitorChanges}
                </p>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[620px] border-collapse text-start text-[11.5px]">
                    <thead>
                      <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                        <th className="px-2 py-2 text-start">{copy.when}</th>
                        <th className="px-2 py-2 text-start">{copy.competitor}</th>
                        <th className="px-2 py-2 text-start">{copy.field}</th>
                        <th className="px-2 py-2 text-start">{copy.previous}</th>
                        <th className="px-2 py-2 text-start">{copy.current}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {competitorChanges.map((row) => (
                        <tr
                          key={row.id}
                          className="border-b border-[var(--ui-line)]/70 last:border-0"
                        >
                          <td className="whitespace-nowrap px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                            {fmtWhen(row.detected_at, copy.never, locale)}
                          </td>
                          <td className="px-2 py-2.5 align-top font-semibold text-[var(--ui-text)]">
                            {row.competitor_name}
                          </td>
                          <td className="px-2 py-2.5 align-top text-[var(--ui-text)]">
                            {row.label}
                          </td>
                          <td className="max-w-[200px] break-words px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                            {preview(row.old_value, copy.noValue)}
                          </td>
                          <td className="max-w-[200px] break-words px-2 py-2.5 align-top text-[var(--ui-text)]">
                            {preview(row.new_value, copy.noValue)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
            )}
          </>
        ))}

        {!embedded && !changesOnly && (
        <GuardGuide copy={copy} locale={locale === "ar" ? "ar" : "en"} />
        )}
          </div>
        )}
      </div>
    </div>
  );
}
