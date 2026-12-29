"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { formatGuardValue, isEmptyGuardValue } from "@/lib/guard-format";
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
  submission_channel: string | null;
}

type ChangeRow = {
  field?: string;
  label?: string;
  old?: unknown;
  new?: unknown;
  origin?: string;
};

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

function fmt(value: unknown, locale: "en" | "ar"): string {
  const out = formatGuardValue(undefined, value, locale);
  return out || "?";
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

export default function GuardAlertDetailPage({
  alertId: alertIdProp,
}: {
  alertId?: string;
} = {}) {
  const params = useParams<{ alertId: string }>();
  const rawId = params?.alertId;
  const alertId = alertIdProp || (Array.isArray(rawId) ? rawId[0] : rawId || "");
  const { locale } = useI18n();
  const ar = locale === "ar";
  const loc: "en" | "ar" = ar ? "ar" : "en";
  const copy = {
    back: ar ? "???? ??? ????????? ????????" : "Back to Alerts & cases",
    title: ar ? "?????? ???????" : "Alert detail",
    loading: ar ? "???? ????????" : "Loading?",
    notFound: ar ? "?? ??? ?????? ??? ??? ???????." : "Alert not found.",
    error: ar ? "????? ????? ???????." : "Could not load this alert.",
    retry: ar ? "????? ????????" : "Retry",
    reportGuide: ar ? "???? ???????" : "Report guide",
    maps: ar ? "??? ?? ???????" : "Open in Maps",
    type: ar ? "?????" : "Type",
    status: ar ? "??????" : "Status",
    severity: ar ? "???????" : "Severity",
    source: ar ? "??????" : "Source",
    keyword: ar ? "?????? ?????????" : "Keyword",
    confidence: ar ? "?????" : "Confidence",
    firstSeen: ar ? "??? ????" : "First seen",
    lastSeen: ar ? "??? ????" : "Last seen",
    reportedAt: ar ? "????? ???????" : "Reported at",
    resolvedAt: ar ? "????? ???????" : "Resolved at",
    caseId: ar ? "??? ??????" : "Case ID",
    outcome: ar ? "???????" : "Outcome",
    placeId: ar ? "????? ??????" : "Place ID",
    detected: ar ? "?? ???? ????? / ?? ???? ????" : "What changed / detected",
    expected: ar ? "?????? ????????" : "Expected value",
    notes: ar ? "???????" : "Notes",
    none: ar ? "?? ????" : "None",
    field: ar ? "?????" : "Field",
    before: ar ? "???" : "Before",
    after: ar ? "???" : "After",
    noDiff: ar ? "?? ???? ?????? ????? ??? ????? (?? ???? ??????? ?????? ?? ????? ??????)." : "No actual value differences (may be a pending edit or resync).",
    changedCount: (n: number) => (ar ? `??????? ?????: ${n}` : `Actual changes: ${n}`),
  };

  const query = useQuery({
    queryKey: ["guard", "alerts", alertId],
    queryFn: () =>
      apiFetch("/api/v1/guard/alerts?limit=200") as Promise<{ items: GuardAlertRow[] }>,
  });

  const alert = (query.data?.items ?? []).find((a) => a.id === alertId) ?? null;
  const dateLocale = ar ? "ar-SA-u-nu-latn" : "en-US";
  const fmtDate = (v: string | null | undefined) =>
    v ? new Date(v).toLocaleString(dateLocale) : copy.none;

  const rawChanges = Array.isArray(alert?.detected_value?.changes)
    ? (alert!.detected_value.changes as ChangeRow[])
    : [];
  const changedRows = rawChanges.filter((c) => !same(c.old, c.new));
  const rowsToShow = changedRows.length > 0 ? changedRows : rawChanges;

  const expectedEntries = Object.entries(alert?.expected_value ?? {}).filter(
    ([, v]) => !isEmptyGuardValue(v),
  );

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        <Link
          href="/dashboard/protection?tab=alertsCases"
          className="text-[12px] font-bold text-deep-violet hover:underline"
        >
          ? {copy.back}
        </Link>

        {query.isPending ? (
          <p className="text-[12px] text-[var(--ui-ink-2)]">{copy.loading}</p>
        ) : query.isError ? (
          <div className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
            {copy.error}{" "}
            <button type="button" onClick={() => void query.refetch()} className="font-bold underline">
              {copy.retry}
            </button>
          </div>
        ) : !alert ? (
          <p className="rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
            {copy.notFound}
          </p>
        ) : (
          <>
            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
                    {TYPE_LABELS[alert.alert_type] ?? alert.alert_type}
                  </p>
                  <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)]">
                    {alert.listing_name ?? alert.place_id}
                  </h1>
                  {alert.address && (
                    <p className="mt-1 text-[12px] text-[var(--ui-ink-2)]">{alert.address}</p>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {alert.google_maps_uri && (
                    <a
                      href={alert.google_maps_uri}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)]"
                    >
                      {copy.maps}
                    </a>
                  )}
                  <Link
                    href={`/dashboard/protection?tab=alertsCases&alert=${encodeURIComponent(alert.id)}&view=report-guide`}
                    className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-bold text-white hover:bg-deep-violet/90"
                  >
                    {copy.reportGuide}
                  </Link>
                </div>
              </div>

              <dl className="mt-4 grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
                {[
                  [copy.type, TYPE_LABELS[alert.alert_type] ?? alert.alert_type],
                  [copy.status, alert.status],
                  [copy.severity, alert.severity],
                  [copy.source, alert.source],
                  [copy.keyword, alert.source_keyword || copy.none],
                  [copy.confidence, alert.confidence != null ? String(alert.confidence) : copy.none],
                  [copy.firstSeen, fmtDate(alert.first_seen_at)],
                  [copy.lastSeen, fmtDate(alert.last_seen_at)],
                  [copy.reportedAt, fmtDate(alert.reported_at)],
                  [copy.resolvedAt, fmtDate(alert.resolved_at)],
                  [copy.caseId, alert.case_id || copy.none],
                  [copy.outcome, alert.outcome || copy.none],
                  [copy.placeId, alert.place_id],
                ].map(([label, value]) => (
                  <div key={label} className="min-w-0">
                    <dt className="text-[10.5px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                      {label}
                    </dt>
                    <dd className="mt-0.5 break-words text-[12.5px] font-medium text-[var(--ui-text)]">
                      {value}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.detected}</h2>
                {rawChanges.length > 0 && (
                  <span className="text-[11px] font-semibold text-[var(--ui-ink-2)]">
                    {copy.changedCount(changedRows.length)}
                  </span>
                )}
              </div>

              {rowsToShow.length > 0 ? (
                <>
                  {changedRows.length === 0 && (
                    <p className="mt-2 rounded-[8px] bg-amber-50 px-3 py-2 text-[11.5px] text-amber-800">
                      {copy.noDiff}
                    </p>
                  )}
                  <div className="mt-3 overflow-x-auto">
                    <table className="w-full min-w-[720px] border-collapse text-start text-[11.5px]">
                      <thead>
                        <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                          <th className="px-2 py-2 text-start">{copy.field}</th>
                          <th className="px-2 py-2 text-start">{copy.before}</th>
                          <th className="px-2 py-2 text-start">{copy.after}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rowsToShow.map((c, i) => {
                          const changed = !same(c.old, c.new);
                          return (
                            <tr key={`${c.field || i}-${i}`} className="border-b border-[var(--ui-line)]/70 align-top last:border-0">
                              <td className="px-2 py-2.5 font-semibold text-[var(--ui-text)]">
                                {c.label || c.field || "?"}
                                {!changed && (
                                  <span className="ms-1.5 rounded-full bg-ink/[0.05] px-1.5 py-0.5 text-[9px] font-bold uppercase text-ink/50 dark:bg-fog/[0.08] dark:text-fog/50">
                                    no diff
                                  </span>
                                )}
                              </td>
                              <td className="max-w-[320px] whitespace-pre-wrap break-words px-2 py-2.5 text-[var(--ui-ink-2)]" dir="auto">
                                {fmt(c.old, loc)}
                              </td>
                              <td className="max-w-[320px] whitespace-pre-wrap break-words px-2 py-2.5 text-[var(--ui-text)]" dir="auto">
                                {fmt(c.new, loc)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : (
                <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded-[8px] bg-[var(--ui-sunken)] p-3 text-[11px] leading-relaxed text-[var(--ui-ink-2)]" dir="auto">
                  {fmt(alert.detected_value, loc)}
                </pre>
              )}
            </section>

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
              <h2 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.expected}</h2>
              {expectedEntries.length > 0 ? (
                <dl className="mt-3 grid gap-x-6 gap-y-3 sm:grid-cols-2">
                  {expectedEntries.map(([key, value]) => (
                    <div key={key} className="min-w-0">
                      <dt className="text-[10.5px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                        {key.replace(/_/g, " ")}
                      </dt>
                      <dd className="mt-0.5 whitespace-pre-wrap break-words text-[12px] text-[var(--ui-text)]" dir="auto">
                        {fmt(value, loc)}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="mt-2 text-[12px] text-[var(--ui-ink-2)]">{copy.none}</p>
              )}
            </section>

            {alert.notes && (
              <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
                <h2 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.notes}</h2>
                <p className="mt-1 whitespace-pre-wrap text-[12px] text-[var(--ui-ink-2)]">{alert.notes}</p>
              </section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
