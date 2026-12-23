"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { mapsPlaceUrl } from "@/lib/google-links";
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

interface ScanDetail {
  id: string;
  brand_id: string;
  brand_name: string;
  source: string;
  status: string;
  queries: number;
  candidates: number;
  alerts_created: number;
  alerts: ScanAlert[];
  error: string | null;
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
    keywords: "Keywords searched",
    candidates: "Candidates checked",
    newAlerts: "New alerts",
    sourceManual: "Manual",
    sourceScheduled: "Scheduled",
    statusOk: "Completed",
    statusFailed: "Failed",
    errorTitle: "Scan error",
    alertsTitle: "Alerts created by this scan",
    alertsCount: "{n} alert(s)",
    noAlerts: "This scan created no new alerts.",
    noAlertsHint: "No new suspicious listings or unauthorized edits were found in this run.",
    openBrandProtection: "Open Brand protection",
    fakeListing: "Suspected fake listing",
    tampered: "Unauthorized edit",
    severity: "Severity",
    placeId: "Place ID",
    sourceKeyword: "Search keyword",
    firstSeen: "First seen",
    lastSeen: "Last seen",
    detectedTitle: "Suspicious listing details",
    expectedTitle: "Official profile details",
    changesTitle: "Changed fields",
    googleMaps: "Open on Google Maps",
    googleReport: "Open Google report form",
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
    keywords: "الكلمات المفحوصة",
    candidates: "النتائج المفحوصة",
    newAlerts: "تنبيهات جديدة",
    sourceManual: "يدوي",
    sourceScheduled: "مجدول",
    statusOk: "مكتمل",
    statusFailed: "فشل",
    errorTitle: "خطأ الفحص",
    alertsTitle: "التنبيهات التي أنشأها هذا الفحص",
    alertsCount: "{n} تنبيه",
    noAlerts: "لم يُنشئ هذا الفحص أي تنبيهات جديدة.",
    noAlertsHint: "لم تُعثر في هذا التشغيل على قوائم مزيفة جديدة أو تعديلات غير مصرح بها.",
    openBrandProtection: "فتح حماية النشاط",
    fakeListing: "قائمة مزيفة محتملة",
    tampered: "تعديل غير مصرح به",
    severity: "الخطورة",
    placeId: "معرّف المكان",
    sourceKeyword: "كلمة البحث",
    firstSeen: "أول ظهور",
    lastSeen: "آخر ظهور",
    detectedTitle: "تفاصيل القائمة المشبوهة",
    expectedTitle: "تفاصيل الملف الرسمي",
    changesTitle: "الحقول المتغيرة",
    googleMaps: "فتح في Google Maps",
    googleReport: "فتح نموذج بلاغ Google",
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
  [K in keyof (typeof COPY)["en"]]: K extends "labels" | "reasons"
    ? Record<string, string>
    : string;
};

