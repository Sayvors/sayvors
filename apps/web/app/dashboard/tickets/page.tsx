"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { fetchIssues, updateIssue } from "@/lib/api-analytics";
import {
  fetchTicketStats,
  fetchTickets,
  updateTicket,
  type Ticket,
  type TicketPatch,
} from "@/lib/api-tickets";
import { useI18n } from "@/lib/i18n/I18nProvider";
import Breadcrumbs from "@/components/Breadcrumbs";

/**
 * The unified ticket queue: complaints from reviews, comments, mentions and
 * DMs with a branch, a severity and an SLA countdown.
 *
 * The countdown is the point of the page: it re-renders every 30s, an
 * overdue ticket is visibly late (not just a stored timestamp), and the
 * ordering the API returns is already deadline-first. Actions are
 * acknowledge / resolve / dismiss, each writing back to the same row.
 */

const COPY = {
  en: {
    eyebrow: "UNIFIED QUEUE",
    title: "Tickets",
    sub: "Complaints from every channel in one queue, owned by a branch and measured against an SLA.",
    open: "Open",
    all: "All",
    resolved: "Resolved",
    dismissed: "Dismissed",
    overdue: "Overdue",
    resolvedToday: "Resolved today",
    avgResponse: "Avg first response",
    none: "—",
    dueIn: "Due in",
    lateBy: "Overdue by",
    severity: "Severity",
    branch: "Branch",
    allBranches: "All branches",
    refresh: "Refresh",
    retry: "Retry",
    loadFail: "Could not load tickets.",
    emptyTitle: "Nothing waiting",
    emptyBody: "New complaints from reviews, comments, mentions or DMs appear here automatically.",
    created: "Opened",
    firstResponse: "First response",
    resolution: "Resolution note",
    notePh: "What did you do about it?",
    saveNote: "Save note",
    saving: "Saving…",
    acknowledge: "Acknowledge",
    resolve: "Resolve",
    dismiss: "Dismiss",
    reopen: "Reopen",
    saveFail: "That action failed.",
    severityLabel: { critical: "Critical", high: "High", medium: "Medium", low: "Low" },
    statusLabel: { open: "Open", acknowledged: "Acknowledged", resolved: "Resolved", dismissed: "Dismissed" },
    sourceLabel: { review: "Review", comment: "Comment", mention: "Mention", dm: "DM", survey: "Survey", manual: "Manual", issue: "AI review issue" },
    allOrigins: "All origins",
    ticketOrigins: "Tickets",
    analyticsIssues: "AI review issues",
  },
  ar: {
    eyebrow: "قائمة موحّدة",
    title: "التذاكر",
    sub: "شكاوى من كل القنوات في قائمة واحدة، يملكها الفرع وتُقاس بموعد استجابة.",
    open: "مفتوحة",
    all: "الكل",
    resolved: "محلولة",
    dismissed: "مُهملة",
    overdue: "متأخرة",
    resolvedToday: "حُلّت اليوم",
    avgResponse: "متوسط أول استجابة",
    none: "—",
    dueIn: "متبقي",
    lateBy: "متأخرة بـ",
    severity: "الخطورة",
    branch: "الفرع",
    allBranches: "كل الفروع",
    refresh: "تحديث",
    retry: "إعادة المحاولة",
    loadFail: "تعذّر تحميل التذاكر.",
    emptyTitle: "لا يوجد ما ينتظر",
    emptyBody: "تظهر هنا تلقائياً الشكاوى الجديدة من التقييمات والتعليقات والإشارات والرسائل.",
    created: "أُنشئت",
    firstResponse: "أول استجابة",
    resolution: "ملاحظة الحل",
    notePh: "ماذا فعلت بشأنها؟",
    saveNote: "حفظ الملاحظة",
    saving: "جارٍ الحفظ…",
    acknowledge: "استلام",
    resolve: "حل",
    dismiss: "إهمال",
    reopen: "إعادة فتح",
    saveFail: "فشل الإجراء.",
    severityLabel: { critical: "حرجة", high: "عالية", medium: "متوسطة", low: "منخفضة" },
    statusLabel: { open: "مفتوحة", acknowledged: "مستلمة", resolved: "محلولة", dismissed: "مُهملة" },
    sourceLabel: { review: "تقييم", comment: "تعليق", mention: "إشارة", dm: "رسالة", survey: "استبيان", manual: "يدوية", issue: "مشكلة تقييم بالذكاء الاصطناعي" },
    allOrigins: "كل المصادر",
    ticketOrigins: "التذاكر",
    analyticsIssues: "مشاكل التقييمات بالذكاء الاصطناعي",
  },
} as const;

