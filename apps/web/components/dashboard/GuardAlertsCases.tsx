"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import FilterBar from "@/components/shared/FilterBar";
import TablePagination from "@/components/shared/TablePagination";
import { apiFetch } from "@/lib/api-rag";
import { notifyGuardAlertsChanged } from "@/lib/guard-alerts-events";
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
  SUSPICIOUS_MEDIA: "Suspicious media",
  MEDIA: "Media",
  LOOKALIKE_DOMAIN: "Lookalike website",
  LOOKALIKE_WEBSITE: "Lookalike website",
  WEBSITE_IMPERSONATION: "Impersonation page",
  IMPERSONATION_PAGE: "Impersonation page",
  IMPERSONATION_AGENT: "Impersonation agent",
  UNAUTHORIZED_AGENT_SITE: "Impersonation agent",
  SUBDOMAIN: "Subdomain",
  UNEXPECTED_SUBDOMAIN: "Subdomain",
};

const STATUS_LABELS: Record<string, string> = {
  OPEN: "Open",
  REPORTED: "Reported",
  RESOLVED: "Resolved",
  IGNORED: "Ignored",
};

const STATUS_LABELS_AR: Record<string, string> = {
  OPEN: "مفتوح",
  REPORTED: "تم الإبلاغ",
  RESOLVED: "مُغلق",
  IGNORED: "متجاهل",
};

const TYPE_LABELS_AR: Record<string, string> = {
  FAKE_LISTING: "قائمة مزيفة",
  DATA_TAMPERED: "بيانات معدّلة",
  DUPLICATE_LISTING: "قائمة مكررة",
  REVIEW_ANOMALY: "شذوذ في التقييمات",
  SUSPICIOUS_MEDIA: "وسائط مشبوهة",
  MEDIA: "وسائط",
  LOOKALIKE_DOMAIN: "موقع شبيه",
  LOOKALIKE_WEBSITE: "موقع شبيه",
  WEBSITE_IMPERSONATION: "صفحة انتحال",
  IMPERSONATION_PAGE: "صفحة انتحال",
  IMPERSONATION_AGENT: "وكيل منتحل",
  UNAUTHORIZED_AGENT_SITE: "وكيل منتحل",
  SUBDOMAIN: "نطاق فرعي",
  UNEXPECTED_SUBDOMAIN: "نطاق فرعي",
};

const STATUS_TONES: Record<string, string> = {
  OPEN: "bg-red-100 text-red-700 dark:bg-red-500/15 dark:text-red-300",
  REPORTED: "bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
  RESOLVED: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
  IGNORED: "bg-ink/[0.06] text-ink/60 dark:bg-fog/[0.08] dark:text-fog/60",
};

const WEBSITE_ALERT_TYPES = new Set([
  "LOOKALIKE_DOMAIN",
  "LOOKALIKE_WEBSITE",
  "WEBSITE_IMPERSONATION",
  "IMPERSONATION_PAGE",
  "UNAUTHORIZED_AGENT_SITE",
  "IMPERSONATION_AGENT",
  "SUBDOMAIN",
  "UNEXPECTED_SUBDOMAIN",
]);

function whitelistEligible(alert: GuardAlertRow): boolean {
  return (
    alert.alert_type === "FAKE_LISTING" ||
    alert.alert_type === "DUPLICATE_LISTING" ||
    WEBSITE_ALERT_TYPES.has(alert.alert_type)
  );
}

function isTerminal(alert: GuardAlertRow): boolean {
  return alert.status === "RESOLVED" || alert.status === "IGNORED";
}

/**
 * Protection → Alerts & cases. The single alert surface for Protection:
 * lists guard alerts (fake listings, tampered profile data, website
 * impersonation, media) with bulk status/whitelist actions, and links to the
 * alert detail and report guide. Branch changes shows edit history instead;
 * Scanning & monitoring shows brand config and scan results.
 */
