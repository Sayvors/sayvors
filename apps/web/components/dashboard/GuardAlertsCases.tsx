"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardAlertRow {
  id: string;
  alert_type: string;
  status: string;
  place_id: string;
  channel_id: string | null;
  listing_name: string | null;
  address: string | null;
  google_maps_uri: string | null;
  website_url: string | null;
  report_url: string;
  detected_value: Record<string, unknown>;
  expected_value: Record<string, unknown>;
  severity: string;
  confidence: number | null;
  source: string;
  source_keyword: string | null;
  first_seen_at: string;
  last_seen_at: string;
  reported_at: string | null;
  resolved_at: string | null;
  notes: string | null;
  case_id: string | null;
  outcome: string | null;
}

interface GuardAlertsResponse {
  items: GuardAlertRow[];
  total: number;
}

const TYPE_LABELS: Record<string, string> = {
  FAKE_LISTING: "Fake listing",
  DATA_TAMPERED: "Data tampered",
  DUPLICATE_LISTING: "Duplicate listing",
  REVIEW_ANOMALY: "Review anomaly",
  MEDIA: "Media",
  LOOKALIKE_WEBSITE: "Lookalike website",
  IMPERSONATION_PAGE: "Impersonation page",
  IMPERSONATION_AGENT: "Impersonation agent",
  SUBDOMAIN: "Subdomain",
};

const STATUS_LABELS: Record<string, string> = {
  OPEN: "Open",
  REPORTED: "Reported",
  RESOLVED: "Resolved",
  IGNORED: "Ignored",
};

const STATUS_TONES: Record<string, string> = {
  OPEN: "bg-red-100 text-red-700 dark:bg-red-500/15 dark:text-red-300",
  REPORTED: "bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
  RESOLVED: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
  IGNORED: "bg-ink/[0.06] text-ink/60 dark:bg-fog/[0.08] dark:text-fog/60",
};

/**
 * Protection → Alerts & cases. Lists guard alerts (fake listings, tampered
 * profile data, website impersonation, media) with their case status and
 * links to the report guide / Google Maps. This is intentionally a separate
 * view from Branch changes, which shows the edit-change history instead.
 */