function formatWhen(value: string | null, locale: string): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(locale === "ar" ? "ar-SA" : "en-US", {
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
    ([key, value]) => key !== "changes" && hasValue(value),
  );
  return (
    <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
      <h4 className="text-[11.5px] font-bold text-[var(--ui-ink)]">{title}</h4>
      {entries.length === 0 ? (
        <p className="mt-1.5 text-[11px] text-[var(--ui-ink-2)]">{copy.noDetails}</p>
      ) : (
        <dl className="mt-2 grid gap-1.5 text-[11px]">
          {entries.map(([key, value]) => (
            <div key={key} className="flex gap-2">
              <dt className="w-[120px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                {labelForKey(key, copy)}
              </dt>
              <dd className="min-w-0 break-words text-[var(--ui-ink)]">
                {key === "reasons" && Array.isArray(value) ? (
                  <span className="flex flex-wrap gap-1">
                    {value.map((item) => (
                      <span
                        key={String(item)}
                        className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-800"
                      >
                        {copy.reasons[String(item)] || String(item)}
                      </span>
                    ))}
                  </span>
                ) : key === "search_country" &&
                  String(value) === "worldwide" ? (
                  copy.worldwide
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

export default function GuardScanDetailPage() {
  const params = useParams<{ scanId?: string }>();
  const scanId = typeof params?.scanId === "string" ? params.scanId : "";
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
      <div className="mx-auto w-full max-w-5xl space-y-4 p-3 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
              {copy.eyebrow}
            </p>
            <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-ink)] sm:text-[24px]">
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
                  <p className="mt-1 text-[12.5px] font-bold text-[var(--ui-ink)]">
                    {scan.status === "ok" ? copy.statusOk : copy.statusFailed}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.trigger}
                  </p>
                  <p className="mt-1 text-[12.5px] font-bold text-[var(--ui-ink)]">
                    {scan.source === "manual" ? copy.sourceManual : copy.sourceScheduled}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.when}
                  </p>
                  <p className="mt-1 text-[12px] font-semibold text-[var(--ui-ink)]">
                    {formatWhen(scan.created_at, locale)}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.newAlerts}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-ink)]">
                    {scan.alerts_created}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.keywords}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-ink)]">
                    {scan.queries}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.candidates}
                  </p>
                  <p className="mt-1 text-[16px] font-bold text-[var(--ui-ink)]">
                    {scan.candidates}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5 sm:col-span-2">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {copy.brand}
                  </p>
                  <p className="mt-1 text-[12.5px] font-bold text-[var(--ui-ink)]">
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
            </section>

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <h2 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-ink)]">
                  {copy.alertsTitle}
                </h2>
                <span className="rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
                  {copy.alertsCount.replace("{n}", String(scan.alerts.length))}
                </span>
              </div>

              {scan.alerts.length === 0 ? (
                <div className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center">
                  <p className="text-[12.5px] font-semibold text-[var(--ui-ink)]">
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
                    const detected = alert.detected_value || {};
                    const expected = alert.expected_value || {};
                    const changes = Array.isArray(detected.changes)
                      ? (detected.changes as {
                          field?: string;
                          label?: string;
                          old?: unknown;
                          new?: unknown;
                        }[])
                      : [];
                    const maps =
                      mapsPlaceUrl(alert.place_id) ||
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
                          borderInlineStartColor: fake ? "#dc2626" : "#d97706",
                        }}
                        className="rounded-[8px] border border-s-4 border-[var(--ui-line)] bg-[var(--ui-surface)] p-4"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                  fake
                                    ? "bg-red-600 text-white"
                                    : "bg-amber-600 text-white"
                                }`}
                              >
                                {fake ? copy.fakeListing : copy.tampered}
                              </span>
                              <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                                {copy[statusKey(alert.status)]}
                              </span>
                              <span className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                                {copy.severity}: {alert.severity}
                              </span>
                            </div>
                            <p className="mt-2 text-[13.5px] font-bold text-[var(--ui-ink)]">
                              {alert.listing_name || alert.place_id}
                            </p>
                            {alert.address && (
                              <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">
                                {alert.address}
                              </p>
                            )}
                            <p className="mt-1 text-[10.5px] text-[var(--ui-ink-2)]">
                              {copy.placeId}: {alert.place_id}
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

                        {!fake && changes.length > 0 && (
                          <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3">
                            <h4 className="text-[11.5px] font-bold text-[var(--ui-ink)]">
                              {copy.changesTitle}
                            </h4>
                            <ul className="mt-2 space-y-1.5 text-[11.5px]">
                              {changes.map((item, idx) => (
                                <li key={`${alert.id}-${idx}`} className="text-[var(--ui-ink)]">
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
                            title={fake ? copy.detectedTitle : copy.changesTitle + " · " + copy.detectedTitle}
                            data={fake ? detected : { ...detected, changes: undefined }}
                            copy={copy}
                          />
                          <DetailBlock
                            title={copy.expectedTitle}
                            data={expected}
                            copy={copy}
                          />
                        </div>

                        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-3 text-[11.5px]">
                          {maps && (
                            <a
                              href={maps}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-ink)] transition hover:bg-[var(--ui-sunken)]"
                            >
                              {copy.googleMaps}
                            </a>
                          )}
                          {report && (
                            <a
                              href={report}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90"
                            >
                              {copy.googleReport}
                            </a>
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
