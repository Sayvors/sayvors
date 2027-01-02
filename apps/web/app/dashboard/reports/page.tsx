"use client";

import Image from "next/image";
import { useCallback, useEffect, useState } from "react";

import GoogleBusinessLogo from "@/components/channels/GoogleBusinessLogo";
import FilterBar from "@/components/shared/FilterBar";
import SectionUpgradeCard from "@/components/dashboard/SectionUpgradeCard";
import { SectionForbidden, useSectionAccess } from "@/components/dashboard/SectionGate";
import IssuesPage from "@/app/dashboard/issues/page";
import ReviewTicketsPage from "@/app/dashboard/reviews/issues/page";
import StaffPanel from "@/components/analytics/StaffPanel";
import StaffProfile from "@/components/analytics/StaffProfile";
import { sectionByKey } from "@/lib/dashboard-ia";
import { apiFetch } from "@/lib/api-rag";
import { API_BASE } from "@/lib/api-base";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Monthly location reports: generate, preview, download, delete.
 *
 * The archive is versioned - regenerating a month adds a version instead of
 * overwriting it - so the list is the history, newest first, each with its
 * own preview and delete. The preview image is page 1 rendered server-side
 * from the stored PDF; a report stored as HTML only falls back to the
 * branded placeholder.
 */

interface Report {
  id: string;
  channel_id: string;
  month: string;
  version: number;
  status: string;
  has_pdf: boolean;
  size_bytes: number;
  sent_at: string | null;
  created_at: string | null;
  overview: {
    health: number | null;
    grade: string | null;
    reviews: number | null;
    avg_rating: number | null;
    reply_rate: number | null;
    messages: number | null;
  } | null;
}

interface LocationChannel {
  id: string;
  display_name: string | null;
  status: string;
}

const COPY = {
  en: {
    title: "Reports",
    sub: "A monthly report per location: profile health, reviews, response times, visibility, tickets and what to fix next.",
    location: "Location",
    month: "Month",
    language: "Language",
    generate: "Generate report",
    generateAll: "Generate all locations",
    generatePortfolio: "One PDF for all locations",
    portfolio: "All locations",
    generating: "Building…",
    queued: "Queued {n} location(s). They appear here as they finish.",
    empty: "No reports yet. Pick a location and a month, then generate one.",
    allLocations: "All locations",
    version: "v{n}",
    preview: "Preview",
    download: "Download",
    delete: "Delete",
    reallyDelete: "Really delete?",
    emailed: "Emailed",
    pdf: "PDF",
    html: "HTML",
    health: "Health",
    replied: "Replied",
    loadFail: "Could not load the reports.",
    generateFail: "Could not generate the report.",
    deleteFail: "Could not delete the report.",
    retry: "Retry",
    close: "Close",
    dialogAria: "Report preview",
    history: "History",
    generateHint: "Pick the locations, month and language, then generate.",
    locationsLabel: "Locations",
    noMatches: "No reports match these filters.",
    clearFilters: "Clear filters",
    allMonths: "All months",
    combinedPdfHint:
      "All locations in one combined PDF instead of one report per location.",
  },
  ar: {
    title: "التقارير",
    sub: "تقرير شهري لكل موقع: صحة الملف، التقييمات، أوقات الاستجابة، الظهور، التذاكر، وما يجب إصلاحه.",
    location: "الموقع",
    month: "الشهر",
    language: "اللغة",
    generate: "إنشاء تقرير",
    generateAll: "إنشاء لكل المواقع",
    generatePortfolio: "ملف PDF واحد لكل المواقع",
    portfolio: "كل المواقع",
    generating: "جارٍ الإنشاء…",
    queued: "تم جدولة {n} موقعاً. تظهر هنا عند الانتهاء.",
    empty: "لا توجد تقارير بعد. اختر موقعاً وشهراً ثم أنشئ تقريراً.",
    allLocations: "كل المواقع",
    version: "إصدار {n}",
    preview: "معاينة",
    download: "تنزيل",
    delete: "حذف",
    reallyDelete: "حذف فعلاً؟",
    emailed: "أُرسل بالبريد",
    pdf: "PDF",
    html: "HTML",
    health: "الصحة",
    replied: "تم الرد",
    loadFail: "تعذّر تحميل التقارير.",
    generateFail: "تعذّر إنشاء التقرير.",
    deleteFail: "تعذّر حذف التقرير.",
    retry: "إعادة المحاولة",
    close: "إغلاق",
    dialogAria: "معاينة التقرير",
    history: "السجل",
    generateHint: "اختر المواقع والشهر واللغة ثم أنشئ التقرير.",
    locationsLabel: "المواقع",
    noMatches: "لا توجد تقارير تطابق هذه العوامل.",
    clearFilters: "مسح التصفية",
    allMonths: "كل الأشهر",
    combinedPdfHint:
      "كل المواقع في ملف PDF واحد بدلاً من تقرير لكل موقع.",
  },
};