type Copy = (typeof COPY)["en"];

const SEVERITY_TONE: Record<Ticket["severity"], string> = {
  critical: "bg-red-50 text-red-600 ring-1 ring-red-200",
  high: "bg-amber-50 text-amber-700 ring-1 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-300",
  medium: "bg-deep-violet/[0.08] text-deep-violet ring-1 ring-deep-violet/15 dark:text-violet-soft",
  low: "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)] ring-1 ring-[var(--ui-line)]",
};

const STATUS_TONE: Record<Ticket["status"], string> = {
  open: "bg-amber-50 text-amber-700 ring-1 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-300",
  acknowledged: "bg-deep-violet/[0.08] text-deep-violet ring-1 ring-deep-violet/15 dark:text-violet-soft",
  resolved: "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300",
  dismissed: "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)] ring-1 ring-[var(--ui-line)]",
};

const SEVERITY_DOT: Record<Ticket["severity"], string> = {
  critical: "bg-red-500",
  high: "bg-amber-500",
  medium: "bg-deep-violet",
  low: "bg-ink/30 dark:bg-fog/30",
};

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

function fmtDuration(ms: number, locale: string): string {
  const ar = locale === "ar";
  const d = ar ? "ي" : "d";
  const h = ar ? "س" : "h";
  const m = ar ? "د" : "m";
  const minutes = Math.max(0, Math.round(Math.abs(ms) / 60000));
  if (minutes < 60) return `${minutes}${m}`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}${h} ${minutes % 60}${m}`;
  return `${Math.floor(hours / 24)}${d} ${hours % 24}${h}`;
}

function slaView(ticket: Ticket, now: number, locale: string): { text: string; tone: string } | null {
  if (!ticket.sla_due_at) return null;
  const due = new Date(ticket.sla_due_at).getTime();
  if (Number.isNaN(due)) return null;
  if (ticket.status === "resolved" || ticket.status === "dismissed") return null;
  const diff = due - now;
  if (diff < 0) {
    return { text: `${fmtDuration(diff, locale)}`, tone: "text-red-600 font-bold" };
  }
  if (diff < 60 * 60 * 1000) {
    return { text: `${fmtDuration(diff, locale)}`, tone: "text-amber-600 font-semibold" };
  }
  return { text: `${fmtDuration(diff, locale)}`, tone: "text-[var(--ui-ink-2)]" };
}

function TicketCard({
  ticket,
  copy,
  locale,
  branchName,
  onPatch,
  busy,
  initiallyOpen = false,
}: {
  ticket: Ticket;
  copy: Copy;
  locale: string;
  branchName: string | null;
  onPatch: (patch: TicketPatch) => void;
  busy: boolean;
  initiallyOpen?: boolean;
}) {
  const now = useNow(30_000);
  const [open, setOpen] = useState(initiallyOpen);
  const [note, setNote] = useState(ticket.resolution_note ?? "");
  const sla = slaView(ticket, now, locale);
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const closed = ticket.status === "resolved" || ticket.status === "dismissed";

  return (
    <article
      className={`overflow-hidden rounded-[8px] border bg-[var(--ui-surface)] transition ${
        closed
          ? "border-[var(--ui-line)] opacity-80"
          : ticket.overdue
            ? "border-red-200"
            : "border-[var(--ui-line)] hover:border-deep-violet/25"
      }`}
    >
      <div className="p-3.5 sm:p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="min-w-0 flex-1 rounded-[8px] text-start outline-none focus-visible:ring-2 focus-visible:ring-deep-violet/40"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span
                aria-hidden
                className={`h-2 w-2 shrink-0 rounded-full ${SEVERITY_DOT[ticket.severity]}`}
              />
              <span
                className={`inline-flex items-center rounded-full px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide ${SEVERITY_TONE[ticket.severity]}`}
              >
                {copy.severityLabel[ticket.severity]}
              </span>
              <span className="inline-flex items-center rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-[var(--ui-ink-2)]">
                {copy.sourceLabel[ticket.source as keyof typeof copy.sourceLabel] ?? ticket.source}
              </span>
              <span
                className={`inline-flex items-center rounded-full px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide ${STATUS_TONE[ticket.status]}`}
              >
                {copy.statusLabel[ticket.status]}
              </span>
            </div>

            <h3 dir="auto" className="mt-1.5 text-[14px] font-bold text-[var(--ui-text)]">
              {ticket.subject || ticket.source_ref}
            </h3>

            <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-[var(--ui-ink-2)]">
              {branchName && <span dir="auto" className="font-semibold text-[var(--ui-text)]">{branchName}</span>}
              {sla && (
                <span className={sla.tone}>
                  {ticket.overdue ? copy.lateBy : copy.dueIn} {sla.text}
                </span>
              )}
              <span>
                {copy.created}{" "}
                {ticket.created_at
                  ? new Date(ticket.created_at).toLocaleString(dateLocale, {
                      dateStyle: "medium",
                      timeStyle: "short",
                    })
                  : "—"}
              </span>
            </div>
          </button>

          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {(ticket.status === "open" || ticket.status === "acknowledged") && (
              <>
                {ticket.status === "open" && (
                  <button
                    type="button"
                    onClick={() => onPatch({ status: "acknowledged" })}
                    disabled={busy}
                    className="rounded-lg border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1.5 text-[10.5px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {copy.acknowledge}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onPatch({ status: "resolved", resolution_note: note })}
                  disabled={busy}
                  className="rounded-lg bg-deep-violet px-2.5 py-1.5 text-[10.5px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
                >
                  {copy.resolve}
                </button>
                <button
                  type="button"
                  onClick={() => onPatch({ status: "dismissed" })}
                  disabled={busy}
                  className="rounded-lg px-2 py-1.5 text-[10.5px] text-[var(--ui-ink-2)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                >
                  {copy.dismiss}
                </button>
              </>
            )}
            {closed && (
              <button
                type="button"
                onClick={() => onPatch({ status: "open" })}
                disabled={busy}
                className="rounded-lg border border-[var(--ui-line)] px-2.5 py-1.5 text-[10.5px] font-medium text-[var(--ui-ink-2)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
              >
                {copy.reopen}
              </button>
            )}
          </div>
        </div>
      </div>

      {open && (
        <div className="border-t border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3.5 sm:px-4">
          {ticket.body && (
            <p
              dir="auto"
              className="whitespace-pre-wrap rounded-[8px] border-s-2 border-deep-violet/50 bg-[var(--ui-sunken)] px-3 py-2.5 text-[12.5px] leading-5 text-[var(--ui-text)]"
            >
              {ticket.body}
            </p>
          )}
          <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px] sm:grid-cols-4">
            <div>
              <dt className="font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)] text-[9px]">{copy.branch}</dt>
              <dd className="text-[var(--ui-text)]">{branchName ?? "—"}</dd>
            </div>
            <div>
              <dt className="font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)] text-[9px]">{copy.severity}</dt>
              <dd className="text-[var(--ui-text)]">{copy.severityLabel[ticket.severity]}</dd>
            </div>
            <div>
              <dt className="font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)] text-[9px]">{copy.firstResponse}</dt>
              <dd className="text-[var(--ui-text)]">
                {ticket.first_response_at
                  ? new Date(ticket.first_response_at).toLocaleString(dateLocale, { dateStyle: "medium", timeStyle: "short" })
                  : "—"}
              </dd>
            </div>
            <div>
              <dt className="font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)] text-[9px]">{copy.dueIn}</dt>
              <dd className="text-[var(--ui-text)]">
                {ticket.sla_due_at
                  ? new Date(ticket.sla_due_at).toLocaleString(dateLocale, { dateStyle: "medium", timeStyle: "short" })
                  : "—"}
              </dd>
            </div>
          </dl>

          <label className="mt-3 block">
            <span className="text-[9px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
              {copy.resolution}
            </span>
            <textarea
              dir="auto"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              rows={2}
              maxLength={2000}
              placeholder={copy.notePh}
              className="mt-1 w-full resize-y rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2 text-[12.5px] leading-5 text-[var(--ui-text)] outline-none transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-line-strong)]"
            />
          </label>
          <div className="mt-2">
            <button
              type="button"
              onClick={() => onPatch({ resolution_note: note })}
              disabled={busy}
              className="rounded-lg bg-[var(--ui-ink)] px-3 py-1.5 text-[11px] font-semibold text-[var(--ui-on-ink)] transition hover:opacity-90 disabled:opacity-40"
            >
              {busy ? copy.saving : copy.saveNote}
            </button>
          </div>
        </div>
      )}
    </article>
  );
}

interface ReviewIssueRow {
  id: string;
  ticket_number: string | null;
  status: string;
  priority: string;
  channel_id: string | null;
  summary: string | null;
  review_text: string | null;
  created_at: string | null;
}

const ISSUE_STATUS_TO_TICKET: Record<string, Ticket["status"]> = {
  new: "open",
  open: "open",
  in_progress: "acknowledged",
  resolved: "resolved",
  closed: "dismissed",
};
const TICKET_STATUS_TO_ISSUE: Record<string, string> = {
  open: "open",
  acknowledged: "in_progress",
  resolved: "resolved",
  dismissed: "closed",
};
const ISSUE_PRIORITY_TO_SEVERITY: Record<string, Ticket["severity"]> = {
  critical: "critical",
  high: "high",
  medium: "medium",
  low: "low",
};

/** Review-engine tickets (TK-000001...) are the ones announced in the bell. */
function issueToTicket(row: ReviewIssueRow): Ticket {
  const number = row.ticket_number || "Ticket";
  return {
    id: `issue:${row.id}`,
    tenant_id: "",
    channel_id: row.channel_id,
    source: "review",
    source_ref: number,
    subject: `${number}: ${(row.summary || row.review_text || "Review issue").slice(0, 140)}`,
    body: row.review_text || row.summary || "",
    severity: ISSUE_PRIORITY_TO_SEVERITY[row.priority] || "medium",
    status: ISSUE_STATUS_TO_TICKET[row.status] || "open",
    sla_minutes: 0,
    sla_due_at: null,
    overdue: false,
    first_response_at: null,
    resolved_at: null,
    assigned_to: null,
    resolution_note: null,
    created_at: row.created_at,
    updated_at: row.created_at,
  };
}

const LOCATION_ISSUE_STATUS_TO_TICKET: Record<string, Ticket["status"]> = {
  open: "open",
  in_progress: "acknowledged",
  done: "resolved",
  dismissed: "dismissed",
};
const TICKET_STATUS_TO_LOCATION_ISSUE: Record<string, string> = {
  open: "open",
  acknowledged: "in_progress",
  resolved: "done",
  dismissed: "dismissed",
};

/** AI-extracted recurring problems from negative Google reviews. */
function locationIssueToTicket(row: {
  id: string;
  channel_id: string;
  title: string;
  detail: string;
  status: string;
  negative_count: number;
  first_seen_at: string;
}): Ticket {
  return {
    id: `location-issue:${row.id}`,
    tenant_id: "",
    channel_id: row.channel_id || null,
    source: "issue",
    source_ref: `issue:${row.id}`,
    subject: row.title,
    body: row.detail,
    severity: row.negative_count >= 3 ? "high" : "medium",
    status: LOCATION_ISSUE_STATUS_TO_TICKET[row.status] || "open",
    sla_minutes: 0,
    sla_due_at: null,
    overdue: false,
    first_response_at: null,
    resolved_at: null,
    assigned_to: null,
    resolution_note: null,
    created_at: row.first_seen_at,
    updated_at: row.first_seen_at,
  };
}

export default function TicketsPage({
  initialStatus = "open",
  initialSeverity = "",
  initialBranch = "",
  focusTicket = "",
}: {
  initialStatus?: string;
  initialSeverity?: string;
  initialBranch?: string;
  focusTicket?: string;
} = {}) {
  const { t, locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const queryClient = useQueryClient();
  const [status, setStatus] = useState(initialStatus);
  const [severity, setSeverity] = useState(initialSeverity);
  const [branch, setBranch] = useState(initialBranch);
  const [origin, setOrigin] = useState<"all" | "tickets" | "issues">("all");
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const statsQuery = useQuery({
    queryKey: ["ticket-stats"],
    queryFn: fetchTicketStats,
    refetchInterval: 60_000,
  });
  const focusQuery = useQuery({
    queryKey: ["tickets", "focus", focusTicket],
    queryFn: () => apiFetch(`/api/v1/tickets/${encodeURIComponent(focusTicket)}`) as Promise<Ticket>,
    enabled: Boolean(focusTicket),
    retry: false,
  });
  const channelsQuery = useQuery({
    queryKey: ["tickets-channels"],
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return (data.channels ?? []) as { id: string; display_name: string | null; platform: string }[];
    },
  });
  const listQuery = useQuery({
    queryKey: ["tickets", status, severity, branch],
    queryFn: () =>
      fetchTickets({
        status: status || undefined,
        severity: severity || undefined,
        channel_id: branch || undefined,
      }),
  });
  // Bell announcements are ReviewIssue rows (TK-000001...), not the legacy
  // tickets table. Show them in the same Open queue, all branches by default.
  const issueQuery = useQuery({
    queryKey: ["tickets", "review-issues"],
    queryFn: () =>
      apiFetch("/api/v1/reviews/issues?ticketed=true&limit=200") as Promise<{
        issues: ReviewIssueRow[];
        total: number;
      }>,
    staleTime: 30_000,
  });
  // AI-extracted review issues (formerly the standalone /dashboard/issues page)
  // live in the same Tickets queue, tagged with the "AI review issue" origin.
  const analyticsIssuesQuery = useQuery({
    queryKey: ["tickets", "analytics-issues"],
    queryFn: () => fetchIssues(),
    staleTime: 30_000,
  });

  const patch = useMutation({
    mutationFn: ({ id, body }: { id: string; body: TicketPatch }) => {
      if (id.startsWith("issue:")) {
        const issueId = id.slice("issue:".length);
        const issueStatus = body.status ? TICKET_STATUS_TO_ISSUE[body.status] : undefined;
        return apiFetch(`/api/v1/reviews/issues/${encodeURIComponent(issueId)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: issueStatus }),
        });
      }
      if (id.startsWith("location-issue:")) {
        const issueId = id.slice("location-issue:".length);
        return updateIssue(issueId, {
          status: body.status
            ? (TICKET_STATUS_TO_LOCATION_ISSUE[body.status] as "open" | "in_progress" | "done" | "dismissed")
            : undefined,
          resolution_note: body.resolution_note,
        });
      }
      return updateTicket(id, body);
    },
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
      void queryClient.invalidateQueries({ queryKey: ["ticket-stats"] });
    },
    onError: (e) => setActionError(e instanceof Error ? e.message : copy.saveFail),
    onSettled: () => setBusyId(null),
  });

  const branchNames = new Map(
    (channelsQuery.data ?? []).map((c) => [c.id, c.display_name ?? c.platform]),
  );
  const stats = statsQuery.data;
  const allIssueTickets = (issueQuery.data?.issues ?? []).map(issueToTicket);
  const matchesFilters = (ticket: Ticket) =>
    (!status || (status === "open"
      ? ticket.status === "open" || ticket.status === "acknowledged"
      : ticket.status === status)) &&
    (!severity || ticket.severity === severity) &&
    (!branch || ticket.channel_id === branch);
  const issueItems =
    origin === "issues" ? [] : allIssueTickets.filter(matchesFilters);
  const listItems =
    origin === "issues"
      ? []
      : (listQuery.data?.items ?? []).filter(
          (ticket) => !issueItems.some((issue) => issue.source_ref === ticket.source_ref),
        );
  const analyticsItems =
    origin === "tickets"
      ? []
      : (analyticsIssuesQuery.data?.items ?? [])
          .map(locationIssueToTicket)
          .filter(matchesFilters);
  const focused = focusQuery.data;
  const combined = [...analyticsItems, ...issueItems, ...listItems];
  const items =
    focused && !combined.some((ticket) => ticket.id === focused.id)
      ? [focused, ...combined]
      : combined;
  const issueOpenCount = allIssueTickets.filter(
    (ticket) =>
      (ticket.status === "open" || ticket.status === "acknowledged") &&
      (!branch || ticket.channel_id === branch),
  ).length;
  const analyticsOpenCount = (analyticsIssuesQuery.data?.items ?? []).filter(
    (row) => row.status === "open" || row.status === "in_progress",
  ).length;

  const statusChips: { key: string; label: string }[] = [
    { key: "open", label: copy.open },
    { key: "", label: copy.all },
    { key: "resolved", label: copy.resolved },
    { key: "dismissed", label: copy.dismissed },
  ];

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        <Breadcrumbs
          items={[
            { label: t.nav.dashboard, href: "/dashboard" },
            { label: t.ia.features.tickets },
          ]}
        />
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
              {copy.eyebrow}
            </p>
            <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[24px]">
              {copy.title}
            </h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:text-[13px]">
              {copy.sub}
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              void queryClient.invalidateQueries({ queryKey: ["tickets"] });
              void queryClient.invalidateQueries({ queryKey: ["ticket-stats"] });
            }}
            className="h-9 shrink-0 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 text-[11.5px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)]"
          >
            {copy.refresh}
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {[
            { label: copy.open, value: (stats?.open ?? 0) + issueOpenCount + analyticsOpenCount, tone: "text-[var(--ui-text)]" },
            { label: copy.overdue, value: stats?.overdue ?? 0, tone: "text-[var(--ui-text)]" },
            { label: copy.resolvedToday, value: stats?.resolved_today ?? 0, tone: "text-[var(--ui-text)]" },
            {
              label: copy.avgResponse,
              value:
                stats?.avg_first_response_minutes === null || stats?.avg_first_response_minutes === undefined
                  ? copy.none
                  : `${Math.round(stats.avg_first_response_minutes)}${locale === "ar" ? "د" : "m"}`,
              tone: "text-[var(--ui-text)]",
            },
          ].map((s) => (
            <div key={s.label} className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5">
              <p className="text-[9px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">{s.label}</p>
              <p className={`mt-1 font-display text-[18px] font-bold tabular-nums ${s.tone}`}>{s.value}</p>
            </div>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap gap-1.5" role="group" aria-label={copy.title}>
            {statusChips.map((chip) => (
              <button
                key={chip.key || "all"}
                type="button"
                onClick={() => setStatus(chip.key)}
                aria-pressed={status === chip.key}
                className={`rounded-full px-3 py-1 text-[11px] font-semibold transition ${
                  status === chip.key
                    ? "bg-deep-violet text-white"
                    : "border border-[var(--ui-line)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                }`}
              >
                {chip.label}
              </button>
            ))}
          </div>
          <select
            value={origin}
            onChange={(e) => setOrigin(e.target.value as "all" | "tickets" | "issues")}
            aria-label={copy.allOrigins}
            className="h-8 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[11px] font-semibold text-[var(--ui-text)] outline-none"
          >
            <option value="all">{copy.allOrigins}</option>
            <option value="tickets">{copy.ticketOrigins}</option>
            <option value="issues">{copy.analyticsIssues}</option>
          </select>
          <select
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
            aria-label={copy.severity}
            className="h-8 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[11px] font-semibold text-[var(--ui-text)] outline-none"
          >
            <option value="">{copy.severity}: {copy.all}</option>
            {(["critical", "high", "medium", "low"] as const).map((s) => (
              <option key={s} value={s}>{copy.severityLabel[s]}</option>
            ))}
          </select>
          <select
            value={branch}
            onChange={(e) => setBranch(e.target.value)}
            aria-label={copy.branch}
            className="h-8 max-w-[220px] rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[11px] font-semibold text-[var(--ui-text)] outline-none"
          >
            <option value="">{copy.allBranches}</option>
            {(channelsQuery.data ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.display_name ?? c.platform}
              </option>
            ))}
          </select>
        </div>

        {actionError && (
          <p role="alert" className="rounded-[8px] bg-red-50 px-3 py-2 text-[12px] text-red-600 ring-1 ring-red-200">
            {actionError}
          </p>
        )}

        {listQuery.isPending ? (
          <div className="space-y-2">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-24 animate-pulse rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)]" aria-hidden />
            ))}
          </div>
        ) : listQuery.isError ? (
          <div className="rounded-[8px] bg-red-50 px-3 py-2.5 text-[12px] text-red-600 ring-1 ring-red-200">
            {copy.loadFail}{" "}
            <button type="button" onClick={() => void listQuery.refetch()} className="font-bold underline">
              {copy.retry}
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[var(--ui-sunken)] text-[18px]" aria-hidden>
              ✓
            </div>
            <p className="mt-3 text-[14px] font-semibold text-[var(--ui-text)]">{copy.emptyTitle}</p>
            <p className="mx-auto mt-1 max-w-sm text-[12px] leading-5 text-[var(--ui-ink-2)]">{copy.emptyBody}</p>
          </div>
        ) : (
          <div className="space-y-2">
            {items.map((ticket) => (
              <TicketCard
                key={ticket.id}
                ticket={ticket}
                copy={copy}
                locale={locale}
                branchName={ticket.channel_id ? branchNames.get(ticket.channel_id) ?? null : null}
                busy={busyId === ticket.id && patch.isPending}
                onPatch={(body) => {
                  setBusyId(ticket.id);
                  patch.mutate({ id: ticket.id, body });
                }}
                initiallyOpen={ticket.id === focusTicket}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
