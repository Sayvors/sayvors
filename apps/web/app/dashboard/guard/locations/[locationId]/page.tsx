"use client";

import { type ReactNode, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { formatGuardValue } from "@/lib/guard-format";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardLocationDetail {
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
  has_snapshot: boolean;
  fields?: Record<string, unknown> | null;
  performance?: {
    available?: boolean;
    totals?: Record<string, number>;
  } | null;
}

interface GuardChangeRow {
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

interface GuardAlertRow {
  id: string;
  alert_type: string;
  status: string;
  place_id: string;
  channel_id: string | null;
  listing_name: string | null;
  address: string | null;
  severity: string;
  first_seen_at: string;
  last_seen_at: string;
  detected_value: Record<string, unknown>;
  expected_value: Record<string, unknown>;
}

interface PerformancePoint {
  date: string;
  impressions_maps: number;
  impressions_search: number;
  calls: number;
  website_clicks: number;
  directions: number;
}

interface WhitelistRow {
  id: string;
  channel_id: string | null;
  place_id: string;
  source: string;
  validation_status?: string;
  is_active: boolean;
}

const ATTR_LABELS: Record<string, string> = {
  url_facebook: "Facebook",
  url_instagram: "Instagram",
  url_linkedin: "LinkedIn",
  url_twitter: "X / Twitter",
  url_youtube: "YouTube",
  url_tiktok: "TikTok",
};

const FIELD_LABELS: Record<string, string> = {
  additional_categories: "Additional categories",
  can_reopen: "Can reopen",
  new_review_url: "New review URL",
  region_code: "Region code",
  store_code: "Store code",
};

const ALERT_LABELS: Record<string, string> = {
  DATA_TAMPERED: "Unauthorized edit",
  FAKE_LISTING: "Fake listing",
  DUPLICATE_LISTING: "Duplicate listing",
  REVIEW_ANOMALY: "Review anomaly",
  LOOKALIKE_DOMAIN: "Lookalike website",
  WEBSITE_IMPERSONATION: "Website impersonation",
  UNAUTHORIZED_AGENT_SITE: "Unauthorized agent site",
  UNEXPECTED_SUBDOMAIN: "Unexpected subdomain",
};

const COPY = {
  en: {
    back: "Back to Guard",
    eyebrow: "GUARD LOCATION",
    loading: "Loading location…",
    loadFailed: "Could not load this location.",
    retry: "Retry",
    refresh: "Refresh",
    checkNow: "Check now",
    checking: "Checking…",
    pause: "Pause monitoring",
    resume: "Resume monitoring",
    monitoringOn: "Monitoring on",
    monitoringOff: "Monitoring paused",
    connected: "Google connection active",
    connectionStatus: "Google connection",
    googleBusiness: "Google Business Profile",
    brandProtection: "Open Brand protection →",
    openChanges: "Open changes",
    totalChanges: "Changes (365d)",
    lastChecked: "Last checked",
    nextCheck: "Next check",
    lastChanged: "Last change",
    never: "Not checked yet",
    noChangesYet: "No changes recorded yet",
    notScheduled: "Not scheduled",
    openLocationAria: "Location actions",
    errorLabel: "Last error",
    failures: "{n} consecutive failure(s)",
    officialBranch: "Official branch",
    branchValid: "Verified on Google",
    branchNotFound: "Not found on Google",
    branchMoved: "Moved on Google",
    branchUnchecked: "Not validated yet",
    branchMissing: "Not in official branches",
    profileTitle: "Current profile snapshot",
    profileHint:
      "The latest saved Google Business Profile values Guard compares against on every check.",
    profileEmpty:
      "No snapshot saved yet. Run Check now to save the first baseline for this location.",
    showAllFields: "More saved fields ({n})",
    noValue: "(empty)",
    groupOverview: "Overview",
    groupContact: "Contact & location",
    groupHours: "Hours",
    groupServices: "Services & attributes",
    groupGoogle: "Google details",
    businessName: "Business name",
    primaryCategory: "Primary category",
    additionalCategories: "Additional categories",
    openStatus: "Open / closed status",
    openStatusOpen: "Open",
    openStatusClosed: "Closed",
    openStatusClosedTemporarily: "Temporarily closed",
    severityHigh: "High",
    severityMedium: "Medium",
    severityLow: "Low",
    alertReported: "Reported",
    alertResolved: "Resolved",
    alertIgnored: "Ignored",
    openingDate: "Opening date",
    description: "Description",
    showMore: "Show more",
    showLess: "Show less",
    primaryPhone: "Primary phone",
    additionalPhone: "Additional phone",
    websiteLabel: "Website",
    addressLabel: "Address",
    cityLabel: "City",
    regionLabel: "Region",
    postalCodeLabel: "Postal code",
    serviceAreaLabel: "Service area",
    regularHours: "Regular hours",
    specialHours: "Special hours",
    moreHours: "More hours",
    labelsLabel: "Labels",
    servicesLabel: "Services",
    attributesLabel: "Attributes",
    placeIdLabel: "Place ID",
    mapsUrlLabel: "Google Maps",
    coordinatesLabel: "Coordinates",
    storeCodeLabel: "Store code",
    canReopenLabel: "Can reopen",
    regionCodeLabel: "Region code",
    newReviewUrlLabel: "New review URL",
    allDay: "Open 24 hours",
    closedLabel: "Closed",
    openMaps: "Open in Google Maps ↗",
    notProvided: "Not provided",
    yes: "Yes",
    no: "No",
    changesTitle: "Change history",
    changesHint:
      "Every detected field change for this location, newest first. Changes are kept for 365 days; the current snapshot is never pruned.",
    changesLoading: "Loading changes…",
    noChanges: "No profile changes detected for this location in the last 365 days.",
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
    select: "Select",
    open: "Open",
    acknowledged: "Acknowledged",
    restored: "Restored",
    restorable: "Restorable",
    historyOnly: "History only",
    acknowledge: "Acknowledge",
    restoreSelected: "Request restore ({n})",
    restoring: "Requesting…",
    restoreHint:
      "Select restorable changes above. A human still has to approve the restore in Approvals before anything changes on Google.",
    restoreRequested:
      "Restore request created. Approve it in Approvals before Google is changed.",
    openApprovals: "Open Approvals",
    actionFailed: "Action failed.",
    checkDone: "Check complete: {n} field(s) changed.",
    alertsTitle: "Brand protection alerts for this location",
    alertsHint:
      "Fake-listing, unauthorized-edit, duplicate, review and website alerts linked to this branch.",
    alertsLoading: "Loading alerts…",
    noAlerts: "No brand protection alerts for this location.",
    openBrandProtection: "Open Brand protection",
    reportGuide: "Open report guide →",
    severity: "Severity",
    alertStatus: "Status",
    noAlertDetails: "No field detail recorded.",
    performanceTitle: "Performance trend",
    performanceHint:
      "Daily Google profile metrics already synced for this location. Google reports one day behind.",
    performanceNoData:
      "No daily performance history in this window yet. Metrics appear after the next sync.",
    performanceLoading: "Loading performance…",
    impressions: "Map views",
    searchViews: "Search views",
    calls: "Calls",
    clicks: "Website clicks",
    directions: "Directions",
  },
  ar: {
    back: "العودة إلى الحارس",
    eyebrow: "موقع الحارس",
    loading: "جارٍ تحميل الموقع…",
    loadFailed: "تعذّر تحميل هذا الموقع.",
    retry: "إعادة المحاولة",
    refresh: "تحديث",
    checkNow: "افحص الآن",
    checking: "جارٍ الفحص…",
    pause: "إيقاف المراقبة",
    resume: "استئناف المراقبة",
    monitoringOn: "المراقبة مفعّلة",
    monitoringOff: "المراقبة متوقفة",
    connected: "اتصال Google نشط",
    connectionStatus: "اتصال Google",
    googleBusiness: "ملف Google التجاري",
    brandProtection: "فتح حماية العلامة ←",
    openChanges: "تغييرات مفتوحة",
    totalChanges: "التغييرات (365 يوماً)",
    lastChecked: "آخر فحص",
    nextCheck: "الفحص التالي",
    lastChanged: "آخر تغيير",
    never: "لم يُفحص بعد",
    noChangesYet: "لا توجد تغييرات مسجّلة بعد",
    notScheduled: "غير مجدول",
    openLocationAria: "إجراءات الموقع",
    errorLabel: "آخر خطأ",
    failures: "{n} فشل متتالٍ",
    officialBranch: "فرع رسمي",
    branchValid: "مُتحقق منه على Google",
    branchNotFound: "غير موجود على Google",
    branchMoved: "منتقل على Google",
    branchUnchecked: "لم يُتحقق منه بعد",
    branchMissing: "غير مدرج ضمن الفروع الرسمية",
    profileTitle: "لقطة الملف الحالية",
    profileHint:
      "أحدث قيم ملف Google التجاري المحفوظة التي يقارن بها الحارس في كل فحص.",
    profileEmpty:
      "لا توجد لقطة محفوظة بعد. اضغط «افحص الآن» لحفظ أول خط أساس لهذا الموقع.",
    showAllFields: "حقول محفوظة أخرى ({n})",
    noValue: "(فارغ)",
    groupOverview: "نظرة عامة",
    groupContact: "التواصل والموقع",
    groupHours: "ساعات العمل",
    groupServices: "الخدمات والسمات",
    groupGoogle: "تفاصيل Google",
    businessName: "اسم النشاط",
    primaryCategory: "الفئة الأساسية",
    additionalCategories: "فئات إضافية",
    openStatus: "حالة الفتح/الإغلاق",
    openStatusOpen: "مفتوح",
    openStatusClosed: "مغلق",
    openStatusClosedTemporarily: "مغلق مؤقتاً",
    severityHigh: "عالٍ",
    severityMedium: "متوسط",
    severityLow: "منخفض",
    alertReported: "تم الإبلاغ",
    alertResolved: "تم الحل",
    alertIgnored: "تم التجاهل",
    openingDate: "تاريخ الافتتاح",
    description: "الوصف",
    showMore: "عرض المزيد",
    showLess: "عرض أقل",
    primaryPhone: "الهاتف الأساسي",
    additionalPhone: "هاتف إضافي",
    websiteLabel: "الموقع الإلكتروني",
    addressLabel: "العنوان",
    cityLabel: "المدينة",
    regionLabel: "المنطقة",
    postalCodeLabel: "الرمز البريدي",
    serviceAreaLabel: "منطقة الخدمة",
    regularHours: "ساعات العمل العادية",
    specialHours: "ساعات خاصة",
    moreHours: "ساعات إضافية",
    labelsLabel: "التسميات",
    servicesLabel: "الخدمات",
    attributesLabel: "السمات",
    placeIdLabel: "Place ID",
    mapsUrlLabel: "خرائط Google",
    coordinatesLabel: "الإحداثيات",
    storeCodeLabel: "رمز المتجر",
    canReopenLabel: "يمكن إعادة الفتح",
    regionCodeLabel: "رمز المنطقة",
    newReviewUrlLabel: "رابط تقييم جديد",
    allDay: "مفتوح 24 ساعة",
    closedLabel: "مغلق",
    openMaps: "فتح في خرائط Google ↗",
    notProvided: "غير متوفر",
    yes: "نعم",
    no: "لا",
    changesTitle: "سجل التغييرات",
    changesHint:
      "كل تغيير مكتشف على حقول هذا الموقع، الأحدث أولاً. يُحفظ السجل 365 يوماً ولا تُحذف لقطة الملف الحالية.",
    changesLoading: "جارٍ تحميل التغييرات…",
    noChanges: "لم تُكتشف تغييرات على الملف لهذا الموقع خلال آخر 365 يوماً.",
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
    select: "تحديد",
    open: "مفتوح",
    acknowledged: "تم الاطلاع",
    restored: "تمت الاستعادة",
    restorable: "قابل للاستعادة",
    historyOnly: "للسجل فقط",
    acknowledge: "تم الاطلاع",
    restoreSelected: "طلب استعادة ({n})",
    restoring: "جارٍ الطلب…",
    restoreHint:
      "حدّد التغييرات القابلة للاستعادة بالأعلى. يجب أن يوافق شخص على الاستعادة في الموافقات قبل تغيير Google.",
    restoreRequested:
      "تم إنشاء طلب الاستعادة. وافق عليه في الموافقات قبل تغيير Google.",
    openApprovals: "فتح الموافقات",
    actionFailed: "فشل الإجراء.",
    checkDone: "اكتمل الفحص: تغيّر {n} حقل.",
    alertsTitle: "تنبيهات حماية العلامة لهذا الموقع",
    alertsHint:
      "تنبيهات القوائم المزيفة والتعديلات غير المصرح بها والتكرارات والتقييمات والمواقع المرتبطة بهذا الفرع.",
    alertsLoading: "جارٍ تحميل التنبيهات…",
    noAlerts: "لا توجد تنبيهات حماية علامة لهذا الموقع.",
    openBrandProtection: "فتح حماية العلامة",
    reportGuide: "فتح دليل الإبلاغ ←",
    severity: "الخطورة",
    alertStatus: "الحالة",
    noAlertDetails: "لم تُسجّل تفاصيل حقول.",
    performanceTitle: "اتجاه الأداء",
    performanceHint:
      "مقاييس ملف Google اليومية المتزامنة لهذا الموقع. تُظهر Google البيانات متأخرة بيوم واحد.",
    performanceNoData:
      "لا يوجد سجل أداء يومي في هذه الفترة بعد. تظهر المقاييس بعد المزامنة التالية.",
    performanceLoading: "جارٍ تحميل الأداء…",
    impressions: "مشاهدات الخريطة",
    searchViews: "مشاهدات البحث",
    calls: "المكالمات",
    clicks: "نقرات الموقع",
    directions: "طلبات الاتجاه",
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
  if (
    value === null ||
    value === undefined ||
    value === "" ||
    value === "[]" ||
    value === "{}"
  ) {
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

const HOUR_DAYS = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
];

function isEmptyValue(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === "string") {
    const trimmed = value.trim();
    return !trimmed || trimmed === "[]" || trimmed === "{}";
  }
  if (Array.isArray(value)) return value.length === 0;
  if (typeof value === "object") {
    return Object.keys(value as Record<string, unknown>).length === 0;
  }
  return false;
}

function parseStructured(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const trimmed = value.trim();
  if (
    (trimmed.startsWith("{") && trimmed.endsWith("}")) ||
    (trimmed.startsWith("[") && trimmed.endsWith("]"))
  ) {
    try {
      return JSON.parse(trimmed);
    } catch {
      return value;
    }
  }
  return value;
}

function humanizeKey(key: string): string {
  const cleaned = key.replace(/^url_/, "").replace(/_/g, " ");
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

function formatDateOnly(value: unknown, locale: string): string {
  const raw = String(value || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return String(value || "");
  const date = new Date(`${raw}T12:00:00`);
  if (Number.isNaN(date.getTime())) return raw;
  return date.toLocaleDateString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function InfoRow({
  label,
  children,
  wide = false,
}: {
  label: string;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <div className={wide ? "min-w-0 sm:col-span-2" : "min-w-0"}>
      <dt className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
        {label}
      </dt>
      <dd className="mt-0.5 break-words text-[12px] leading-relaxed text-[var(--ui-text)]">
        {children}
      </dd>
    </div>
  );
}

function ChipList({ value, empty }: { value: unknown; empty: string }) {
  const parsed = parseStructured(value);
  let items: string[] = [];
  if (Array.isArray(parsed)) {
    items = parsed.map((item) =>
      typeof item === "string" ? item : JSON.stringify(item),
    );
  } else if (typeof parsed === "string") {
    items = parsed
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
  } else if (parsed && typeof parsed === "object") {
    items = Object.entries(parsed as Record<string, unknown>)
      .filter(([, item]) => !isEmptyValue(item))
      .map(([key, item]) => `${humanizeKey(key)}: ${String(item)}`);
  }
  items = items.filter(Boolean);
  if (!items.length) return <span>{preview(value, empty)}</span>;
  return (
    <span className="flex flex-wrap gap-1.5">
      {items.map((item, index) => (
        <span
          key={`${item}-${index}`}
          className="inline-flex max-w-full break-words rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ui-text)]"
        >
          {item}
        </span>
      ))}
    </span>
  );
}

function HoursView({
  value,
  copy,
  locale,
}: {
  value: unknown;
  copy: { noValue: string; allDay: string; closedLabel: string };
  locale: string;
}) {
  const parsed = parseStructured(value);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return (
      <span className="break-words" dir="auto">
        {preview(value, copy.noValue)}
      </span>
    );
  }
  const record = parsed as Record<string, unknown>;
  const days = HOUR_DAYS.filter(
    (day) => record[day] && typeof record[day] === "object",
  );
  if (!days.length) {
    return (
      <span className="break-words" dir="auto">
        {preview(parsed, copy.noValue)}
      </span>
    );
  }
  return (
    <ul className="overflow-hidden rounded-[8px] border border-[var(--ui-line)]">
      {days.map((day) => {
        const item = record[day] as Record<string, unknown>;
        const open = String(item.open ?? "");
        const close = String(item.close ?? "");
        const closed =
          Boolean(item.closed) ||
          (!open && !close && !Boolean(item.all_day));
        const allDay =
          Boolean(item.all_day) ||
          (open === "00:00" && (close === "24:00" || close === "00:00"));
        const dayIndex = HOUR_DAYS.indexOf(day);
        const dayLabel = new Intl.DateTimeFormat(
          locale === "ar" ? "ar-SA-u-nu-latn" : "en-US",
          { weekday: "short" },
        ).format(new Date(2024, 0, 1 + dayIndex));
        return (
          <li
            key={day}
            className="flex items-center justify-between gap-3 border-b border-[var(--ui-line)]/70 px-2.5 py-1.5 text-[11.5px] last:border-b-0"
          >
            <span className="font-semibold text-[var(--ui-text)]">
              {dayLabel}
            </span>
            <span
              className={
                closed
                  ? "text-[var(--ui-ink-2)]"
                  : "font-semibold text-[var(--ui-text)]"
              }
            >
              {closed
                ? copy.closedLabel
                : allDay
                  ? copy.allDay
                  : `${open} – ${close}`}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function SpecialHoursView({
  value,
  locale,
  empty,
}: {
  value: unknown;
  locale: string;
  empty: string;
}) {
  const parsed = parseStructured(value);
  if (!Array.isArray(parsed) || parsed.length === 0) {
    return <span dir="auto">{preview(value, empty)}</span>;
  }
  return (
    <ul className="space-y-1.5">
      {parsed.slice(0, 20).map((item, index) => {
        if (!item || typeof item !== "object") {
          return (
            <li key={index} className="text-[11.5px]">
              {String(item)}
            </li>
          );
        }
        const row = item as Record<string, unknown>;
        return (
          <li
            key={`${String(row.date ?? index)}-${index}`}
            className="flex flex-wrap items-center gap-1.5 rounded-[8px] bg-[var(--ui-sunken)] px-2.5 py-1.5 text-[11px]"
          >
            <span className="font-semibold text-[var(--ui-text)]">
              {formatDateOnly(row.date, locale)}
            </span>
            <span className="text-[var(--ui-ink-2)]">·</span>
            <span>{String(row.hours || row.open || empty)}</span>
            {row.reason ? (
              <span className="text-[var(--ui-ink-2)]">
                ({String(row.reason)})
              </span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

function MoreHoursView({ value, empty }: { value: unknown; empty: string }) {
  const parsed = parseStructured(value);
  if (Array.isArray(parsed)) {
    return (
      <ul className="space-y-1.5">
        {parsed.slice(0, 20).map((item, index) => {
          if (!item || typeof item !== "object") {
            return (
              <li key={index} className="text-[11.5px]">
                {String(item)}
              </li>
            );
          }
          const row = item as Record<string, unknown>;
          return (
            <li
              key={`${String(row.type ?? index)}-${index}`}
              className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] bg-[var(--ui-sunken)] px-2.5 py-1.5 text-[11px]"
            >
              <span className="font-semibold text-[var(--ui-text)]">
                {String(row.type || row.name || "Hours")}
              </span>
              <span>
                {String(row.open || "")} – {String(row.close || "")}
              </span>
            </li>
          );
        })}
      </ul>
    );
  }
  return <span dir="auto">{preview(value, empty)}</span>;
}

function AttributesView({ value, empty }: { value: unknown; empty: string }) {
  const parsed = parseStructured(value);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return <span dir="auto">{preview(value, empty)}</span>;
  }
  const entries = Object.entries(parsed as Record<string, unknown>).filter(
    ([, item]) => !isEmptyValue(item),
  );
  if (!entries.length) return <span>{empty}</span>;
  return (
    <span className="flex flex-wrap gap-1.5">
      {entries.map(([key, item]) => {
        const text = String(item);
        const label = ATTR_LABELS[key] || humanizeKey(key);
        if (/^https?:\/\//i.test(text)) {
          return (
            <a
              key={key}
              href={text}
              target="_blank"
              rel="noreferrer"
              className="inline-flex max-w-full items-center gap-1 break-all rounded-full border border-deep-violet/25 bg-deep-violet/5 px-2.5 py-1 text-[10.5px] font-bold text-deep-violet hover:bg-deep-violet/10"
            >
              {label} ↗
            </a>
          );
        }
        return (
          <span
            key={key}
            className="inline-flex max-w-full break-words rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-semibold text-[var(--ui-text)]"
          >
            {label}: {text}
          </span>
        );
      })}
    </span>
  );
}

function changeStatus(
  change: GuardChangeRow,
  copy: {
    restored: string;
    acknowledged: string;
    restorable: string;
    historyOnly: string;
  },
): string {
  if (change.restored_at) return copy.restored;
  if (change.acknowledged_at) return copy.acknowledged;
  if (change.restorable) return copy.restorable;
  return copy.historyOnly;
}

function alertChanges(alert: GuardAlertRow): Array<Record<string, unknown>> {
  const raw = alert.detected_value?.changes;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
    .slice(0, 5);
}

export default function GuardLocationPage({
  channelId,
  backHref,
}: {
  /** Set when rendered inside Protection → Branch changes. */
  channelId?: string;
  /** Where the back link leads. Defaults to the Guard hub. */
  backHref?: string;
} = {}) {
  const params = useParams<{ locationId: string }>();
  const rawId = params?.locationId;
  const channelRef = decodeURIComponent(
    channelId || (Array.isArray(rawId) ? rawId[0] : rawId || ""),
  );
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const localizedOpenStatus = (value: string): string => {
    const key = value.trim().toUpperCase();
    if (key === "OPEN") return copy.openStatusOpen;
    if (key === "CLOSED_TEMPORARILY") return copy.openStatusClosedTemporarily;
    if (key === "CLOSED" || key === "CLOSED_PERMANENTLY") return copy.openStatusClosed;
    return value;
  };
  const localizedSeverity = (value: string): string => {
    const key = value.toLowerCase();
    if (key === "high") return copy.severityHigh;
    if (key === "low") return copy.severityLow;
    return copy.severityMedium;
  };
  const localizedAlertStatus = (value: string): string => {
    switch (value.toUpperCase()) {
      case "OPEN": return copy.open;
      case "REPORTED": return copy.alertReported;
      case "RESOLVED": return copy.alertResolved;
      case "IGNORED": return copy.alertIgnored;
      default: return value;
    }
  };
  const localizedField = (field?: string | null, fallback?: string | null): string => {
    switch (field || "") {
      case "title": return copy.businessName;
      case "primary_category": return copy.primaryCategory;
      case "phone_primary": return copy.primaryPhone;
      case "phone_additional": return copy.additionalPhone;
      case "website": return copy.websiteLabel;
      case "open_status": return copy.openStatus;
      default: return fallback || copy.field;
    }
  };
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [approvalUrl, setApprovalUrl] = useState<string | null>(null);
  const [selectedChanges, setSelectedChanges] = useState<Set<string>>(new Set());
  const [descriptionExpanded, setDescriptionExpanded] = useState(false);
  const [perfDays, setPerfDays] = useState(30);
  const [perfMetric, setPerfMetric] = useState<keyof Omit<PerformancePoint, "date">>(
    "impressions_maps",
  );

  const locationQuery = useQuery({
    queryKey: ["guard", "location", channelRef],
    enabled: Boolean(channelRef),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/locations/${encodeURIComponent(channelRef)}`,
      ) as Promise<GuardLocationDetail>,
  });
  const changesQuery = useQuery({
    queryKey: ["guard", "location-changes", channelRef],
    enabled: Boolean(channelRef),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/changes?channel_id=${encodeURIComponent(channelRef)}&days=365&limit=200`,
      ) as Promise<{ items: GuardChangeRow[]; total: number }>,
  });
  const alertsQuery = useQuery({
    queryKey: ["guard", "location-alerts", channelRef],
    enabled: Boolean(channelRef),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/alerts?channel_id=${encodeURIComponent(channelRef)}&limit=100`,
      ) as Promise<{ items: GuardAlertRow[]; total: number }>,
  });
  const brandQuery = useQuery({
    queryKey: ["guard", "brand"],
    queryFn: () =>
      apiFetch("/api/v1/guard/brand") as Promise<{
        whitelist?: WhitelistRow[];
      }>,
  });
  const performanceQuery = useQuery({
    queryKey: ["guard", "location-performance", channelRef, perfDays],
    enabled: Boolean(channelRef),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/performance?channel_id=${encodeURIComponent(channelRef)}&days=${perfDays}`,
      ) as Promise<{
        items: PerformancePoint[];
        has_data: boolean;
        totals: Record<string, number>;
      }>,
  });

  const location = locationQuery.data;
  const changes = changesQuery.data?.items ?? [];
  const alerts = alertsQuery.data?.items ?? [];
  const performance = performanceQuery.data;
  const points = performance?.items ?? [];
  const values = points.map((point) => Number(point[perfMetric] || 0));
  const maxValue = Math.max(1, ...values);
  const branch = useMemo(
    () =>
      (brandQuery.data?.whitelist ?? []).find(
        (row) => row.channel_id === channelRef || row.channel_id === location?.channel_id,
      ) ?? null,
    [brandQuery.data?.whitelist, channelRef, location?.channel_id],
  );

  const metricOptions: Array<{
    key: keyof Omit<PerformancePoint, "date">;
    label: string;
  }> = [
    { key: "impressions_maps", label: copy.impressions },
    { key: "impressions_search", label: copy.searchViews },
    { key: "calls", label: copy.calls },
    { key: "website_clicks", label: copy.clicks },
    { key: "directions", label: copy.directions },
  ];

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["guard"] });
  };

  const runAction = async (
    key: string,
    action: () => Promise<void>,
    success?: string,
  ) => {
    setBusy(key);
    setError(null);
    setNotice(null);
    setApprovalUrl(null);
    try {
      await action();
      if (success) setNotice(success);
      invalidate();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const checkNow = () =>
    runAction(
      "check",
      async () => {
        const out = (await apiFetch(
          `/api/v1/guard/locations/${encodeURIComponent(channelRef)}/check`,
          { method: "POST" },
        )) as { changed?: number };
        setNotice(copy.checkDone.replace("{n}", String(out.changed ?? 0)));
      },
    );

  const toggleMonitoring = () =>
    runAction("monitor", async () => {
      if (!location) return;
      await apiFetch(
        `/api/v1/guard/locations/${encodeURIComponent(channelRef)}`,
        {
          method: "PATCH",
          body: JSON.stringify({ monitor_enabled: !location.monitor_enabled }),
        },
      );
    });

  const acknowledge = (changeId: string) =>
    runAction(`ack-${changeId}`, async () => {
      await apiFetch("/api/v1/guard/changes/acknowledge", {
        method: "POST",
        body: JSON.stringify({ change_ids: [changeId] }),
      });
    });

  const requestRestore = () =>
    runAction(
      "restore",
      async () => {
        const out = (await apiFetch("/api/v1/guard/restore", {
          method: "POST",
          body: JSON.stringify({ change_ids: [...selectedChanges] }),
        })) as { request_id?: string; approvals_url?: string };
        setSelectedChanges(new Set());
        setNotice(copy.restoreRequested);
        setApprovalUrl(
          out.approvals_url ||
            (out.request_id
              ? `/dashboard/approvals/${encodeURIComponent(out.request_id)}`
              : null),
        );
      },
    );

  const toggleChange = (id: string) => {
    setSelectedChanges((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  if (locationQuery.isLoading) {
    return (
      <div className="team-ui h-full overflow-y-auto">
        <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
          <div className="h-32 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
          <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">{copy.loading}</p>
        </div>
      </div>
    );
  }

  if (locationQuery.isError || !location) {
    return (
      <div className="team-ui h-full overflow-y-auto">
        <div className="w-full space-y-3 px-4 py-4 sm:px-6 sm:py-6">
          <Link
            href={backHref ?? "/dashboard/guard"}
            className="text-[12px] font-bold text-deep-violet hover:underline"
          >
            ← {copy.back}
          </Link>
          <div className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-3 text-[12px] text-red-700">
            {copy.loadFailed}{" "}
            <button
              type="button"
              onClick={() => void locationQuery.refetch()}
              className="font-bold underline"
            >
              {copy.retry}
            </button>
          </div>
        </div>
      </div>
    );
  }

  const fields = location.fields ?? null;
  const fieldEntries = fields
    ? Object.entries(fields).sort(([a], [b]) => a.localeCompare(b))
    : [];
  const hasField = (key: string) =>
    Boolean(fields && !isEmptyValue(fields[key]));
  const textField = (key: string) =>
    fields && fields[key] !== undefined && fields[key] !== null
      ? String(fields[key])
      : "";
  const description = textField("description");
  const primaryFields = [
    "categories",
    "title",
    "primary_category",
    "additional_categories",
    "open_status",
    "opening_date",
    "description",
    "phone_primary",
    "phone_additional",
    "website",
    "address_lines",
    "locality",
    "administrative_area",
    "postal_code",
    "service_area",
    "regular_hours",
    "special_hours",
    "more_hours",
    "labels",
    "services",
    "attributes",
    "place_id",
    "maps_url",
    "latitude",
    "longitude",
    "store_code",
    "can_reopen",
    "region_code",
    "new_review_url",
  ];
  const extraFields = fieldEntries
    .filter(
      ([key, value]) => !primaryFields.includes(key) && !isEmptyValue(value),
    )
    .sort(([a], [b]) => a.localeCompare(b));
  const additionalCategoriesValue = fields
    ? !isEmptyValue(fields.additional_categories)
      ? fields.additional_categories
      : fields.categories
    : undefined;
  const hasHours =
    hasField("regular_hours") ||
    hasField("special_hours") ||
    hasField("more_hours");
  const hasSpecialOrMore =
    hasField("special_hours") || hasField("more_hours");
  const hasOverview =
    hasField("title") ||
    hasField("primary_category") ||
    !isEmptyValue(additionalCategoriesValue) ||
    hasField("open_status") ||
    hasField("opening_date") ||
    hasField("description");
  const hasContact =
    hasField("phone_primary") ||
    hasField("phone_additional") ||
    hasField("website") ||
    hasField("address_lines") ||
    hasField("locality") ||
    hasField("administrative_area") ||
    hasField("postal_code") ||
    hasField("service_area");
  const hasServices =
    hasField("labels") ||
    hasField("services") ||
    hasField("attributes");
  const hasGoogleDetails =
    hasField("place_id") ||
    hasField("maps_url") ||
    hasField("latitude") ||
    hasField("longitude") ||
    hasField("store_code") ||
    hasField("can_reopen") ||
    hasField("region_code") ||
    hasField("new_review_url");
  const branchStatus = !branch
    ? null
    : branch.validation_status === "valid"
      ? copy.branchValid
      : branch.validation_status === "not_found"
        ? copy.branchNotFound
        : branch.validation_status === "moved"
          ? copy.branchMoved
          : copy.branchUnchecked;
  const branchTone =
    branch?.validation_status === "valid"
      ? "bg-emerald-500/10 text-emerald-700"
      : branch?.validation_status === "not_found"
        ? "bg-red-100 text-red-700"
        : branch?.validation_status === "moved"
          ? "bg-amber-100 text-amber-900"
          : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]";

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Link
            href={backHref ?? "/dashboard/guard"}
            className="text-[12px] font-bold text-deep-violet hover:underline"
          >
            ← {copy.back}
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setNotice(null);
                setError(null);
                invalidate();
              }}
              disabled={locationQuery.isFetching}
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-50"
            >
              {copy.refresh}
            </button>
            <Link
              href="/dashboard/guard#brand-protection"
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-bold text-deep-violet hover:bg-[var(--ui-sunken)]"
            >
              {copy.brandProtection}
            </Link>
          </div>
        </div>

        <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
                {copy.eyebrow}
              </p>
              <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[24px]">
                {location.name}
              </h1>
              <p className="mt-0.5 break-all font-sans text-[11px] text-[var(--ui-ink-2)]">
                {location.location_id}
                {location.location_id !== location.channel_id
                  ? ` · ${location.channel_id}`
                  : ""}
              </p>
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                    location.status === "active"
                      ? "bg-emerald-500/10 text-emerald-700"
                      : "bg-amber-100 text-amber-900"
                  }`}
                >
                  {location.status === "active"
                    ? copy.connected
                    : `${copy.connectionStatus}: ${location.status}`}
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                    location.monitor_enabled
                      ? "bg-emerald-500/10 text-emerald-700"
                      : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                  }`}
                >
                  {location.monitor_enabled ? copy.monitoringOn : copy.monitoringOff}
                </span>
                {branch ? (
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${branchTone}`}
                  >
                    {copy.officialBranch} · {branchStatus}
                  </span>
                ) : (
                  <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                    {copy.branchMissing}
                  </span>
                )}
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void checkNow()}
                className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-semibold text-white disabled:opacity-50"
              >
                {busy === "check" ? copy.checking : copy.checkNow}
              </button>
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void toggleMonitoring()}
                className="rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] disabled:opacity-50"
              >
                {location.monitor_enabled ? copy.pause : copy.resume}
              </button>
            </div>
          </div>

          {notice && (
            <div
              role="status"
              className="mt-3 rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] font-semibold text-emerald-700"
            >
              {notice}
              {approvalUrl && (
                <Link href={approvalUrl} className="ms-2 underline">
                  {copy.openApprovals} →
                </Link>
              )}
            </div>
          )}
          {error && (
            <p
              role="alert"
              className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700"
            >
              {error}
            </p>
          )}

          <div className="mt-4 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.openChanges}
              </p>
              <p className="mt-1 text-[20px] font-bold text-[var(--ui-text)]">
                {location.open_changes}
              </p>
            </div>
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.totalChanges}
              </p>
              <p className="mt-1 text-[20px] font-bold text-[var(--ui-text)]">
                {changesQuery.data?.total ?? location.change_count}
              </p>
            </div>
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.lastChecked}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-text)]">
                {fmtWhen(location.last_checked_at, copy.never, locale)}
              </p>
              <p className="mt-0.5 text-[10.5px] text-[var(--ui-ink-2)]">
                {copy.nextCheck}:{" "}
                {fmtWhen(location.next_check_at, copy.notScheduled, locale)}
              </p>
            </div>
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.lastChanged}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-text)]">
                {location.last_changed_at
                  ? fmtWhen(location.last_changed_at, copy.noChangesYet, locale)
                  : copy.noChangesYet}
              </p>
              {location.last_error && (
                <p className="mt-1 line-clamp-2 text-[10.5px] text-red-600">
                  {copy.errorLabel}: {location.last_error}
                </p>
              )}
            </div>
          </div>
        </section>

        <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                {copy.profileTitle}
              </h2>
              <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                {copy.profileHint}
              </p>
            </div>
            {fields && (
              <span className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
                {copy.googleBusiness}
              </span>
            )}
          </div>
          {!fields ? (
            <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
              {copy.profileEmpty}
            </p>
          ) : (
            <>
              <div className="mt-4 grid gap-3 lg:grid-cols-2">
                {hasOverview && (
                  <div className="rounded-[8px] border border-[var(--ui-line)] p-3.5">
                    <h3 className="text-[11px] font-bold uppercase tracking-[0.1em] text-deep-violet">
                      {copy.groupOverview}
                    </h3>
                    <dl className="mt-2.5 grid gap-x-5 gap-y-3 sm:grid-cols-2">
                      {hasField("title") && (
                        <InfoRow label={copy.businessName} wide>
                          <span dir="auto" className="font-semibold">
                            {textField("title")}
                          </span>
                        </InfoRow>
                      )}
                      {hasField("primary_category") && (
                        <InfoRow label={copy.primaryCategory}>
                          <ChipList
                            value={fields?.primary_category}
                            empty={copy.noValue}
                          />
                        </InfoRow>
                      )}
                      {!isEmptyValue(additionalCategoriesValue) && (
                        <InfoRow label={copy.additionalCategories}>
                          <ChipList
                            value={additionalCategoriesValue}
                            empty={copy.noValue}
                          />
                        </InfoRow>
                      )}
                      {hasField("open_status") && (
                        <InfoRow label={copy.openStatus}>
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              textField("open_status").toUpperCase() === "OPEN"
                                ? "bg-emerald-500/10 text-emerald-700"
                                : "bg-red-100 text-red-700"
                            }`}
                          >
                            {localizedOpenStatus(textField("open_status"))}
                          </span>
                        </InfoRow>
                      )}
                      {hasField("opening_date") && (
                        <InfoRow label={copy.openingDate}>
                          {textField("opening_date")}
                        </InfoRow>
                      )}
                      {description && (
                        <InfoRow label={copy.description} wide>
                          <p
                            dir="auto"
                            className={`whitespace-pre-line break-words ${
                              descriptionExpanded ? "" : "line-clamp-3"
                            }`}
                          >
                            {description}
                          </p>
                          {description.length > 180 && (
                            <button
                              type="button"
                              onClick={() =>
                                setDescriptionExpanded((prev) => !prev)
                              }
                              className="mt-1 text-[11px] font-bold text-deep-violet hover:underline"
                            >
                              {descriptionExpanded
                                ? copy.showLess
                                : copy.showMore}
                            </button>
                          )}
                        </InfoRow>
                      )}
                    </dl>
                  </div>
                )}

                {hasContact && (
                  <div className="rounded-[8px] border border-[var(--ui-line)] p-3.5">
                    <h3 className="text-[11px] font-bold uppercase tracking-[0.1em] text-deep-violet">
                      {copy.groupContact}
                    </h3>
                    <dl className="mt-2.5 grid gap-x-5 gap-y-3 sm:grid-cols-2">
                      {hasField("phone_primary") && (
                        <InfoRow label={copy.primaryPhone}>
                          <a
                            href={`tel:${textField("phone_primary").replace(/\s+/g, "")}`}
                            dir="ltr"
                            className="inline-block font-semibold text-deep-violet hover:underline"
                          >
                            {textField("phone_primary")}
                          </a>
                        </InfoRow>
                      )}
                      {hasField("phone_additional") && (
                        <InfoRow label={copy.additionalPhone}>
                          <a
                            href={`tel:${textField("phone_additional").replace(/\s+/g, "")}`}
                            dir="ltr"
                            className="inline-block font-semibold text-deep-violet hover:underline"
                          >
                            {textField("phone_additional")}
                          </a>
                        </InfoRow>
                      )}
                      {hasField("website") && (
                        <InfoRow label={copy.websiteLabel} wide>
                          {/^https?:\/\//i.test(textField("website")) ? (
                            <a
                              href={textField("website")}
                              target="_blank"
                              rel="noreferrer"
                              dir="ltr"
                              className="inline-block break-all font-semibold text-deep-violet hover:underline"
                            >
                              {textField("website")} ↗
                            </a>
                          ) : (
                            <span dir="auto">{textField("website")}</span>
                          )}
                        </InfoRow>
                      )}
                      {hasField("address_lines") && (
                        <InfoRow label={copy.addressLabel} wide>
                          <span dir="auto">{textField("address_lines")}</span>
                        </InfoRow>
                      )}
                      {hasField("locality") && (
                        <InfoRow label={copy.cityLabel}>
                          <span dir="auto">{textField("locality")}</span>
                        </InfoRow>
                      )}
                      {hasField("administrative_area") && (
                        <InfoRow label={copy.regionLabel}>
                          <span dir="auto">
                            {textField("administrative_area")}
                          </span>
                        </InfoRow>
                      )}
                      {hasField("postal_code") && (
                        <InfoRow label={copy.postalCodeLabel}>
                          <span dir="ltr">{textField("postal_code")}</span>
                        </InfoRow>
                      )}
                      {hasField("service_area") && (
                        <InfoRow label={copy.serviceAreaLabel} wide>
                          <ChipList
                            value={fields?.service_area}
                            empty={copy.noValue}
                          />
                        </InfoRow>
                      )}
                    </dl>
                  </div>
                )}

                {hasHours && (
                  <div
                    className={`rounded-[8px] border border-[var(--ui-line)] p-3.5 ${
                      hasSpecialOrMore ? "lg:col-span-2" : ""
                    }`}
                  >
                    <h3 className="text-[11px] font-bold uppercase tracking-[0.1em] text-deep-violet">
                      {copy.groupHours}
                    </h3>
                    <div
                      className={`mt-2.5 grid gap-4 ${
                        hasSpecialOrMore ? "md:grid-cols-2" : ""
                      }`}
                    >
                      {hasField("regular_hours") && (
                        <div>
                          <h4 className="mb-1.5 text-[11px] font-bold text-[var(--ui-text)]">
                            {copy.regularHours}
                          </h4>
                          <HoursView
                            value={fields?.regular_hours}
                            copy={copy}
                            locale={locale}
                          />
                        </div>
                      )}
                      {hasSpecialOrMore && (
                        <div className="space-y-3">
                          {hasField("special_hours") && (
                            <div>
                              <h4 className="mb-1.5 text-[11px] font-bold text-[var(--ui-text)]">
                                {copy.specialHours}
                              </h4>
                              <SpecialHoursView
                                value={fields?.special_hours}
                                locale={locale}
                                empty={copy.noValue}
                              />
                            </div>
                          )}
                          {hasField("more_hours") && (
                            <div>
                              <h4 className="mb-1.5 text-[11px] font-bold text-[var(--ui-text)]">
                                {copy.moreHours}
                              </h4>
                              <MoreHoursView
                                value={fields?.more_hours}
                                empty={copy.noValue}
                              />
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {hasServices && (
                  <div className="rounded-[8px] border border-[var(--ui-line)] p-3.5">
                    <h3 className="text-[11px] font-bold uppercase tracking-[0.1em] text-deep-violet">
                      {copy.groupServices}
                    </h3>
                    <dl className="mt-2.5 grid gap-x-5 gap-y-3">
                      {hasField("labels") && (
                        <InfoRow label={copy.labelsLabel}>
                          <ChipList value={fields?.labels} empty={copy.noValue} />
                        </InfoRow>
                      )}
                      {hasField("services") && (
                        <InfoRow label={copy.servicesLabel}>
                          <ChipList
                            value={fields?.services}
                            empty={copy.noValue}
                          />
                        </InfoRow>
                      )}
                      {hasField("attributes") && (
                        <InfoRow label={copy.attributesLabel}>
                          <AttributesView
                            value={fields?.attributes}
                            empty={copy.noValue}
                          />
                        </InfoRow>
                      )}
                    </dl>
                  </div>
                )}

                {hasGoogleDetails && (
                  <div className="rounded-[8px] border border-[var(--ui-line)] p-3.5">
                    <h3 className="text-[11px] font-bold uppercase tracking-[0.1em] text-deep-violet">
                      {copy.groupGoogle}
                    </h3>
                    <dl className="mt-2.5 grid gap-x-5 gap-y-3 sm:grid-cols-2">
                      {hasField("place_id") && (
                        <InfoRow label={copy.placeIdLabel} wide>
                          <span className="break-all font-sans text-[11px]">
                            {textField("place_id")}
                          </span>
                        </InfoRow>
                      )}
                      {hasField("maps_url") && (
                        <InfoRow label={copy.mapsUrlLabel}>
                          <a
                            href={textField("maps_url")}
                            target="_blank"
                            rel="noreferrer"
                            className="font-bold text-deep-violet hover:underline"
                          >
                            {copy.openMaps}
                          </a>
                        </InfoRow>
                      )}
                      {(hasField("latitude") || hasField("longitude")) && (
                        <InfoRow label={copy.coordinatesLabel}>
                          <span dir="ltr">
                            {textField("latitude")}
                            {hasField("latitude") && hasField("longitude")
                              ? ", "
                              : ""}
                            {textField("longitude")}
                          </span>
                        </InfoRow>
                      )}
                      {hasField("store_code") && (
                        <InfoRow label={copy.storeCodeLabel}>
                          <span className="break-all font-sans text-[11px]">
                            {textField("store_code")}
                          </span>
                        </InfoRow>
                      )}
                      {hasField("can_reopen") && (
                        <InfoRow label={copy.canReopenLabel}>
                          {fields?.can_reopen === true ||
                          String(fields?.can_reopen).toLowerCase() === "true"
                            ? copy.yes
                            : copy.no}
                        </InfoRow>
                      )}
                      {hasField("region_code") && (
                        <InfoRow label={copy.regionCodeLabel}>
                          {textField("region_code")}
                        </InfoRow>
                      )}
                      {hasField("new_review_url") && (
                        <InfoRow label={copy.newReviewUrlLabel}>
                          <a
                            href={textField("new_review_url")}
                            target="_blank"
                            rel="noreferrer"
                            className="break-all font-bold text-deep-violet hover:underline"
                          >
                            {textField("new_review_url")} ↗
                          </a>
                        </InfoRow>
                      )}
                    </dl>
                  </div>
                )}
              </div>

              {extraFields.length > 0 && (
                <details className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
                  <summary className="cursor-pointer text-[11.5px] font-bold text-deep-violet">
                    {copy.showAllFields.replace(
                      "{n}",
                      String(extraFields.length),
                    )}
                  </summary>
                  <dl className="mt-2.5 grid gap-2 sm:grid-cols-2">
                    {extraFields.map(([key, value]) => (
                      <div key={key} className="min-w-0">
                        <dt className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                          {FIELD_LABELS[key] || humanizeKey(key)}
                        </dt>
                        <dd className="break-words text-[11.5px] text-[var(--ui-text)]">
                          {preview(value, copy.noValue)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </details>
              )}
            </>
          )}
        </section>

        <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                {copy.changesTitle}
              </h2>
              <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                {copy.changesHint}
              </p>
            </div>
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

          {changesQuery.isLoading ? (
            <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">
              {copy.changesLoading}
            </p>
          ) : changesQuery.isError ? (
            <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
              {copy.loadFailed}{" "}
              <button
                type="button"
                onClick={() => void changesQuery.refetch()}
                className="font-bold underline"
              >
                {copy.retry}
              </button>
            </div>
          ) : changes.length === 0 ? (
            <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
              {copy.noChanges}
            </p>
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
                  {changes.map((change) => {
                    const canRestore = change.restorable && !change.restored_at;
                    return (
                      <tr
                        key={change.id}
                        className="border-b border-[var(--ui-line)]/70 last:border-0"
                      >
                        <td className="px-2 py-2.5 align-top">
                          <input
                            type="checkbox"
                            aria-label={`${copy.select} ${localizedField(change.field, change.label)} ${change.id}`}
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
                          {localizedField(change.field, change.label)}
                        </td>
                        <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-ink-2)]" dir="auto">
                          {formatGuardValue(
                            change.field,
                            change.old_value,
                            locale,
                            { allDay: copy.allDay, closed: copy.closedLabel },
                          ) || copy.noValue}
                        </td>
                        <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-text)]" dir="auto">
                          {formatGuardValue(
                            change.field,
                            change.new_value,
                            locale,
                            { allDay: copy.allDay, closed: copy.closedLabel },
                          ) || copy.noValue}
                        </td>
                        <td className="whitespace-nowrap px-2 py-2.5 align-top">
                          <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                            {changeStatus(change, copy)}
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
            </div>
          )}
          <p className="mt-2.5 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
            {copy.restoreHint}
          </p>
        </section>

        <div className="grid gap-4 lg:grid-cols-2">
          <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                  {copy.alertsTitle}
                </h2>
                <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                  {copy.alertsHint}
                </p>
              </div>
              <Link
                href="/dashboard/guard#brand-protection"
                className="text-[11px] font-bold text-deep-violet hover:underline"
              >
                {copy.openBrandProtection} →
              </Link>
            </div>
            {alertsQuery.isLoading ? (
              <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">
                {copy.alertsLoading}
              </p>
            ) : alerts.length === 0 ? (
              <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
                {copy.noAlerts}
              </p>
            ) : (
              <ul className="mt-3 space-y-2.5">
                {alerts.map((alert) => {
                  const changesList = alertChanges(alert);
                  return (
                    <li
                      key={alert.id}
                      className="rounded-[8px] border border-[var(--ui-line)] p-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-[12.5px] font-bold text-[var(--ui-text)]">
                            {ALERT_LABELS[alert.alert_type] || alert.alert_type}
                          </p>
                          <p className="mt-0.5 truncate text-[11px] text-[var(--ui-ink-2)]">
                            {alert.listing_name || alert.place_id}
                          </p>
                        </div>
                        <div className="flex shrink-0 flex-wrap gap-1.5">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              alert.severity === "high"
                                ? "bg-red-100 text-red-700"
                                : alert.severity === "medium"
                                  ? "bg-amber-100 text-amber-900"
                                  : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                            }`}
                          >
                            {copy.severity}: {localizedSeverity(alert.severity)}
                          </span>
                          <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                            {localizedAlertStatus(alert.status)}
                          </span>
                        </div>
                      </div>
                      {changesList.length > 0 ? (
                        <ul className="mt-2 space-y-1 rounded-[8px] bg-[var(--ui-sunken)]/50 p-2 text-[11px]">
                          {changesList.map((item, idx) => (
                            <li key={idx} className="break-words">
                              <span className="font-semibold text-[var(--ui-text)]">
                                {localizedField(String(item.field || ""), String(item.label || ""))}:
                              </span>{" "}
                              <span className="text-[var(--ui-ink-2)]">
                                {preview(item.old, copy.noValue)}
                              </span>{" "}
                              →{" "}
                              <span className="font-semibold text-[var(--ui-text)]">
                                {preview(item.new, copy.noValue)}
                              </span>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="mt-2 text-[11px] text-[var(--ui-ink-2)]">
                          {copy.noAlertDetails}
                        </p>
                      )}
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[10.5px] text-[var(--ui-ink-2)]">
                        <span>
                          {fmtWhen(alert.last_seen_at, copy.never, locale)}
                        </span>
                        <Link
                          href={`/dashboard/guard/alerts/${encodeURIComponent(alert.id)}/report-guide`}
                          className="font-bold text-deep-violet hover:underline"
                        >
                          {copy.reportGuide}
                        </Link>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="text-[13px] font-bold text-[var(--ui-text)]">
                  {copy.performanceTitle}
                </h2>
                <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                  {copy.performanceHint}
                </p>
              </div>
              <div className="flex items-center gap-1" role="group" aria-label={copy.performanceTitle}>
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
            <div className="mt-2.5 flex flex-wrap gap-1.5" role="group" aria-label={copy.performanceTitle}>
              {metricOptions.map((option) => (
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
            {performanceQuery.isLoading ? (
              <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">
                {copy.performanceLoading}
              </p>
            ) : !performance?.has_data ? (
              <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
                {copy.performanceNoData}
              </p>
            ) : (
              <div className="mt-3">
                <div
                  className="flex h-24 items-end gap-[2px] rounded-[8px] bg-[var(--ui-sunken)] p-2"
                  role="img"
                  aria-label={`${copy.performanceTitle}: ${metricOptions.find((o) => o.key === perfMetric)?.label ?? ""}`}
                >
                  {points.map((point) => {
                    const value = Number(point[perfMetric] || 0);
                    const pct = Math.max(2, Math.round((value / maxValue) * 100));
                    return (
                      <div
                        key={point.date}
                        title={`${point.date}: ${value}`}
                        className="flex-1 rounded-t-[2px] bg-deep-violet"
                        style={{ height: `${pct}%` }}
                      />
                    );
                  })}
                </div>
                <div className="mt-2 grid grid-cols-2 gap-1.5 text-[11px] text-[var(--ui-ink-2)] sm:grid-cols-5">
                  {metricOptions.map((option) => (
                    <span key={option.key}>
                      {option.label}:{" "}
                      <strong className="text-[var(--ui-text)]">
                        {performance?.totals?.[option.key] ?? 0}
                      </strong>
                    </span>
                  ))}
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
