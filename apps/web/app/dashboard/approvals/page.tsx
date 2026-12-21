"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

type ApprovalStatus = "pending" | "approved" | "rejected" | "all";

interface ApprovalSection {
  title?: string;
  text?: string;
}

interface ApprovalItem {
  id: string;
  kind: string;
  kind_label: string;
  status: string;
  target: Record<string, unknown>;
  title: string;
  text: string | null;
  sections: ApprovalSection[];
  citations: string[];
  warnings: string[];
  reviewer_note: string | null;
  editable: boolean;
  can_decide: boolean;
  created_at: string | null;
  updated_at: string | null;
  decided_at: string | null;
  decided_by: string | null;
  decision_note: string | null;
  executed_at: string | null;
  execution_kind: string | null;
  executable: boolean;
  will_execute: boolean;
  execution_attempts: number;
  result_ref: Record<string, unknown> | null;
  error: string | null;
}

interface ApprovalListResponse {
  items: ApprovalItem[];
  next_cursor: string | null;
}

interface DecisionResponse {
  request: ApprovalItem;
  executed: boolean;
  queued?: boolean;
  message: string;
}

const COPY = {
  en: {
    title: "Approvals",
    subtitle:
      "Drafts and action requests prepared by connected AI assistants. Draft-only requests record your decision; executable requests run after you approve and still re-check permissions and policy gates. Nothing is sent or published without your approval.",
    tabs: {
      pending: "Pending",
      approved: "Approved",
      rejected: "Rejected",
      all: "All",
    } as Record<ApprovalStatus, string>,
    refresh: "Refresh",
    loading: "Loading drafts…",
    loadMore: "Load more",
    empty: "No drafts match this filter.",
    loadFail: "Could not load drafts.",
    decideFail: "Could not record the decision.",
    created: "Created",
    target: "Target",
    reviewerNote: "Reviewer note",
    citations: "Grounding / citations",
    warnings: "Warnings",
    draftText: "Draft text",
    proposedChanges: "Proposed change",
    editHint: "You can edit single-text drafts before approving.",
    sections: "Draft sections",
    decisionNote: "Note for the audit trail (optional)",
    decisionNotePh: "e.g. tweaked wording, approved for follow-up",
    approve: "Approve",
    approveExecute: "Approve & execute",
    willExecute:
      "Approving executes this action through the existing Sayvors pipeline after re-checking permission and policy gates.",
    executedLabel: "Execution result",
    executionDetails: "Execution details",
    executionFailed: "Execution failed",
    queuedNote:
      "Queued for background execution. This page refreshes automatically until it finishes.",
    runningNote:
      "Running in the background. This page refreshes automatically until it finishes.",
    reject: "Reject",
    approving: "Approving…",
    rejecting: "Rejecting…",
    decided: "Decision recorded",
    decidedBy: "Decided",
    approvedNotice:
      "Approved. No message was sent or published; this draft records your decision only.",
    rejectedNotice: "Rejected. Nothing was sent or published.",
    noPermission: "You do not have permission to decide this draft or its branch.",
    notEditable: "Multi-section drafts cannot be edited here; reject and regenerate instead.",
    statusLabels: {
      pending: "Pending",
      approved: "Approved",
      queued: "Queued",
      rejected: "Rejected",
      executed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled",
      executing: "Running",
    } as Record<string, string>,
  },
  ar: {
    title: "الموافقات",
    subtitle:
      "مسودات وطلبات إجراء أعدّها مساعدو الذكاء الاصطناعي المرتبطون. الطلبات التي تسجّل القرار فقط تكتفي بالموافقة، أما الطلبات القابلة للتنفيذ فتعمل بعد موافقتك مع إعادة التحقق من الصلاحيات والسياسات. لا يُرسل أو يُنشر شيء دون موافقتك.",
    tabs: {
      pending: "قيد الانتظار",
      approved: "موافق عليها",
      rejected: "مرفوضة",
      all: "الكل",
    } as Record<ApprovalStatus, string>,
    refresh: "تحديث",
    loading: "جارٍ تحميل المسودات…",
    loadMore: "تحميل المزيد",
    empty: "لا توجد مسودات تطابق هذا الفلتر.",
    loadFail: "تعذّر تحميل المسودات.",
    decideFail: "تعذّر تسجيل القرار.",
    created: "أُنشئت",
    target: "الهدف",
    reviewerNote: "ملاحظة المراجع",
    citations: "المصادر / الأساس",
    warnings: "تنبيهات",
    draftText: "نص المسودة",
    proposedChanges: "التغيير المقترح",
    editHint: "يمكنك تعديل المسودات النصية قبل الموافقة.",
    sections: "أقسام المسودة",
    decisionNote: "ملاحظة لسجل التدقيق (اختياري)",
    decisionNotePh: "مثال: تم تعديل الصياغة، موافقة للمتابعة",
    approve: "موافقة",
    approveExecute: "موافقة وتنفيذ",
    willExecute:
      "الموافقة تنفّذ هذا الإجراء عبر مسار Sayvors الحالي بعد إعادة التحقق من الصلاحيات والسياسات.",
    executedLabel: "نتيجة التنفيذ",
    executionDetails: "تفاصيل التنفيذ",
    executionFailed: "فشل التنفيذ",
    queuedNote:
      "في قائمة الانتظار للتنفيذ في الخلفية. تُحدَّث هذه الصفحة تلقائياً حتى الانتهاء.",
    runningNote:
      "قيد التشغيل في الخلفية. تُحدَّث هذه الصفحة تلقائياً حتى الانتهاء.",
    reject: "رفض",
    approving: "جارٍ الموافقة…",
    rejecting: "جارٍ الرفض…",
    decided: "سُجّل القرار",
    decidedBy: "القرار",
    approvedNotice:
      "تمت الموافقة. لم تُرسل أي رسالة ولم يُنشر شيء؛ هذه المسودة تسجّل قرارك فقط.",
    rejectedNotice: "تم الرفض. لم يُرسل أو يُنشر شيء.",
    noPermission: "ليست لديك صلاحية لاتخاذ قرار بشأن هذه المسودة أو فرعها.",
    notEditable: "المسودات متعددة الأقسام لا يمكن تعديلها هنا؛ ارفضها وأعد إنشاءها.",
    statusLabels: {
      pending: "قيد الانتظار",
      approved: "موافق عليها",
      queued: "في قائمة الانتظار",
      rejected: "مرفوضة",
      executed: "مكتملة",
      failed: "فشلت",
      cancelled: "ملغاة",
      executing: "قيد التشغيل",
    } as Record<string, string>,
  },
};

