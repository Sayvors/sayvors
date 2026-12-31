"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { formatGuardValue, isEmptyGuardValue } from "@/lib/guard-format";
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

const SUBMISSION_CHANNELS = [
  "google_redressal",
  "google_maps_edit",
  "safe_browsing",
  "registrar",
  "extortion_form",
  "other",
] as const;

const OUTCOMES = [
  "pending",
  "accepted",
  "rejected",
  "resolved",
  "no_response",
] as const;

function whitelistEligible(alert: GuardAlertRow): boolean {
  return (
    alert.alert_type === "FAKE_LISTING" ||
    alert.alert_type === "DUPLICATE_LISTING" ||
    WEBSITE_ALERT_TYPES.has(alert.alert_type)
  );
}

function isTerminalStatus(status: string): boolean {
  return status === "RESOLVED" || status === "IGNORED";
}

function fmt(value: unknown, locale: "en" | "ar"): string {
  const out = formatGuardValue(undefined, value, locale);
  return out || "—";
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
  const queryClient = useQueryClient();

  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [caseIdInput, setCaseIdInput] = useState("");
  const [submissionInput, setSubmissionInput] = useState("");
  const [outcomeInput, setOutcomeInput] = useState("");
  const [notesInput, setNotesInput] = useState("");
  const [submittedInput, setSubmittedInput] = useState(false);

  const copy = {
    back: ar ? "رجوع إلى التنبيهات والحالات" : "Back to Alerts & cases",
    loading: ar ? "جارٍ التحميل…" : "Loading…",
    notFound: ar ? "لم يتم العثور على هذا التنبيه." : "Alert not found.",
    error: ar ? "تعذّر تحميل التنبيه." : "Could not load this alert.",
    retry: ar ? "إعادة المحاولة" : "Retry",
    reportGuide: ar ? "دليل الإبلاغ" : "Report guide",
    maps: ar ? "فتح في الخرائط" : "Open in Maps",
    type: ar ? "النوع" : "Type",
    status: ar ? "الحالة" : "Status",
    severity: ar ? "الخطورة" : "Severity",
    source: ar ? "المصدر" : "Source",
    keyword: ar ? "الكلمة المفتاحية" : "Keyword",
    confidence: ar ? "الثقة" : "Confidence",
    firstSeen: ar ? "أول ظهور" : "First seen",
    lastSeen: ar ? "آخر ظهور" : "Last seen",
    reportedAt: ar ? "تاريخ الإبلاغ" : "Reported at",
    resolvedAt: ar ? "تاريخ الإغلاق" : "Resolved at",
    caseId: ar ? "رقم القضية" : "Case ID",
    outcome: ar ? "النتيجة" : "Outcome",
    placeId: ar ? "معرّف المكان" : "Place ID",
    detected: ar ? "ما الذي تغيّر / ما الذي رُصد" : "What changed / detected",
    expected: ar ? "القيمة المتوقعة" : "Expected value",
    notes: ar ? "ملاحظات" : "Notes",
    none: ar ? "لا يوجد" : "None",
    field: ar ? "الحقل" : "Field",
    before: ar ? "قبل" : "Before",
    after: ar ? "بعد" : "After",
    noDiff: ar
      ? "لا توجد فروقات فعلية بين القيم (قد تكون تعديلات معلّقة أو إعادة مزامنة)."
      : "No actual value differences (may be a pending edit or resync).",
    changedCount: (n: number) => (ar ? `تغييرات فعلية: ${n}` : `Actual changes: ${n}`),
    markReported: ar ? "تحديد كـ مُبلَّغ عنه" : "Mark reported",
    markResolved: ar ? "تحديد كـ مُغلق" : "Mark resolved",
    ignore: ar ? "تجاهل" : "Ignore",
    whitelist: ar ? "قائمة مسموحة" : "Whitelist",
    mediaDelete: ar ? "حذف الصورة من Google" : "Delete photo from Google",
    mediaDeleteConfirm: ar ? "تأكيد الحذف؟" : "Confirm delete?",
    caseTitle: ar ? "تسجيل القضية" : "Case record",
    caseHint: ar
      ? "سجّل رقم القضية وقناة الإبلاغ والنتيجة بعد الإبلاغ لدى Google."
      : "Record the case id, submission channel and outcome after reporting to Google.",
    caseIdInput: ar ? "رقم القضية (اختياري)" : "Case ID (optional)",
    submissionChannel: ar ? "قناة الإبلاغ" : "Submission channel",
    outcomeLabel: ar ? "النتيجة" : "Outcome",
    notesInput: ar ? "ملاحظات" : "Notes",
    submittedCheck: ar ? "تم الإرسال" : "Mark as submitted",
    saveCase: ar ? "حفظ القضية" : "Save case",
    saving: ar ? "جارٍ الحفظ…" : "Saving…",
    caseSaved: ar ? "تم حفظ بيانات القضية." : "Case record saved.",
    statusUpdated: ar ? "تم تحديث الحالة." : "Status updated.",
    whitelisted: ar ? "تمت الإضافة إلى القائمة المسموحة." : "Added to the whitelist.",
    mediaDeleted: ar ? "تم حذف الصورة من Google." : "Photo deleted from Google.",
    actionFailed: ar ? "تعذّر تنفيذ الإجراء." : "Could not apply that action.",
    choose: ar ? "اختر…" : "Choose…",
    noChoice: ar ? "بدون" : "None",
  };

  const query = useQuery({
    queryKey: ["guard", "alerts", alertId],
    queryFn: () =>
      apiFetch("/api/v1/guard/alerts?limit=200") as Promise<{ items: GuardAlertRow[] }>,
  });

  const alert = (query.data?.items ?? []).find((a) => a.id === alertId) ?? null;

  // Seed the case form once the alert arrives; later edits stay local until saved.
  useEffect(() => {
    if (!alert) return;
    setCaseIdInput(alert.case_id ?? "");
    setSubmissionInput(alert.submission_channel ?? "");
    setOutcomeInput(alert.outcome ?? "");
    setNotesInput(alert.notes ?? "");
    setSubmittedInput(Boolean(alert.reported_at));
  }, [alert?.id]); // eslint-disable-line react-hooks/exhaustive-deps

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

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["guard", "alerts"] }),
      queryClient.invalidateQueries({ queryKey: ["guard", "brand"] }),
      queryClient.invalidateQueries({ queryKey: ["guard", "brand-alerts"] }),
    ]);
    notifyGuardAlertsChanged();
    await query.refetch();
  };

  const updateStatus = async (status: "REPORTED" | "RESOLVED" | "IGNORED") => {
    if (!alert || busy) return;
    setBusy(status);
    setActionError(null);
    setNotice(null);
    try {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(alert.id)}/status`, {
        method: "POST",
        body: JSON.stringify({ status }),
      });
      setNotice(copy.statusUpdated);
      await refresh();
    } catch {
      setActionError(copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const whitelist = async () => {
    if (!alert || busy) return;
    setBusy("whitelist");
    setActionError(null);
    setNotice(null);
    try {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(alert.id)}/whitelist`, {
        method: "POST",
      });
      setNotice(copy.whitelisted);
      await refresh();
    } catch {
      setActionError(copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const deleteMedia = async () => {
    if (!alert || busy) return;
    setBusy("media-delete");
    setActionError(null);
    setNotice(null);
    try {
      await apiFetch(
        `/api/v1/guard/alerts/${encodeURIComponent(alert.id)}/media/delete`,
        { method: "POST" },
      );
      setNotice(copy.mediaDeleted);
      await refresh();
    } catch {
      setActionError(copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  const saveCase = async () => {
    if (!alert || busy) return;
    setBusy("case");
    setActionError(null);
    setNotice(null);
    try {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(alert.id)}/case`, {
        method: "POST",
        body: JSON.stringify({
          case_id: caseIdInput.trim() || null,
          submission_channel: submissionInput || null,
          outcome: outcomeInput || null,
          submitted: submittedInput,
          notes: notesInput.trim() || null,
        }),
      });
      setNotice(copy.caseSaved);
      await refresh();
    } catch {
      setActionError(copy.actionFailed);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        <Link
          href="/dashboard/protection?tab=alertsCases"
          className="text-[12px] font-bold text-deep-violet hover:underline"
        >
          ← {copy.back}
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

              {notice && (
                <p role="status" className="mt-3 rounded-[8px] border border-emerald-300 bg-emerald-50 px-3 py-2 text-[12px] text-emerald-700">
                  {notice}
                </p>
              )}
              {actionError && (
                <p role="alert" className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
                  {actionError}
                </p>
              )}

              <div className="mt-4 flex flex-wrap items-center gap-2">
                {alert.status === "OPEN" && (
                  <button
                    type="button"
                    onClick={() => void updateStatus("REPORTED")}
                    disabled={busy !== null}
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {copy.markReported}
                  </button>
                )}
                {!isTerminalStatus(alert.status) && (
                  <button
                    type="button"
                    onClick={() => void updateStatus("RESOLVED")}
                    disabled={busy !== null}
                    className="rounded-[8px] border border-deep-violet/30 bg-deep-violet/[0.06] px-3 py-1.5 text-[11.5px] font-bold text-deep-violet hover:bg-deep-violet/10 disabled:opacity-40"
                  >
                    {copy.markResolved}
                  </button>
                )}
                {!isTerminalStatus(alert.status) && (
                  <button
                    type="button"
                    onClick={() => void updateStatus("IGNORED")}
                    disabled={busy !== null}
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {copy.ignore}
                  </button>
                )}
                {whitelistEligible(alert) && !isTerminalStatus(alert.status) && (
                  <button
                    type="button"
                    onClick={() => void whitelist()}
                    disabled={busy !== null}
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {copy.whitelist}
                  </button>
                )}
                {alert.alert_type === "SUSPICIOUS_MEDIA" && !isTerminalStatus(alert.status) && (
                  <button
                    type="button"
                    onClick={() => void deleteMedia()}
                    disabled={busy !== null}
                    className="rounded-[8px] border border-red-300 bg-red-50 px-3 py-1.5 text-[11.5px] font-bold text-red-700 hover:bg-red-100 disabled:opacity-40"
                  >
                    {busy === "media-delete" ? copy.mediaDeleteConfirm : copy.mediaDelete}
                  </button>
                )}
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
              <h2 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.caseTitle}</h2>
              <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">{copy.caseHint}</p>
              <div className="mt-3 grid gap-3 sm:grid-cols-3">
                <label className="block text-[11px] font-bold text-[var(--ui-text)]">
                  {copy.caseIdInput}
                  <input
                    value={caseIdInput}
                    onChange={(e) => setCaseIdInput(e.target.value)}
                    maxLength={120}
                    className="mt-1 h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-normal text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                  />
                </label>
                <label className="block text-[11px] font-bold text-[var(--ui-text)]">
                  {copy.submissionChannel}
                  <select
                    value={submissionInput}
                    onChange={(e) => setSubmissionInput(e.target.value)}
                    className="mt-1 h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-normal text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                  >
                    <option value="">{copy.none}</option>
                    {SUBMISSION_CHANNELS.map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block text-[11px] font-bold text-[var(--ui-text)]">
                  {copy.outcomeLabel}
                  <select
                    value={outcomeInput}
                    onChange={(e) => setOutcomeInput(e.target.value)}
                    className="mt-1 h-9 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-normal text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                  >
                    <option value="">{copy.none}</option>
                    {OUTCOMES.map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label className="mt-3 block text-[11px] font-bold text-[var(--ui-text)]">
                {copy.notesInput}
                <textarea
                  value={notesInput}
                  onChange={(e) => setNotesInput(e.target.value)}
                  maxLength={1000}
                  rows={2}
                  className="mt-1 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-2 text-[12px] font-normal text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                />
              </label>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-text)]">
                  <input
                    type="checkbox"
                    checked={submittedInput}
                    onChange={(e) => setSubmittedInput(e.target.checked)}
                    className="h-4 w-4 accent-[var(--ui-ink)]"
                  />
                  {copy.submittedCheck}
                </label>
                <button
                  type="button"
                  onClick={() => void saveCase()}
                  disabled={busy !== null}
                  className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-bold text-white hover:bg-deep-violet/90 disabled:opacity-40"
                >
                  {busy === "case" ? copy.saving : copy.saveCase}
                </button>
              </div>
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
                                {c.label || c.field || "—"}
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
          </>
        )}
      </div>
    </div>
  );
}