export default function GuardAlertsCases() {
  const { t, locale } = useI18n();
  const [notice, setNotice] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ["guard", "alerts"],
    queryFn: () =>
      apiFetch("/api/v1/guard/alerts?limit=100") as Promise<GuardAlertsResponse>,
  });

  const copy = {
    title: t.ia.tabs.alertsCases,
    subtitle:
      locale === "ar"
        ? "تنبيهات القوائم المزيفة وتعديل البيانات وانتحال الموقع عبر الويب."
        : "Fake listings, tampered profile data and website impersonation across your branches.",
    open: locale === "ar" ? "مفتوح" : "Open",
    loading: locale === "ar" ? "جارٍ التحميل…" : "Loading…",
    error: locale === "ar" ? "تعذّر تحميل التنبيهات." : "Failed to load alerts.",
    retry: locale === "ar" ? "إعادة المحاولة" : "Retry",
    empty:
      locale === "ar"
        ? "لا توجد تنبيهات مفتوحة حالياً. كل شيء تحت السيطرة."
        : "No alerts right now. Everything looks clear.",
    unavailable:
      locale === "ar"
        ? "لا تتضمن خطتك هذه القائمة. جرّب علامة «الفحص والمراقبة»."
        : "Alerts are not available on your current plan. Try the Scanning & monitoring tab.",
    table: {
      type: locale === "ar" ? "النوع" : "Type",
      listing: locale === "ar" ? "القائمة" : "Listing",
      severity: locale === "ar" ? "الخطورة" : "Severity",
      status: locale === "ar" ? "الحالة" : "Status",
      firstSeen: locale === "ar" ? "اكتُشف" : "First seen",
      case: locale === "ar" ? "القضية" : "Case",
      actions: locale === "ar" ? "إجراءات" : "Actions",
      maps: locale === "ar" ? "الخرائط" : "Maps",
      guide: locale === "ar" ? "دليل الإبلاغ" : "Report guide",
    },
  };

  const rows = query.data?.items ?? [];
  const forbidden = query.isError && String((query.error as Error | null)?.message ?? "").includes("403");

  return (
    <div className="space-y-4 p-4 sm:p-6">
      <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-bold text-[var(--ui-text)]">{copy.title}</h2>
            <p className="mt-0.5 max-w-2xl text-[11.5px] text-[var(--ui-ink-2)]">{copy.subtitle}</p>
          </div>
          {query.data && (
            <span className="rounded-full bg-deep-violet/10 px-2.5 py-1 text-[11px] font-bold text-deep-violet">
              {copy.open} · {query.data.items.filter((a) => a.status === "OPEN").length}
            </span>
          )}
        </div>

        {notice && (
          <p role="status" className="mt-3 rounded-[8px] border border-emerald-300 bg-emerald-50 px-3 py-2 text-[12px] text-emerald-700">
            {notice}
          </p>
        )}

        {query.isPending ? (
          <p className="mt-4 text-[12px] text-[var(--ui-ink-2)]">{copy.loading}</p>
        ) : query.isError ? (
          <div className="mt-4 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
            {forbidden ? copy.unavailable : copy.error}{" "}
            <button type="button" onClick={() => void query.refetch()} className="font-bold underline">
              {copy.retry}
            </button>
          </div>
        ) : rows.length === 0 ? (
          <p className="mt-4 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
            {copy.empty}
          </p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[880px] table-fixed border-collapse text-start text-[11.5px]">
              <colgroup>
                <col className="w-[15%]" />
                <col className="w-[26%]" />
                <col className="w-[11%]" />
                <col className="w-[12%]" />
                <col className="w-[12%]" />
                <col className="w-[10%]" />
                <col className="w-[14%]" />
              </colgroup>
              <thead>
                <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  <th className="px-2 py-2 text-start">{copy.table.type}</th>
                  <th className="px-2 py-2 text-start">{copy.table.listing}</th>
                  <th className="px-2 py-2 text-start">{copy.table.severity}</th>
                  <th className="px-2 py-2 text-start">{copy.table.status}</th>
                  <th className="px-2 py-2 text-start">{copy.table.firstSeen}</th>
                  <th className="px-2 py-2 text-start">{copy.table.case}</th>
                  <th className="px-2 py-2 text-end">{copy.table.actions}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((alert) => (
                  <tr
                    key={alert.id}
                    className="border-b border-[var(--ui-line)]/70 align-middle last:border-0"
                  >
                    <td className="px-2 py-2.5 font-semibold text-[var(--ui-text)]">
                      {TYPE_LABELS[alert.alert_type] ?? alert.alert_type}
                    </td>
                    <td className="px-2 py-2.5">
                      <Link
                        href={`/dashboard/protection?tab=alertsCases&alert=${encodeURIComponent(alert.id)}`}
                        className="block min-w-0"
                      >
                        <p className="truncate font-semibold text-[var(--ui-text)] hover:text-deep-violet hover:underline">
                          {alert.listing_name ?? alert.place_id}
                        </p>
                        {alert.address && (
                          <p className="truncate text-[11px] text-[var(--ui-ink-2)]">{alert.address}</p>
                        )}
                      </Link>
                    </td>
                    <td className="px-2 py-2.5">
                      <span className="inline-flex items-center whitespace-nowrap rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-bold uppercase leading-4 text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65">
                        {alert.severity}
                      </span>
                    </td>
                    <td className="px-2 py-2.5">
                      <span
                        className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[10px] font-bold uppercase leading-4 ${
                          STATUS_TONES[alert.status] ?? "bg-ink/[0.06] text-ink/60"
                        }`}
                      >
                        {STATUS_LABELS[alert.status] ?? alert.status}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-2 py-2.5 text-[var(--ui-ink-2)]">
                      {new Date(alert.first_seen_at).toLocaleDateString(
                        locale === "ar" ? "ar-SA-u-nu-latn" : "en-US",
                      )}
                    </td>
                    <td className="truncate px-2 py-2.5 text-[var(--ui-ink-2)]">
                      {alert.case_id ?? "—"}
                    </td>
                    <td className="px-2 py-2.5">
                      <div className="flex justify-end gap-1.5">
                        {alert.google_maps_uri && (
                          <a
                            href={alert.google_maps_uri}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center whitespace-nowrap rounded-[6px] border border-[var(--ui-line)] px-2 py-1 text-[10.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)]"
                          >
                            {copy.table.maps}
                          </a>
                        )}
                        <Link
                          href={`/dashboard/protection?tab=alertsCases&alert=${encodeURIComponent(alert.id)}&view=report-guide`}
                          className="inline-flex items-center whitespace-nowrap rounded-[6px] border border-deep-violet/30 bg-deep-violet/5 px-2 py-1 text-[10.5px] font-bold text-deep-violet hover:bg-deep-violet/10"
                        >
                          {copy.table.guide}
                        </Link>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