type Copy = (typeof COPY)["en"];

function lastMonth(): string {
  const now = new Date();
  const prev = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 1, 1));
  return `${prev.getUTCFullYear()}-${String(prev.getUTCMonth() + 1).padStart(2, "0")}`;
}

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

type ReportsTab = "monthlyReport" | "customReportsExport" | "historyScheduling";
type ReportSection = "overview" | "review-topics" | "employee-mentions";
const REPORTS_SECTION = sectionByKey("reports");
const REPORT_TAB_ALIASES: Record<string, ReportsTab> = {
  monthly: "monthlyReport",
  monthlyReport: "monthlyReport",
  custom: "customReportsExport",
  export: "customReportsExport",
  customReportsExport: "customReportsExport",
  history: "historyScheduling",
  scheduling: "historyScheduling",
  historyScheduling: "historyScheduling",
};

export default function ReportsPage() {
  const { locale, t } = useI18n();
  const access = useSectionAccess(REPORTS_SECTION);
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const [tab, setTab] = useState<ReportsTab>("monthlyReport");
  const [reportSection, setReportSection] = useState<ReportSection>("overview");
  const [staffId, setStaffId] = useState("");
  const [locations, setLocations] = useState<LocationChannel[]>([]);
  const [generateScope, setGenerateScope] = useState<string>("all");
  const [combinedPdf, setCombinedPdf] = useState(false);
  const [month, setMonth] = useState(lastMonth);
  const [language, setLanguage] = useState<"en" | "ar">("en");
  const [generateOpen, setGenerateOpen] = useState(false);
  const [locationFilter, setLocationFilter] = useState("");
  const [monthFilter, setMonthFilter] = useState("");
  const [rows, setRows] = useState<Report[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [viewing, setViewing] = useState<Report | null>(null);
  const [bulkNotice, setBulkNotice] = useState<string | null>(null);

  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const raw = params.get("tab");
      if (raw && REPORT_TAB_ALIASES[raw]) setTab(REPORT_TAB_ALIASES[raw]);
      const rawSection = params.get("section");
      if (rawSection === "review-topics" || rawSection === "employee-mentions") {
        setReportSection(rawSection);
      }
      setStaffId(params.get("staff") || "");
    } catch {
      /* SSR / malformed query */
    }
  }, []);

  const selectReportTab = (next: ReportsTab) => {
    setTab(next);
    if (next !== "monthlyReport") {
      setReportSection("overview");
      setStaffId("");
    }
    try {
      const url = new URL(window.location.href);
      if (next === "monthlyReport") url.searchParams.delete("tab");
      else url.searchParams.set("tab", next);
      if (next !== "monthlyReport") {
        url.searchParams.delete("section");
        url.searchParams.delete("staff");
      }
      window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    } catch {
      /* non-browser */
    }
  };

  const selectReportSection = (next: ReportSection) => {
    setReportSection(next);
    if (next !== "employee-mentions") setStaffId("");
    try {
      const url = new URL(window.location.href);
      if (next === "overview") url.searchParams.delete("section");
      else url.searchParams.set("section", next);
      if (next !== "employee-mentions") url.searchParams.delete("staff");
      window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    } catch {
      /* non-browser */
    }
  };

  const load = useCallback(async () => {
    try {
      const data = await apiFetch("/api/v1/reports?limit=100");
      setRows(data as Report[]);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.loadFail);
      setRows([]);
    }
  }, [copy.loadFail]);

  useEffect(() => {
    void load();
    apiFetch("/api/v1/channels?limit=100").then(
      (data) => {
        const google = ((data.channels ?? []) as (LocationChannel & { platform: string })[])
          .filter((c) => c.platform === "google_reviews" && c.status === "active");
        setLocations(google);
      },
      () => setLocations([]),
    );
  }, [load]);

  // A delete confirmation that stays armed forever is a trap: reset it.
  useEffect(() => {
    if (!confirmId) return;
    const id = window.setTimeout(() => setConfirmId(null), 4000);
    return () => window.clearTimeout(id);
  }, [confirmId]);

  // Escape closes the viewer or the generate dialog, like every dialog in the app.
  useEffect(() => {
    if (!viewing && !generateOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setViewing(null);
        if (!busy) setGenerateOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [viewing, generateOpen, busy]);

  const generateFromDialog = async () => {
    if (busy) return;
    if (generateScope === "all" && locations.length === 0) return;
    if (generateScope !== "all" && !generateScope) return;
    setBusy(true);
    setError(null);
    setBulkNotice(null);
    try {
      if (generateScope === "all" && combinedPdf) {
        await apiFetch("/api/v1/reports/generate-portfolio", {
          method: "POST",
          body: JSON.stringify({ month, language }),
        });
        await load();
        setBulkNotice(copy.queued.replace("{n}", copy.portfolio));
      } else if (generateScope === "all") {
        const out = (await apiFetch("/api/v1/reports/generate-all", {
          method: "POST",
          body: JSON.stringify({ month, language }),
        })) as { queued?: number };
        setBulkNotice(copy.queued.replace("{n}", String(out?.queued ?? 0)));
        // They finish in the background: refresh the archive shortly after.
        window.setTimeout(() => void load(), 4000);
      } else {
        await apiFetch("/api/v1/reports/generate", {
          method: "POST",
          body: JSON.stringify({ channel_id: generateScope, month, language }),
        });
        await load();
      }
      setGenerateOpen(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.generateFail);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    if (confirmId !== id) {
      setConfirmId(id);
      return;
    }
    setConfirmId(null);
    setRows((prev) => (prev ?? []).filter((r) => r.id !== id)); // optimistic
    try {
      await apiFetch(`/api/v1/reports/${encodeURIComponent(id)}`, { method: "DELETE" });
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.deleteFail);
      await load(); // put it back if the server refused
    }
  };

  const nameOf = (id: string) =>
    id === "all-locations"
      ? copy.portfolio
      : locations.find((l) => l.id === id)?.display_name || id.slice(0, 8);
  const size = (n: number) => (n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`);
  const visible = rows ?? [];
  const monthOptions = Array.from(new Set(visible.map((r) => r.month)))
    .sort()
    .reverse();
  const filteredVisible = visible.filter(
    (r) =>
      (!locationFilter || r.channel_id === locationFilter) &&
      (!monthFilter || r.month === monthFilter),
  );

  const reportTabs: { key: ReportsTab; label: string }[] = [
    { key: "monthlyReport", label: t.ia.tabs.monthlyReport },
    { key: "customReportsExport", label: t.ia.tabs.customReportsExport },
    { key: "historyScheduling", label: t.ia.tabs.historyScheduling },
  ];
  const tabsBar = (
    <div
      role="tablist"
      aria-label={copy.title}
      className="flex w-full gap-1 overflow-x-auto rounded-[8px] bg-ink/[0.04] p-1 dark:bg-fog/[0.06] sm:w-auto"
    >
      {reportTabs.map((item) => (
        <button
          key={item.key}
          type="button"
          role="tab"
          aria-selected={tab === item.key}
          onClick={() => selectReportTab(item.key)}
          className={`inline-flex min-h-8 shrink-0 items-center rounded-[6px] px-2.5 py-1 text-[11px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 sm:min-h-9 sm:px-3.5 sm:py-1.5 sm:text-[12px] ${
            tab === item.key
              ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog"
              : "text-ink/65 hover:bg-white/60 hover:text-ink/80 dark:text-fog/65 dark:hover:bg-ink/40"
          }`}
        >
          {item.label}
        </button>
      ))}
    </div>
  );

  const sectionBar = tab === "monthlyReport" ? (
    <div
      role="group"
      aria-label={copy.title}
      className="flex flex-wrap gap-1.5"
    >
      {(
        [
          { key: "overview", label: t.ia.reportSections.overview },
          { key: "review-topics", label: t.ia.reportSections.reviewTopics },
          { key: "employee-mentions", label: t.ia.reportSections.employeeMentions },
        ] as const
      ).map((item) => (
        <button
          key={item.key}
          type="button"
          onClick={() => selectReportSection(item.key)}
          aria-pressed={reportSection === item.key}
          className={`rounded-full px-3 py-1 text-[11.5px] font-semibold transition ${
            reportSection === item.key
              ? "bg-deep-violet text-white"
              : "bg-ink/[0.04] text-ink/65 hover:bg-ink/[0.08] dark:bg-fog/[0.06] dark:text-fog/65"
          } ${FOCUS}`}
        >
          {item.label}
        </button>
      ))}
    </div>
  ) : null;

  if (!access.roleAllowed) return <SectionForbidden />;

  if (!access.packageAllowed) {
    return (
      <div className="team-ui h-full scroll-smooth overflow-y-auto p-4 pb-24 sm:p-6">
        <div className="w-full">
          <header className="min-w-0">
            <h1 className="text-[20px] font-bold text-[var(--ui-text)]">{copy.title}</h1>
            <p className="mt-0.5 max-w-2xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {t.ia.subtitles.reports}
            </p>
          </header>
          <div className="mt-6">
            <SectionUpgradeCard sectionLabel={copy.title} />
          </div>
        </div>
      </div>
    );
  }

  if (tab === "monthlyReport" && reportSection !== "overview") {
    return (
      <div className="team-ui h-full scroll-smooth overflow-y-auto p-4 pb-24 sm:p-6">
        <div className="w-full">
          <header className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h1 className="text-[20px] font-bold text-[var(--ui-text)]">{copy.title}</h1>
              <p className="mt-0.5 max-w-2xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {t.ia.subtitles.reports}
              </p>
            </div>
            {tabsBar}
          </header>
          <div className="mt-3">{sectionBar}</div>
          {reportSection === "review-topics" ? (
            <section className="mt-4 space-y-4">
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
                <h2 className="text-[14px] font-bold text-[var(--ui-text)]">
                  {t.ia.reportSections.reviewTopics}
                </h2>
                <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">
                  {t.ia.reportSections.reviewTopicsSub}
                </p>
              </div>
              <div className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
                <IssuesPage />
              </div>
              <div className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
                <ReviewTicketsPage />
              </div>
            </section>
          ) : (
            <section className="mt-4 space-y-4">
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-[14px] font-bold text-[var(--ui-text)]">
                      {t.ia.reportSections.employeeMentions}
                    </h2>
                    <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">
                      {t.ia.reportSections.employeeMentionsSub}
                    </p>
                  </div>
                  {staffId && (
                    <button
                      type="button"
                      onClick={() => selectReportSection("employee-mentions")}
                      className={`rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
                    >
                      {t.ia.reportSections.backToMentions}
                    </button>
                  )}
                </div>
              </div>
              <div className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
                {staffId ? <StaffProfile staffId={staffId} /> : <StaffPanel />}
              </div>
            </section>
          )}
        </div>
      </div>
    );
  }

  // The two auxiliary tabs are real views over existing report data (no new
  // backend): export links + archive/history and the current monthly cadence.
  if (tab !== "monthlyReport") {
    return (
      <div className="team-ui h-full scroll-smooth overflow-y-auto p-4 pb-24 sm:p-6">
        <div className="w-full">
          <header className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h1 className="text-[20px] font-bold text-[var(--ui-text)]">{copy.title}</h1>
              <p className="mt-0.5 max-w-2xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {t.ia.subtitles.reports}
              </p>
            </div>
            {tabsBar}
          </header>
          {error && (
            <div
              role="alert"
              className="mt-3 flex items-center gap-2 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200"
            >
              <span className="min-w-0 flex-1">{error}</span>
              <button type="button" onClick={() => void load()} className="underline underline-offset-2">
                {copy.retry}
              </button>
            </div>
          )}
          {tab === "customReportsExport" ? (
            <section className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
              <h2 className="text-[14px] font-bold text-[var(--ui-text)]">
                {t.ia.tabs.customReportsExport}
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">
                {copy.sub}
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setGenerateOpen(true);
                    selectReportTab("monthlyReport");
                  }}
                  disabled={locations.length === 0}
                  className={`h-9 rounded-[8px] bg-deep-violet px-4 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40 ${FOCUS}`}
                >
                  {copy.generate}
                </button>
              </div>
              {visible.length === 0 ? (
                <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] px-4 py-8 text-center text-[12.5px] text-[var(--ui-ink-2)]">
                  {copy.empty}
                </p>
              ) : (
                <ul className="mt-4 divide-y divide-[var(--ui-line)] rounded-[8px] border border-[var(--ui-line)]">
                  {visible.map((r) => (
                    <li key={r.id} className="flex flex-wrap items-center gap-3 px-3 py-2.5">
                      <span className="min-w-0 flex-1 truncate text-[12.5px] font-semibold text-[var(--ui-text)]">
                        {nameOf(r.channel_id)} — {r.month} ({copy.version.replace("{n}", String(r.version))})
                      </span>
                      <a
                        href={`${API_BASE}/api/v1/reports/${encodeURIComponent(r.id)}/download`}
                        className={`rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-on-ink)] ${FOCUS}`}
                      >
                        {copy.download}
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          ) : (
            <section className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
              <h2 className="text-[14px] font-bold text-[var(--ui-text)]">
                {t.ia.tabs.historyScheduling}
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">
                {copy.sub}
              </p>
              {visible.length === 0 ? (
                <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] px-4 py-8 text-center text-[12.5px] text-[var(--ui-ink-2)]">
                  {copy.empty}
                </p>
              ) : (
                <ul className="mt-4 divide-y divide-[var(--ui-line)] rounded-[8px] border border-[var(--ui-line)]">
                  {visible.map((r) => (
                    <li key={r.id} className="flex flex-wrap items-center gap-3 px-3 py-2.5">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[12.5px] font-semibold text-[var(--ui-text)]">
                          {nameOf(r.channel_id)} — {r.month} ({copy.version.replace("{n}", String(r.version))})
                        </p>
                        <p className="mt-0.5 text-[10.5px] text-[var(--ui-ink-2)]">
                          {r.created_at ? new Date(r.created_at).toLocaleDateString(locale === "ar" ? "ar" : "en") : ""}
                          {r.sent_at ? ` · ${copy.emailed}` : ""}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => setViewing(r)}
                        className={`rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
                      >
                        {copy.preview}
                      </button>
                      <a
                        href={`${API_BASE}/api/v1/reports/${encodeURIComponent(r.id)}/download`}
                        className={`rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-on-ink)] ${FOCUS}`}
                      >
                        {copy.download}
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </div>
        {viewing && (
          <div
            className="fixed inset-0 z-[90] flex items-center justify-center bg-ink/50 p-4"
            role="presentation"
            onClick={() => setViewing(null)}
          >
            <div
              role="dialog"
              aria-modal="true"
              aria-label={copy.dialogAria}
              onClick={(e) => e.stopPropagation()}
              className="flex h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-[8px] bg-[var(--ui-surface)] shadow-2xl"
            >
              <div className="flex flex-wrap items-center gap-2 border-b border-[var(--ui-line)] px-4 py-2.5">
                <GoogleBusinessLogo size={15} />
                <p className="min-w-0 flex-1 truncate text-[12.5px] font-bold text-[var(--ui-text)]">
                  {nameOf(viewing.channel_id)} — {viewing.month}
                </p>
                <button
                  type="button"
                  onClick={() => setViewing(null)}
                  aria-label={copy.close}
                  className={`rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)] ${FOCUS}`}
                >
                  {copy.close}
                </button>
              </div>
              <iframe
                title={copy.dialogAria}
                src={`${API_BASE}/api/v1/reports/${encodeURIComponent(viewing.id)}/download?inline=true`}
                className="min-h-0 flex-1 bg-white"
              />
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="team-ui h-full scroll-smooth overflow-y-auto p-4 pb-24 sm:p-6">
      <div className="w-full">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[20px] font-bold text-[var(--ui-text)]">{copy.title}</h1>
              <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
                {t.ia.pilotLabel}
              </span>
            </div>
            <p className="mt-0.5 max-w-2xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {copy.sub}
            </p>
          </div>
          {tabsBar}
        </header>

        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
          {sectionBar}
          <div className="flex flex-wrap items-center gap-2">
            <FilterBar
              ariaLabel={copy.title}
              groups={[
                {
                  key: "location",
                  label: copy.location,
                  value: locationFilter,
                  onChange: setLocationFilter,
                  options: [
                    { value: "", label: copy.allLocations },
                    ...locations.map((l) => ({
                      value: l.id,
                      label: l.display_name || l.id.slice(0, 8),
                    })),
                  ],
                },
                {
                  key: "month",
                  label: copy.month,
                  value: monthFilter,
                  onChange: setMonthFilter,
                  options: [
                    { value: "", label: copy.allMonths },
                    ...monthOptions.map((m) => ({ value: m, label: m })),
                  ],
                },
              ]}
            />
            <button
              type="button"
              onClick={() => setGenerateOpen(true)}
              aria-haspopup="dialog"
              disabled={locations.length === 0}
              className={`h-9 rounded-[8px] bg-deep-violet px-4 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40 ${FOCUS}`}
            >
              {copy.generate}
            </button>
          </div>
        </div>

        {bulkNotice && (
          <p role="status" className="mt-3 rounded-[8px] bg-deep-violet/[0.06] px-3 py-2 text-[12px] font-semibold text-deep-violet">
            {bulkNotice}
          </p>
        )}

        {error && (
          <div
            role="alert"
            className="mt-3 flex items-center gap-2 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200"
          >
            <span className="min-w-0 flex-1">{error}</span>
            <button type="button" onClick={() => void load()} className="underline underline-offset-2">
              {copy.retry}
            </button>
          </div>
        )}

        <div className="mt-4 flex items-baseline justify-between gap-2">
          <h2 className="text-[12px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
            {copy.history}
          </h2>
          <span className="text-[11px] tabular-nums text-[var(--ui-ink-2)]">
            {filteredVisible.length}
          </span>
        </div>

        {rows === null ? (
          <div className="mt-2 grid gap-3 sm:grid-cols-2" aria-hidden>
            {[0, 1].map((i) => (
              <div key={i} className="h-52 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
            ))}
          </div>
        ) : visible.length === 0 ? (
          <p className="mt-2 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-4 py-8 text-center text-[12.5px] text-[var(--ui-ink-2)]">
            {copy.empty}
          </p>
        ) : filteredVisible.length === 0 ? (
          <div className="mt-2 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-4 py-8 text-center">
            <p className="text-[12.5px] text-[var(--ui-ink-2)]">{copy.noMatches}</p>
            <button
              type="button"
              onClick={() => {
                setLocationFilter("");
                setMonthFilter("");
              }}
              className="mt-3 rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)]"
            >
              {copy.clearFilters}
            </button>
          </div>
        ) : (
          <ul className="mt-3 grid gap-2.5">
            {filteredVisible.map((r) => (
              <li
                key={r.id}
                className="group flex flex-col gap-3 rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 transition duration-200 hover:border-deep-violet/25 hover:shadow-[0_14px_30px_-24px_rgba(61,29,110,0.45)] sm:flex-row sm:items-center"
              >
                {/* Page 1 as the card's face: a real render, or a branded placeholder. */}
                <button
                  type="button"
                  onClick={() => setViewing(r)}
                  aria-label={`${copy.preview}: ${nameOf(r.channel_id)} ${r.month}`}
                  className={`relative block h-40 w-full shrink-0 overflow-hidden rounded-[8px] bg-[var(--ui-sunken)] sm:h-32 sm:w-24 ${FOCUS}`}
                >
                  {r.status === "ready" ? (
                    <img
                      src={`${API_BASE}/api/v1/reports/${encodeURIComponent(r.id)}/preview`}
                      alt=""
                      className="h-full w-full object-cover object-top transition duration-300 group-hover:scale-[1.02] group-hover:opacity-90"
                      onError={(e) => {
                        (e.currentTarget as HTMLImageElement).style.display = "none";
                      }}
                    />
                  ) : null}
                  <span className="absolute inset-0 flex flex-col items-center justify-center gap-1 text-[var(--ui-ink-2)]">
                    <Image src="/Sayvors_Icon.png" alt="" width={28} height={28} className="rounded-[8px] opacity-70" />
                    <span className="text-[10px] font-bold uppercase tracking-wide">
                      {r.month}
                    </span>
                  </span>
                  <span className="absolute start-1.5 top-1.5 rounded-full bg-[var(--ui-ink)] px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-[var(--ui-on-ink)]">
                    {copy.version.replace("{n}", String(r.version))}
                  </span>
                </button>

                <div className="flex min-w-0 flex-1 flex-col justify-center gap-1.5">
                  <p className="truncate text-[13.5px] font-bold text-[var(--ui-text)]">
                    {nameOf(r.channel_id)} · {r.month}
                  </p>
                  <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[10.5px] text-[var(--ui-ink-2)]">
                    <span>
                      {r.has_pdf ? copy.pdf : copy.html} · {size(r.size_bytes)}
                      {r.sent_at ? ` · ${copy.emailed}` : ""}
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-full bg-ink/[0.04] px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide text-[var(--ui-ink-2)] dark:bg-fog/[0.06]">
                      <GoogleBusinessLogo size={10} /> Google
                    </span>
                  </p>
                  {r.overview && (
                    <p className="flex flex-wrap gap-1">
                      {r.overview.health != null && (
                        <span className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-[9.5px] font-semibold text-deep-violet">
                          {copy.health} {r.overview.health}/100
                        </span>
                      )}
                      {r.overview.reviews != null && (
                        <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[9.5px] font-semibold text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65">
                          ★ {r.overview.avg_rating ?? "—"} · {r.overview.reviews}
                        </span>
                      )}
                      {r.overview.reply_rate != null && (
                        <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[9.5px] font-semibold text-emerald-600">
                          {copy.replied} {r.overview.reply_rate}%
                        </span>
                      )}
                    </p>
                  )}
                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                    <button
                      type="button"
                      onClick={() => setViewing(r)}
                      className={`rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
                    >
                      {copy.preview}
                    </button>
                    <a
                      href={`${API_BASE}/api/v1/reports/${encodeURIComponent(r.id)}/download`}
                      className={`rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-on-ink)] transition hover:opacity-90 ${FOCUS}`}
                    >
                      {copy.download}
                    </a>
                    <button
                      type="button"
                      onClick={() => void remove(r.id)}
                      className={`ms-auto rounded-[8px] px-2 py-1 text-[11px] font-semibold transition ${
                        confirmId === r.id
                          ? "bg-red-600 text-white"
                          : "text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
                      } ${FOCUS}`}
                    >
                      {confirmId === r.id ? copy.reallyDelete : copy.delete}
                    </button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      {viewing && (
        <div
          className="fixed inset-0 z-[90] flex items-center justify-center bg-ink/50 p-4"
          role="presentation"
          onClick={() => setViewing(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={copy.dialogAria}
            onClick={(e) => e.stopPropagation()}
            className="flex h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-[8px] bg-[var(--ui-surface)] shadow-2xl"
          >
            <div className="flex flex-wrap items-center gap-2 border-b border-[var(--ui-line)] px-4 py-2.5">
              <GoogleBusinessLogo size={15} />
              <p className="min-w-0 flex-1 truncate text-[12.5px] font-bold text-[var(--ui-text)]">
                {nameOf(viewing.channel_id)} · {viewing.month} ·{" "}
                {copy.version.replace("{n}", String(viewing.version))}
              </p>
              <a
                href={`${API_BASE}/api/v1/reports/${encodeURIComponent(viewing.id)}/download`}
                className="rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-on-ink)]"
              >
                {copy.download}
              </a>
              <button
                type="button"
                onClick={() => setViewing(null)}
                aria-label={copy.close}
                className={`rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)] ${FOCUS}`}
              >
                {copy.close}
              </button>
            </div>
            {/* Inline, so the browser renders the PDF (or the HTML) itself. */}
            <iframe
              title={copy.dialogAria}
              src={`${API_BASE}/api/v1/reports/${encodeURIComponent(viewing.id)}/download?inline=true`}
              className="min-h-0 flex-1 bg-white"
            />
          </div>
        </div>
      )}

      {generateOpen && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/50 p-4"
          role="presentation"
          onClick={() => {
            if (!busy) setGenerateOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="generate-report-title"
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] shadow-2xl"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--ui-line)] px-4 py-3 sm:px-5">
              <div className="min-w-0">
                <h2
                  id="generate-report-title"
                  className="text-[15px] font-bold text-[var(--ui-text)]"
                >
                  {copy.generate}
                </h2>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {copy.generateHint}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setGenerateOpen(false)}
                disabled={busy}
                className={`rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] disabled:opacity-40 ${FOCUS}`}
              >
                {copy.close}
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 sm:p-5">
              {error && (
                <p
                  role="alert"
                  className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700"
                >
                  {error}
                </p>
              )}
              <label className="block">
                <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                  {copy.locationsLabel}
                </span>
                <select
                  aria-label={copy.locationsLabel}
                  value={generateScope}
                  onChange={(e) => setGenerateScope(e.target.value)}
                  className="h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                >
                  <option value="all">{copy.allLocations}</option>
                  {locations.map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.display_name || l.id.slice(0, 8)}
                    </option>
                  ))}
                </select>
              </label>
              {generateScope === "all" && (
                <label className="flex items-start gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 px-3 py-2.5 text-[12px] font-semibold text-[var(--ui-text)]">
                  <input
                    type="checkbox"
                    checked={combinedPdf}
                    onChange={(e) => setCombinedPdf(e.target.checked)}
                    className="mt-0.5 h-4 w-4 accent-[var(--ui-ink)]"
                  />
                  <span>
                    {copy.generatePortfolio}
                    <span className="mt-0.5 block text-[10.5px] font-normal text-[var(--ui-ink-2)]">
                      {copy.combinedPdfHint}
                    </span>
                  </span>
                </label>
              )}
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                    {copy.month}
                  </span>
                  <input
                    type="month"
                    aria-label={copy.month}
                    value={month}
                    onChange={(e) => setMonth(e.target.value)}
                    className="h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                    {copy.language}
                  </span>
                  <select
                    aria-label={copy.language}
                    value={language}
                    onChange={(e) => setLanguage(e.target.value as "en" | "ar")}
                    className="h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                  >
                    <option value="en">English</option>
                    <option value="ar">العربية</option>
                  </select>
                </label>
              </div>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setGenerateOpen(false)}
                  disabled={busy}
                  className={`rounded-[8px] border border-[var(--ui-line)] px-3.5 py-2 text-[12px] font-semibold text-[var(--ui-text)] disabled:opacity-40 ${FOCUS}`}
                >
                  {copy.close}
                </button>
                <button
                  type="button"
                  onClick={() => void generateFromDialog()}
                  disabled={
                    busy ||
                    (generateScope === "all"
                      ? locations.length === 0
                      : !generateScope)
                  }
                  className={`rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40 ${FOCUS}`}
                >
                  {busy ? copy.generating : copy.generate}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
