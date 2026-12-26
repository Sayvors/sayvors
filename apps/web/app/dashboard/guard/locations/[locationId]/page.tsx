"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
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

const PROFILE_FIELDS: Array<[string, string]> = [
  ["title", "Business name"],
  ["phone_primary", "Primary phone"],
  ["phone_additional", "Additional phone"],
  ["website", "Website"],
  ["description", "Description"],
  ["primary_category", "Primary category"],
  ["categories", "Categories"],
  ["address_lines", "Address"],
  ["locality", "City"],
  ["administrative_area", "Region"],
  ["postal_code", "Postal code"],
  ["regular_hours", "Regular hours"],
  ["special_hours", "Special hours"],
  ["more_hours", "More hours"],
  ["service_area", "Service area"],
  ["attributes", "Attributes"],
  ["open_status", "Open / closed status"],
  ["opening_date", "Opening date"],
  ["labels", "Labels"],
  ["services", "Services"],
  ["place_id", "Place ID"],
  ["maps_url", "Google Maps URL"],
  ["latitude", "Latitude"],
  ["longitude", "Longitude"],
];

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
    showAllFields: "Show all saved fields ({n})",
    noValue: "(empty)",
    changesTitle: "Change history",
    changesHint:
      "Every detected field change for this location, newest first. Changes are kept for 365 days; the current snapshot is never pruned.",
    changesLoading: "Loading changes…",
    noChanges: "No profile changes detected for this location in the last 365 days.",
    when: "When",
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
    showAllFields: "عرض كل الحقول المحفوظة ({n})",
    noValue: "(فارغ)",
    changesTitle: "سجل التغييرات",
    changesHint:
      "كل تغيير مكتشف على حقول هذا الموقع، الأحدث أولاً. يُحفظ السجل 365 يوماً ولا تُحذف لقطة الملف الحالية.",
    changesLoading: "جارٍ تحميل التغييرات…",
    noChanges: "لم تُكتشف تغييرات على الملف لهذا الموقع خلال آخر 365 يوماً.",
    when: "الوقت",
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
  return d.toLocaleString(locale === "ar" ? "ar-SA" : "en-US", {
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

export default function GuardLocationPage() {
  const params = useParams<{ locationId: string }>();
  const rawId = params?.locationId;
  const channelRef = decodeURIComponent(Array.isArray(rawId) ? rawId[0] : rawId || "");
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [approvalUrl, setApprovalUrl] = useState<string | null>(null);
  const [selectedChanges, setSelectedChanges] = useState<Set<string>>(new Set());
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
        <div className="mx-auto w-full max-w-6xl p-3 sm:p-6">
          <div className="h-32 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
          <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">{copy.loading}</p>
        </div>
      </div>
    );
  }

  if (locationQuery.isError || !location) {
    return (
      <div className="team-ui h-full overflow-y-auto">
        <div className="mx-auto w-full max-w-6xl space-y-3 p-3 sm:p-6">
          <Link
            href="/dashboard/guard"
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
  const profileRows = PROFILE_FIELDS.filter(
    ([key]) => fields && fields[key] !== undefined && fields[key] !== null,
  );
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
      <div className="mx-auto w-full max-w-6xl space-y-4 p-3 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Link
            href="/dashboard/guard"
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
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-ink)] hover:bg-[var(--ui-sunken)] disabled:opacity-50"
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
              <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-ink)] sm:text-[24px]">
                {location.name}
              </h1>
              <p className="mt-0.5 break-all font-mono text-[11px] text-[var(--ui-ink-2)]">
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
                className="rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-ink)] disabled:opacity-50"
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
              <p className="mt-1 text-[20px] font-bold text-[var(--ui-ink)]">
                {location.open_changes}
              </p>
            </div>
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.totalChanges}
              </p>
              <p className="mt-1 text-[20px] font-bold text-[var(--ui-ink)]">
                {changesQuery.data?.total ?? location.change_count}
              </p>
            </div>
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.lastChecked}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink)]">
                {fmtWhen(location.last_checked_at, copy.never, locale)}
              </p>
              <p className="mt-0.5 text-[10.5px] text-[var(--ui-ink-2)]">
                {copy.nextCheck}: {fmtWhen(location.next_check_at, copy.never, locale)}
              </p>
            </div>
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {copy.lastChanged}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink)]">
                {fmtWhen(location.last_changed_at, copy.never, locale)}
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
              <h2 className="text-[13px] font-bold text-[var(--ui-ink)]">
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
              <dl className="mt-3 grid gap-2.5 rounded-[8px] border border-[var(--ui-line)] p-3 sm:grid-cols-2 lg:grid-cols-3">
                {profileRows.map(([key, label]) => (
                  <div key={key} className="min-w-0">
                    <dt className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                      {label}
                    </dt>
                    <dd className="mt-0.5 break-words text-[11.5px] text-[var(--ui-ink)]">
                      {preview(fields[key], copy.noValue)}
                    </dd>
                  </div>
                ))}
              </dl>
              {fieldEntries.length > profileRows.length && (
                <details className="mt-2.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
                  <summary className="cursor-pointer text-[11.5px] font-bold text-deep-violet">
                    {copy.showAllFields.replace("{n}", String(fieldEntries.length))}
                  </summary>
                  <dl className="mt-2.5 grid gap-2 sm:grid-cols-2">
                    {fieldEntries.map(([key, value]) => (
                      <div key={key} className="min-w-0">
                        <dt className="font-mono text-[10px] text-[var(--ui-ink-2)]">
                          {key}
                        </dt>
                        <dd className="break-words text-[11px] text-[var(--ui-ink)]">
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
              <h2 className="text-[13px] font-bold text-[var(--ui-ink)]">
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
                            aria-label={`${copy.select} ${change.label} ${change.id}`}
                            checked={selectedChanges.has(change.id)}
                            disabled={!canRestore}
                            onChange={() => toggleChange(change.id)}
                          />
                        </td>
                        <td className="whitespace-nowrap px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                          {fmtWhen(change.detected_at, copy.never, locale)}
                        </td>
                        <td className="px-2 py-2.5 align-top font-semibold text-[var(--ui-ink)]">
                          {change.label}
                        </td>
                        <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                          {preview(change.old_value, copy.noValue)}
                        </td>
                        <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-ink)]">
                          {preview(change.new_value, copy.noValue)}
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
                              className="rounded-[8px] border border-[var(--ui-line)] px-2 py-1 text-[10.5px] font-semibold text-[var(--ui-ink)] disabled:opacity-50"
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
                <h2 className="text-[13px] font-bold text-[var(--ui-ink)]">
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
                          <p className="text-[12.5px] font-bold text-[var(--ui-ink)]">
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
                            {copy.severity}: {alert.severity}
                          </span>
                          <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                            {alert.status}
                          </span>
                        </div>
                      </div>
                      {changesList.length > 0 ? (
                        <ul className="mt-2 space-y-1 rounded-[8px] bg-[var(--ui-sunken)]/50 p-2 text-[11px]">
                          {changesList.map((item, idx) => (
                            <li key={idx} className="break-words">
                              <span className="font-semibold text-[var(--ui-ink)]">
                                {String(item.label || item.field || "Field")}:
                              </span>{" "}
                              <span className="text-[var(--ui-ink-2)]">
                                {preview(item.old, copy.noValue)}
                              </span>{" "}
                              →{" "}
                              <span className="font-semibold text-[var(--ui-ink)]">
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
                <h2 className="text-[13px] font-bold text-[var(--ui-ink)]">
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
                    {days}d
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
                      <strong className="text-[var(--ui-ink)]">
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