export default function GuardAlertsCases() {
  const { t, locale } = useI18n();
  const ar = locale === "ar";
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const query = useQuery({
    queryKey: ["guard", "alerts"],
    staleTime: 30_000,
    queryFn: () =>
      apiFetch("/api/v1/guard/alerts?limit=200") as Promise<GuardAlertsResponse>,
  });

  const copy = {
    title: t.ia.tabs.alertsCases,
    subtitle: ar
      ? "تنبيهات القوائم المزيفة وتعديل البيانات وانتحال الموقع عبر الويب."
      : "Fake listings, tampered profile data and website impersonation across your branches.",
    open: ar ? "مفتوح" : "Open",
    loading: ar ? "جارٍ التحميل…" : "Loading…",
    error: ar ? "تعذّر تحميل التنبيهات." : "Failed to load alerts.",
    retry: ar ? "إعادة المحاولة" : "Retry",
    empty: ar
      ? "لا توجد تنبيهات مفتوحة حالياً. كل شيء تحت السيطرة."
      : "No alerts right now. Everything looks clear.",
    unavailable: ar
      ? "لا تتضمن خطتك هذه القائمة. جرّب علامة «الفحص والمراقبة»."
      : "Alerts are not available on your current plan. Try the Scanning & monitoring tab.",
    selectAll: ar ? "تحديد الكل" : "Select all",
    selected: ar ? "محدد: {n}" : "{n} selected",
    markReported: ar ? "تحديد كـ مُبلَّغ عنه" : "Mark reported",
    markResolved: ar ? "تحديد كـ مُغلق" : "Mark resolved",
    whitelist: ar ? "قائمة مسموحة" : "Whitelist",
    reportedDone: ar ? "تم تحديد {n} تنبيه كـ مُبلَّغ عنه." : "{n} alert(s) marked reported.",
    resolvedDone: ar ? "تم إغلاق {n} تنبيه." : "{n} alert(s) marked resolved.",
    whitelistedDone: ar
      ? "تمت إضافة {n} إلى القائمة المسموحة."
      : "{n} item(s) added to the whitelist.",
    actionFailed: ar ? "تعذّر تنفيذ الإجراء." : "Could not apply that action.",
    filtersAria: ar ? "تصفية التنبيهات" : "Alert filters",
    all: ar ? "الكل" : "All",
    noMatches: ar
      ? "لا توجد تنبيهات تطابق هذه العوامل."
      : "No alerts match these filters.",
    clearFilters: ar ? "مسح التصفية" : "Clear filters",
    paginationAria: ar ? "صفحات التنبيهات" : "Alerts pages",
    table: {
      select: ar ? "تحديد" : "Select",
      type: ar ? "النوع" : "Type",
      listing: ar ? "القائمة" : "Listing",
      severity: ar ? "الخطورة" : "Severity",
      status: ar ? "الحالة" : "Status",
      firstSeen: ar ? "اكتُشف" : "First seen",
      case: ar ? "القضية" : "Case",
      actions: ar ? "إجراءات" : "Actions",
      maps: ar ? "الخرائط" : "Maps",
      guide: ar ? "دليل الإبلاغ" : "Report guide",
      openDetail: ar ? "فتح التفاصيل" : "Open details",
    },
  };

  const allRows = query.data?.items ?? [];
  const forbidden =
    query.isError && String((query.error as Error | null)?.message ?? "").includes("403");
  const openRows = allRows.filter((row) => row.status === "OPEN");
  const typeValues = Array.from(new Set(allRows.map((row) => row.alert_type))).sort();
  const rows = allRows.filter(
    (row) =>
      (!statusFilter || row.status === statusFilter) &&
      (!typeFilter || row.alert_type === typeFilter),
  );
  const safePage = Math.min(
    Math.max(1, page),
    Math.max(1, Math.ceil(rows.length / pageSize)),
  );
  const pageStart = (safePage - 1) * pageSize;
  const pagedRows = rows.slice(pageStart, pageStart + pageSize);
  const selectedRows = rows.filter((row) => selected.has(row.id));
  const selectableOpen = selectedRows.filter((row) => row.status === "OPEN").length;
  const selectableWhitelist = selectedRows.filter(whitelistEligible).length;
  const allSelected = rows.length > 0 && selectedRows.length === rows.length;

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleAll = () => {
    setSelected(allSelected ? new Set() : new Set(rows.map((row) => row.id)));
  };

  const changeStatusFilter = (value: string) => {
    setStatusFilter(value);
    setPage(1);
    setSelected(new Set());
  };
  const changeTypeFilter = (value: string) => {
    setTypeFilter(value);
    setPage(1);
    setSelected(new Set());
  };
  const clearFilters = () => {
    setStatusFilter("");
    setTypeFilter("");
    setPage(1);
    setSelected(new Set());
  };

  const refreshAlerts = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["guard", "alerts"] }),
      queryClient.invalidateQueries({ queryKey: ["guard", "brand"] }),
      queryClient.invalidateQueries({ queryKey: ["guard", "brand-alerts"] }),
    ]);
    notifyGuardAlertsChanged();
  };

  const bulkStatus = async (status: "REPORTED" | "RESOLVED") => {
    const ids = selectedRows
      .filter((row) =>
        status === "REPORTED" ? row.status === "OPEN" : !isTerminal(row),
      )
      .map((row) => row.id);
    if (!ids.length || busy) return;
    setBusy(status);
    setError(null);
    setNotice(null);
    try {
      const out = (await apiFetch("/api/v1/guard/alerts/bulk-status", {
        method: "POST",
        body: JSON.stringify({ alert_ids: ids, status }),
      })) as { updated?: number; skipped?: number };
      const n = out.updated ?? ids.length;
      setNotice(
        (status === "REPORTED" ? copy.reportedDone : copy.resolvedDone).replace(
          "{n}",
          String(n),
        ),
      );
      setSelected(new Set());
      await refreshAlerts();
    } catch {
      setError(copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const bulkWhitelist = async () => {
    const ids = selectedRows
      .filter((row) => whitelistEligible(row) && !isTerminal(row))
      .map((row) => row.id);
    if (!ids.length || busy) return;
    setBusy("whitelist");
    setError(null);
    setNotice(null);
    try {
      const out = (await apiFetch("/api/v1/guard/alerts/bulk-whitelist", {
        method: "POST",
        body: JSON.stringify({ alert_ids: ids }),
      })) as { updated?: number; skipped?: number };
      setNotice(
        copy.whitelistedDone.replace("{n}", String(out.updated ?? ids.length)),
      );
      setSelected(new Set());
      await refreshAlerts();
    } catch {
      setError(copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const typeLabel = (type: string) =>
    (ar ? TYPE_LABELS_AR[type] : TYPE_LABELS[type]) ?? type;
  const statusLabel = (status: string) =>
    (ar ? STATUS_LABELS_AR[status] : STATUS_LABELS[status]) ?? status;

  return (
    <div className="space-y-4 p-4 sm:p-6">
      <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-[15px] font-bold text-[var(--ui-text)]">{copy.title}</h2>
            <p className="mt-0.5 max-w-2xl text-[11.5px] text-[var(--ui-ink-2)]">{copy.subtitle}</p>
          </div>
          <div className="flex flex-wrap items-end justify-end gap-2">
            {query.data && (
              <span className="rounded-full bg-deep-violet/10 px-2.5 py-1 text-[11px] font-bold text-deep-violet">
                {copy.open} · {openRows.length}
              </span>
            )}
            {allRows.length > 0 && (
              <FilterBar
                ariaLabel={copy.filtersAria}
                groups={[
                  {
                    key: "status",
                    label: copy.table.status,
                    value: statusFilter,
                    onChange: changeStatusFilter,
                    options: [
                      { value: "", label: copy.all },
                      ...["OPEN", "REPORTED", "RESOLVED", "IGNORED"].map((status) => ({
                        value: status,
                        label: statusLabel(status),
                      })),
                    ],
                  },
                  {
                    key: "type",
                    label: copy.table.type,
                    value: typeFilter,
                    onChange: changeTypeFilter,
                    options: [
                      { value: "", label: copy.all },
                      ...typeValues.map((type) => ({
                        value: type,
                        label: typeLabel(type),
                      })),
                    ],
                  },
                ]}
              />
            )}
          </div>
        </div>

        {notice && (
          <p role="status" className="mt-3 rounded-[8px] border border-emerald-300 bg-emerald-50 px-3 py-2 text-[12px] text-emerald-700">
            {notice}
          </p>
        )}
        {error && (
          <p role="alert" className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
            {error}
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
        ) : allRows.length === 0 ? (
          <p className="mt-4 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
            {copy.empty}
          </p>
        ) : (
          <>
            {rows.length === 0 ? (
              <div className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] px-4 py-6 text-center">
                <p className="text-[12px] text-[var(--ui-ink-2)]">{copy.noMatches}</p>
                <button
                  type="button"
                  onClick={clearFilters}
                  className="mt-2 rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)]"
                >
                  {copy.clearFilters}
                </button>
              </div>
            ) : (
            <>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 px-3 py-2">
              <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-text)]">
                <input
                  type="checkbox"
                  checked={allSelected}
                  onChange={toggleAll}
                  aria-label={copy.selectAll}
                  className="h-4 w-4 accent-[var(--ui-ink)]"
                />
                {copy.selectAll}
              </label>
              {selectedRows.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] font-bold text-deep-violet">
                    {copy.selected.replace("{n}", String(selectedRows.length))}
                  </span>
                  <button
                    type="button"
                    onClick={() => void bulkStatus("REPORTED")}
                    disabled={busy !== null || selectableOpen === 0}
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {copy.markReported}
                  </button>
                  <button
                    type="button"
                    onClick={() => void bulkStatus("RESOLVED")}
                    disabled={busy !== null || selectedRows.every(isTerminal)}
                    className="rounded-[8px] border border-deep-violet/30 bg-deep-violet/[0.06] px-2.5 py-1 text-[11px] font-bold text-deep-violet hover:bg-deep-violet/10 disabled:opacity-40"
                  >
                    {copy.markResolved}
                  </button>
                  <button
                    type="button"
                    onClick={() => void bulkWhitelist()}
                    disabled={busy !== null || selectableWhitelist === 0}
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {copy.whitelist}
                  </button>
                </div>
              ) : null}
            </div>

            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[920px] table-fixed border-collapse text-start text-[11.5px]">
                <colgroup>
                  <col className="w-[5%]" />
                  <col className="w-[15%]" />
                  <col className="w-[25%]" />
                  <col className="w-[11%]" />
                  <col className="w-[12%]" />
                  <col className="w-[12%]" />
                  <col className="w-[9%]" />
                  <col className="w-[11%]" />
                </colgroup>
                <thead>
                  <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    <th className="px-2 py-2 text-start">
                      <span className="sr-only">{copy.table.select}</span>
                    </th>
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
                  {pagedRows.map((alert) => (
                    <tr
                      key={alert.id}
                      className="border-b border-[var(--ui-line)]/70 align-middle last:border-0"
                    >
                      <td className="px-2 py-2.5">
                        <input
                          type="checkbox"
                          checked={selected.has(alert.id)}
                          onChange={() => toggle(alert.id)}
                          aria-label={`${copy.table.select} ${alert.listing_name ?? alert.place_id}`}
                          className="h-4 w-4 accent-[var(--ui-ink)]"
                        />
                      </td>
                      <td className="px-2 py-2.5 font-semibold text-[var(--ui-text)]">
                        {typeLabel(alert.alert_type)}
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
                            <p className="truncate text-[11px] text-[var(--ui-ink-2)]">
                              {alert.address}
                            </p>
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
                          {statusLabel(alert.status)}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-2 py-2.5 text-[var(--ui-ink-2)]">
                        {new Date(alert.first_seen_at).toLocaleDateString(
                          ar ? "ar-SA-u-nu-latn" : "en-US",
                        )}
                      </td>
                      <td className="truncate px-2 py-2.5 text-[var(--ui-ink-2)]">
                        {alert.case_id ?? "—"}
                      </td>
                      <td className="px-2 py-2.5">
                        <div className="flex flex-wrap justify-end gap-1.5">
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
            <TablePagination
              total={rows.length}
              page={page}
              pageSize={pageSize}
              onPageChange={setPage}
              onPageSizeChange={(size) => {
                setPageSize(size);
                setPage(1);
              }}
              ariaLabel={copy.paginationAria}
            />
            </>
            )}
          </>
        )}
      </section>
    </div>
  );
}