function statusClass(status: string): string {
  if (status === "pending" || status === "queued") {
    return "bg-amber-500/15 text-amber-800 dark:text-amber-300";
  }
  if (status === "executing") {
    return "bg-sky-500/15 text-sky-700 dark:text-sky-300";
  }
  if (status === "approved" || status === "executed") {
    return "bg-emerald-600/15 text-emerald-700 dark:text-emerald-300";
  }
  if (status === "rejected" || status === "failed") {
    return "bg-red-500/15 text-red-700 dark:text-red-300";
  }
  return "bg-ink/[0.06] text-ink/55 dark:bg-fog/[0.08] dark:text-fog/55";
}

function formatWhen(value: string | null, locale: string): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(locale === "ar" ? "ar-SA" : undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function targetSummary(target: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(target || {})) {
    if (value === null || value === undefined || value === "") continue;
    if (Array.isArray(value)) {
      if (value.length) parts.push(`${key}: ${value.join(", ")}`);
    } else {
      parts.push(`${key}: ${String(value)}`);
    }
  }
  return parts.slice(0, 4).join(" · ") || "-";
}

export default function ApprovalsPage() {
  const { locale } = useI18n();
  const localeKey = locale === "ar" ? "ar" : "en";
  const copy = COPY[localeKey];
  const [status, setStatus] = useState<ApprovalStatus>("pending");
  const [items, setItems] = useState<ApprovalItem[] | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const requestSeq = useRef(0);

  const loadPage = useCallback(
    async (
      wanted: ApprovalStatus,
      cursor: string | null,
      append: boolean,
      options?: { silent?: boolean },
    ) => {
      const silent = options?.silent === true;
      const seq = ++requestSeq.current;
      if (!silent) {
        setError(null);
        if (append) {
          setLoadingMore(true);
        } else {
          setLoading(true);
          setItems(null);
        }
      }
      try {
        const params = new URLSearchParams();
        if (wanted !== "all") {
          params.set("status", wanted === "approved" ? "decided" : wanted);
        }
        params.set("limit", "50");
        if (cursor) params.set("cursor", cursor);
        const data = (await apiFetch(
          `/api/v1/mcp/approvals?${params.toString()}`,
        )) as ApprovalListResponse;
        if (seq !== requestSeq.current) return;
        setItems((current) => {
          if (!append || !current) return data.items;
          const seen = new Set(current.map((item) => item.id));
          return [...current, ...data.items.filter((item) => !seen.has(item.id))];
        });
        setNextCursor(data.next_cursor ?? null);
      } catch (e) {
        if (seq !== requestSeq.current) return;
        if (silent) return;
        setError(e instanceof Error ? e.message : copy.loadFail);
        if (!append) setItems([]);
      } finally {
        if (!silent && seq === requestSeq.current) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [copy.loadFail],
  );

  useEffect(() => {
    setEdits({});
    setNotes({});
    void loadPage(status, null, false);
  }, [status, loadPage]);

  const hasInFlight = (items || []).some(
    (item) => item.status === "queued" || item.status === "executing",
  );
  useEffect(() => {
    if (!hasInFlight) return;
    const timer = window.setInterval(() => {
      void loadPage(status, null, false, { silent: true });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [hasInFlight, status, loadPage]);

  const decide = async (item: ApprovalItem, decision: "approve" | "reject") => {
    if (busyId) return;
    setBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const body: { decision: "approve" | "reject"; note?: string; text?: string } = {
        decision,
      };
      const note = (notes[item.id] || "").trim();
      if (note) body.note = note;
      if (decision === "approve" && item.editable && edits[item.id] !== undefined) {
        body.text = edits[item.id];
      }
      const result = (await apiFetch(
        `/api/v1/mcp/approvals/${encodeURIComponent(item.id)}/decision`,
        { method: "POST", body: JSON.stringify(body) },
      )) as DecisionResponse;
      setItems((current) =>
        current
          ? current.map((row) =>
              row.id === item.id ? result.request : row,
            )
          : current,
      );
      setEdits((current) => {
        const next = { ...current };
        delete next[item.id];
        return next;
      });
      if (item.executable) {
        setNotice(result.message);
        if (decision === "approve" && status === "pending") {
          setStatus("approved");
        }
      } else {
        setNotice(
          decision === "approve" ? copy.approvedNotice : copy.rejectedNotice,
        );
      }
      window.dispatchEvent(new Event("mcp-approvals-changed"));
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.decideFail);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-3xl px-4 pb-16 pt-4 sm:px-0">
        <header className="mb-4">
        <h1 className="text-[22px] font-bold tracking-tight text-ink dark:text-fog">
          {copy.title}
        </h1>
        <p className="mt-1 max-w-2xl text-[12.5px] leading-relaxed text-ink/55 dark:text-fog/55">
          {copy.subtitle}
        </p>
      </header>

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div
          role="group"
          aria-label={copy.title}
          className="flex flex-wrap gap-1 rounded-[10px] border border-ink/[0.08] bg-white p-1 dark:border-fog/[0.1] dark:bg-ink"
        >
          {(["pending", "approved", "rejected", "all"] as ApprovalStatus[]).map(
            (tab) => (
              <button
                key={tab}
                type="button"
                aria-pressed={status === tab}
                onClick={() => {
                  setNotice(null);
                  setError(null);
                  setStatus(tab);
                }}
                className={`rounded-[8px] px-3 py-1.5 text-[12px] font-semibold transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 ${
                  status === tab
                    ? "bg-deep-violet text-white"
                    : "text-ink/65 hover:bg-ink/[0.05] dark:text-fog/65 dark:hover:bg-fog/[0.08]"
                }`}
              >
                {copy.tabs[tab]}
              </button>
            ),
          )}
        </div>
        <button
          type="button"
          onClick={() => void loadPage(status, null, false)}
          disabled={loading}
          className="ml-auto rounded-[8px] border border-ink/[0.12] bg-white px-3 py-1.5 text-[12px] font-semibold text-ink/70 transition hover:border-ink/25 disabled:opacity-50 dark:border-fog/[0.14] dark:bg-ink dark:text-fog/70 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
        >
          {copy.refresh}
        </button>
      </div>

      {notice && (
        <p
          role="status"
          className="mb-3 rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] font-medium text-emerald-800 dark:border-emerald-900/50 dark:bg-emerald-950/30 dark:text-emerald-300"
        >
          {notice}
        </p>
      )}
      {error && (
        <div
          role="alert"
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadPage(status, null, false)}
            className="rounded-[8px] border border-red-300 px-2.5 py-1 text-[11px] font-semibold hover:bg-red-100 dark:border-red-800 dark:hover:bg-red-900/30 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-red-500/40"
          >
            {copy.refresh}
          </button>
        </div>
      )}

      {loading ? (
        <div className="mt-4 space-y-3" aria-label={copy.loading}>
          {[0, 1, 2].map((index) => (
            <div
              key={index}
              aria-hidden
              className="h-28 animate-pulse rounded-[12px] bg-[var(--ui-sunken)]"
            />
          ))}
        </div>
      ) : items && items.length === 0 ? (
        <p className="mt-4 rounded-[12px] border border-ink/[0.07] bg-white px-4 py-8 text-center text-[12.5px] text-ink/50 dark:border-fog/[0.08] dark:bg-ink dark:text-fog/50">
          {copy.empty}
        </p>
      ) : (
        <ul className="mt-3 space-y-3">
          {(items || []).map((item) => {
            const editing = item.editable && item.can_decide && item.status === "pending";
            const currentText =
              edits[item.id] !== undefined ? edits[item.id] : item.text || "";
            const busy = busyId === item.id;
            return (
              <li
                key={item.id}
                className="rounded-[12px] border border-ink/[0.08] bg-white p-4 shadow-sm dark:border-fog/[0.1] dark:bg-ink"
              >
                <div className="flex flex-wrap items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-deep-violet dark:text-violet-light">
                        {item.kind_label}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${statusClass(item.status)}`}
                      >
                        {copy.statusLabels[item.status] || item.status}
                      </span>
                    </div>
                    <h2 className="mt-1.5 text-[14px] font-bold text-ink dark:text-fog">
                      {item.title}
                    </h2>
                    <p className="mt-0.5 text-[11px] text-ink/45 dark:text-fog/45">
                      {copy.created}: {formatWhen(item.created_at, localeKey)} ·{" "}
                      {copy.target}: {targetSummary(item.target)}
                    </p>
                  </div>
                </div>

                {item.reviewer_note && (
                  <p className="mt-2 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2 text-[11.5px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
                    <strong>{copy.reviewerNote}:</strong> {item.reviewer_note}
                  </p>
                )}

                {item.warnings.length > 0 && (
                  <div className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 dark:border-amber-900/50 dark:bg-amber-950/25">
                    <p className="text-[10.5px] font-bold uppercase tracking-wide text-amber-800 dark:text-amber-300">
                      {copy.warnings}
                    </p>
                    <ul className="mt-1 list-inside list-disc space-y-0.5 text-[11.5px] leading-relaxed text-amber-900/80 dark:text-amber-200/80">
                      {item.warnings.map((warning) => (
                        <li key={warning}>{warning}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {item.text && (
                  <div className="mt-3">
                    <label
                      htmlFor={`draft-${item.id}`}
                      className="block text-[10.5px] font-bold uppercase tracking-wide text-ink/50 dark:text-fog/50"
                    >
                      {item.executable ? copy.proposedChanges : copy.draftText}
                    </label>
                    {editing ? (
                      <>
                        <textarea
                          id={`draft-${item.id}`}
                          value={currentText}
                          onChange={(event) =>
                            setEdits((current) => ({
                              ...current,
                              [item.id]: event.target.value,
                            }))
                          }
                          rows={4}
                          className="mt-1 w-full rounded-[10px] border border-ink/[0.12] bg-white px-3 py-2 text-[12.5px] leading-relaxed text-ink focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 dark:border-fog/[0.14] dark:bg-ink dark:text-fog"
                        />
                        <p className="mt-0.5 text-[10.5px] text-ink/45 dark:text-fog/45">
                          {copy.editHint}
                        </p>
                      </>
                    ) : (
                      <p
                        id={`draft-${item.id}`}
                        className="mt-1 whitespace-pre-wrap rounded-[10px] border border-ink/[0.08] bg-[var(--ui-sunken)] px-3 py-2 text-[12.5px] leading-relaxed text-ink/85 dark:border-fog/[0.08] dark:bg-fog/[0.04] dark:text-fog/85"
                      >
                        {item.text}
                      </p>
                    )}
                  </div>
                )}

                {item.sections.length > 0 && (
                  <div className="mt-3 space-y-2">
                    <p className="text-[10.5px] font-bold uppercase tracking-wide text-ink/50 dark:text-fog/50">
                      {copy.sections}
                    </p>
                    {item.sections.map((section, index) => (
                      <div
                        key={`${item.id}-${index}`}
                        className="rounded-[8px] border border-ink/[0.07] bg-[var(--ui-sunken)] p-3 dark:border-fog/[0.08] dark:bg-fog/[0.04]"
                      >
                        <p className="text-[12px] font-semibold text-ink dark:text-fog">
                          {section.title || `#${index + 1}`}
                        </p>
                        <p className="mt-1 whitespace-pre-wrap text-[12px] leading-relaxed text-ink/75 dark:text-fog/75">
                          {section.text || ""}
                        </p>
                      </div>
                    ))}
                    {!item.editable && item.status === "pending" && item.can_decide && (
                      <p className="text-[10.5px] text-ink/45 dark:text-fog/45">
                        {copy.notEditable}
                      </p>
                    )}
                  </div>
                )}

                {item.citations.length > 0 && (
                  <details className="mt-3 text-[11.5px] text-ink/60 dark:text-fog/60">
                    <summary className="cursor-pointer font-semibold">
                      {copy.citations}
                    </summary>
                    <ul className="mt-1 list-inside list-disc space-y-0.5">
                      {item.citations.map((citation) => (
                        <li key={citation}>{citation}</li>
                      ))}
                    </ul>
                  </details>
                )}

                {item.status === "failed" && item.error && (
                  <div
                    role="alert"
                    className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
                  >
                    <strong>{copy.executionFailed}:</strong> {item.error}
                  </div>
                )}
                {item.status === "executed" && item.result_ref && (
                  <div className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2 text-[11px] text-ink/60 dark:bg-fog/[0.05] dark:text-fog/60">
                    {typeof item.result_ref.summary === "string" &&
                      item.result_ref.summary.trim() && (
                        <p className="text-[11.5px] font-medium text-ink/80 dark:text-fog/80">
                          {copy.executedLabel}: {item.result_ref.summary}
                        </p>
                      )}
                    <p className="mt-1 break-words">
                      <strong>
                        {typeof item.result_ref.summary === "string" &&
                        item.result_ref.summary.trim()
                          ? copy.executionDetails
                          : copy.executedLabel}
                        :
                      </strong>{" "}
                      {JSON.stringify(item.result_ref)}
                    </p>
                  </div>
                )}

                {item.status === "pending" && item.will_execute && (
                  <p className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-900/80 dark:border-amber-900/50 dark:bg-amber-950/25 dark:text-amber-200/80">
                    {copy.willExecute}
                  </p>
                )}

                {item.status === "queued" && (
                  <p className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-900/80 dark:border-amber-900/50 dark:bg-amber-950/25 dark:text-amber-200/80">
                    {copy.queuedNote}
                  </p>
                )}
                {item.status === "executing" && (
                  <p className="mt-3 rounded-[8px] border border-sky-200 bg-sky-50 px-3 py-2 text-[11.5px] leading-relaxed text-sky-900/80 dark:border-sky-900/50 dark:bg-sky-950/25 dark:text-sky-200/80">
                    {copy.runningNote}
                  </p>
                )}

                {item.status === "pending" && item.can_decide && (
                  <div className="mt-4 border-t border-ink/[0.07] pt-3 dark:border-fog/[0.08]">
                    <label
                      htmlFor={`note-${item.id}`}
                      className="block text-[10.5px] font-bold uppercase tracking-wide text-ink/50 dark:text-fog/50"
                    >
                      {copy.decisionNote}
                    </label>
                    <input
                      id={`note-${item.id}`}
                      value={notes[item.id] || ""}
                      onChange={(event) =>
                        setNotes((current) => ({
                          ...current,
                          [item.id]: event.target.value,
                        }))
                      }
                      placeholder={copy.decisionNotePh}
                      maxLength={1000}
                      className="mt-1 w-full rounded-[10px] border border-ink/[0.12] bg-white px-3 py-2 text-[12px] text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 dark:border-fog/[0.14] dark:bg-ink dark:text-fog"
                    />
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void decide(item, "approve")}
                        className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
                      >
                        {busy
                          ? copy.approving
                          : item.will_execute
                            ? copy.approveExecute
                            : copy.approve}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void decide(item, "reject")}
                        className="rounded-[8px] border border-red-300 px-4 py-2 text-[12px] font-semibold text-red-700 transition hover:bg-red-50 disabled:opacity-50 dark:border-red-900/60 dark:text-red-300 dark:hover:bg-red-950/30 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-red-500/40"
                      >
                        {busy ? copy.rejecting : copy.reject}
                      </button>
                    </div>
                  </div>
                )}

                {item.status === "pending" && !item.can_decide && (
                  <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2 text-[11.5px] text-ink/55 dark:bg-fog/[0.05] dark:text-fog/55">
                    {copy.noPermission}
                  </p>
                )}

                {item.status !== "pending" && (
                  <p className="mt-3 text-[11.5px] text-ink/55 dark:text-fog/55">
                    <strong>{copy.decided}:</strong>{" "}
                    {formatWhen(item.decided_at, localeKey)}
                    {item.decision_note ? ` · ${item.decision_note}` : ""}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {nextCursor && (
        <div className="mt-4 flex justify-center">
          <button
            type="button"
            disabled={loadingMore}
            onClick={() => void loadPage(status, nextCursor, true)}
            className="rounded-[8px] border border-ink/[0.12] bg-white px-4 py-2 text-[12px] font-semibold text-ink/70 transition hover:border-ink/25 disabled:opacity-50 dark:border-fog/[0.14] dark:bg-ink dark:text-fog/70 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
          >
            {copy.loadMore}
          </button>
        </div>
        )}
      </div>
    </div>
  );
}
