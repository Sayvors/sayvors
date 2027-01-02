"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/lib/auth-context";
import { apiFetch } from "@/lib/api-rag";

import GlanceStrip from "@/components/dashboard/GlanceStrip";
import LatestReviewsCard from "@/components/dashboard/LatestReviewsCard";
import ReviewTicketsCard from "@/components/dashboard/ReviewTicketsCard";
// import ReviewPipelineTester from "@/components/dashboard/ReviewPipelineTester";
import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  DEFAULT_TODAY_TAB,
  resolveTodayTab,
  type TodayTab,
} from "@/lib/today-tabs";
import Greeting from "@/components/dashboard/Greeting";

const checklistDefs = [
  { id: "google", labelKey: "stepGoogle", href: "/dashboard/channels" },
  { id: "branches", labelKey: "stepBranches", href: "/dashboard/locations" },
  { id: "reply-rules", labelKey: "stepReplyRules", href: "/dashboard/channels" },
  { id: "team", labelKey: "stepTeam", href: "/dashboard/team" },
  { id: "guard", labelKey: "stepGuard", href: "/dashboard/guard" },
] as const;

const CHECKLIST_KEY = "sayvors.onboarding.checklist";

type DashboardChannel = {
  id: string;
  platform: string;
  display_name: string | null;
  listing_id?: string | null;
  source?: string | null;
  phone?: string | null;
  website?: string | null;
  profile_fields_checked?: boolean;
};

/** Date-only formatter locale for the active UI language (Latin digits). */
function dateLocaleOf(locale: string): string {
  return locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
}

interface AttentionFeedItem {
  item_key: string;
  kind: string;
  severity: "high" | "medium";
  title: string;
  detail: string | null;
  href: string;
  count: number;
}

interface AttentionFeed {
  items: AttentionFeedItem[];
  refreshed_at: string | null;
  stale: boolean;
}

const ATTENTION_KINDS = new Set([
  "drafts", "failed", "failed_drafts", "failed_publish", "unanswered", "tickets", "alerts", "changes", "scheduled", "rating",
]);

function attentionText(
  item: AttentionFeedItem,
  t: ReturnType<typeof useI18n>["t"],
  fmt: (n: number) => string,
): string {
  const n = fmt(item.count);
  const copy = t.ia.attention;
  switch (item.kind) {
    case "drafts": return copy.drafts.replace("{n}", n);
    case "failed": return copy.failed.replace("{n}", n);
    case "failed_drafts": return (copy.failedDrafts ?? copy.failed).replace("{n}", n);
    case "failed_publish": return (copy.failedPublish ?? copy.failed).replace("{n}", n);
    case "unanswered": return copy.unanswered.replace("{n}", n);
    case "tickets": return copy.tickets.replace("{n}", n);
    case "alerts": return copy.alerts.replace("{n}", n);
    case "changes": return copy.changes.replace("{n}", n);
    case "scheduled": return copy.scheduled.replace("{n}", n);
    case "rating": return copy.rating.replace("{delta}", item.detail || "0.00");
    default: return item.title;
  }
}

/** One DB-backed query replaces the old per-branch fan-out of API calls. */
function AttentionQueue() {
  const { t, locale } = useI18n();
  const fmt = (n: number) => new Intl.NumberFormat(dateLocaleOf(locale)).format(n);
  const { data, isPending, isError } = useQuery({
    queryKey: ["today", "attention"],
    queryFn: () => apiFetch("/api/v1/analytics/today/attention") as Promise<AttentionFeed>,
    staleTime: 60 * 1000,
  });
  const items = (data?.items ?? []).filter((item) => ATTENTION_KINDS.has(item.kind));

  if (isPending) {
    return (
      <div className="grid gap-3 sm:grid-cols-2" aria-hidden>
        {[0, 1].map((i) => (
          <div key={i} className="h-20 animate-pulse rounded-[8px] bg-ink/[0.04]" />
        ))}
      </div>
    );
  }
  if (isError) {
    return (
      <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 px-4 py-3 text-[12px] font-semibold text-red-700">
        {t.common.retry}
      </p>
    );
  }
  if (items.length === 0) {
    return (
      <p className="rounded-[8px] border border-dashed border-ink/[0.12] bg-white px-4 py-8 text-center text-[12.5px] text-ink/65 dark:border-fog/[0.12] dark:bg-[#1d1636] dark:text-fog/65">
        {t.ia.attention.allClear}
      </p>
    );
  }
  return (
    <section aria-label={t.ia.tabs.needsAttention} className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-semibold text-ink/60 dark:text-fog/60">
        <span>{data?.stale ? t.ia.attention.stale : ""}</span>
        {data?.refreshed_at && (
          <span>
            {t.ia.attention.updated.replace(
              "{when}",
              new Date(data.refreshed_at).toLocaleTimeString(dateLocaleOf(locale), {
                hour: "numeric", minute: "2-digit",
              }),
            )}
          </span>
        )}
      </div>
      <ul className="grid gap-3 sm:grid-cols-2">
        {items.map((item) => (
          <li key={item.item_key}>
            <Link
              href={item.href}
              className="flex items-center gap-3 rounded-[12px] border border-amber-200 bg-white px-4 py-3 outline-none transition hover:border-amber-300 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:border-amber-500/30 dark:bg-[#1d1636]"
            >
              <span
                aria-hidden
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[13px] font-bold tabular-nums ${
                  item.severity === "high"
                    ? "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300"
                    : "bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300"
                }`}
              >
                {fmt(item.count)}
              </span>
              <span className="min-w-0 flex-1 text-[12.5px] font-semibold text-ink dark:text-fog">
                {attentionText(item, t, fmt)}
              </span>
              <span aria-hidden className="text-[13px] text-ink/60 dark:text-fog/60">→</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

const EMPTY_CHECKLIST: Record<string, boolean> = {};
let cachedRaw: string | null = null;
let cachedValue: Record<string, boolean> = EMPTY_CHECKLIST;

function readChecklist(): Record<string, boolean> {
  if (typeof window === "undefined") return EMPTY_CHECKLIST;
  const raw = window.localStorage.getItem(CHECKLIST_KEY);
  if (raw === cachedRaw) return cachedValue;
  if (raw === null) {
    cachedValue = EMPTY_CHECKLIST;
  } else {
    try {
      cachedValue = JSON.parse(raw) ?? EMPTY_CHECKLIST;
    } catch {
      cachedValue = EMPTY_CHECKLIST;
    }
  }
  cachedRaw = raw;
  return cachedValue;
}

const checklistListeners = new Set<() => void>();

function subscribeChecklist(callback: () => void) {
  checklistListeners.add(callback);
  window.addEventListener("storage", callback);
  return () => {
    checklistListeners.delete(callback);
    window.removeEventListener("storage", callback);
  };
}

function getServerChecklist(): Record<string, boolean> {
  return EMPTY_CHECKLIST;
}

function writeChecklist(next: Record<string, boolean>) {
  try {
    window.localStorage.setItem(CHECKLIST_KEY, JSON.stringify(next));
  } catch {
    // storage unavailable — updates still broadcast for this session
  }
  checklistListeners.forEach((listener) => listener());
}

/**
 * Persist the checklist to the account so "show / hide" and per-step progress
 * survive a new device or a cleared browser. localStorage stays the fast local
 * mirror; a failed write never blocks the UI.
 */
function persistOnboarding(patch: {
  dismissed?: boolean;
  open?: boolean;
  steps?: Record<string, boolean>;
}) {
  void apiFetch("/api/v1/onboarding", {
    method: "PUT",
    body: JSON.stringify(patch),
  }).catch(() => {
    /* offline / older backend — the local mirror still has the state */
  });
}

export default function DashboardPage() {
  const { user } = useAuth();
  const { dir, t, locale } = useI18n();
  const [todayTab, setTodayTab] = useState<TodayTab>(DEFAULT_TODAY_TAB);
  const done = useSyncExternalStore(subscribeChecklist, readChecklist, getServerChecklist);

  useEffect(() => {
    try {
      const resolved = resolveTodayTab(
        new URLSearchParams(window.location.search).get("tab"),
      );
      if (resolved) setTodayTab(resolved);
    } catch {
      /* SSR / malformed query */
    }
  }, []);

  const selectTodayTab = (next: TodayTab) => {
    setTodayTab(next);
    try {
      const url = new URL(window.location.href);
      if (next === DEFAULT_TODAY_TAB) url.searchParams.delete("tab");
      else url.searchParams.set("tab", next);
      window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    } catch {
      /* non-browser */
    }
  };

  // A tenant who already connected a channel has finished the launch step
  // that this widget exists to drive — so the whole "Start here" block is
  // hidden, not merely marked done. Either native connection source counts:
  // Google reviews channels or Meta (WhatsApp/FB/Instagram).
  const [hasConnectedChannel, setHasConnectedChannel] = useState(false);
  // False until the probe answers; keeps the widget from flashing in and out.
  const [connectionChecked, setConnectionChecked] = useState(false);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [ch, mc] = await Promise.all([
          apiFetch("/api/v1/channels?limit=1").catch(() => null),
          apiFetch("/api/v1/meta/connections").catch(() => null),
        ]);
        if (cancelled) return;
        const googleOk = Array.isArray(ch?.channels) ? ch.channels.length > 0 : false;
        const metaOk = Array.isArray(mc?.connections) ? mc.connections.length > 0 : false;
        setHasConnectedChannel(googleOk || metaOk);
      } catch {
        /* leave the checklist as the user left it */
      } finally {
        if (!cancelled) setConnectionChecked(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);
  const effectiveDone = hasConnectedChannel ? { ...done, google: true } : done;

  const checklistItems = checklistDefs.map((d) => ({
    ...d,
    label: t.dashboard.start[d.labelKey],
  }));

  const toggleItem = useCallback((id: string) => {
    const current = readChecklist();
    const next = { ...current, [id]: !current[id] };
    writeChecklist(next);
    persistOnboarding({ steps: { [id]: next[id] } });
  }, []);

  const completed = checklistItems.filter((i) => effectiveDone[i.id]).length;
  const total = checklistItems.length;
  const progress = total === 0 ? 0 : Math.round((completed / total) * 100);
  const allDone = completed === total;
  const nextItem = checklistItems.find((i) => !effectiveDone[i.id]) ?? null;
  const [dismissed, setDismissed] = useState(() => {
    try {
      return typeof window !== "undefined" && window.localStorage.getItem("sayvors.onboarding.checklist.dismissed") === "1";
    } catch {
      return false;
    }
  });
  const dismissChecklist = useCallback(() => {
    try {
      window.localStorage.setItem("sayvors.onboarding.checklist.dismissed", "1");
    } catch {
      /* storage unavailable */
    }
    setDismissed(true);
    persistOnboarding({ dismissed: true });
  }, []);
  // "Dismissed" is the DB-persisted show/hide switch; a tenant with any
  // connected channel has already done the launch step, so the block is hidden
  // for them too. Both checks run before the first paint of the widget.
  const showChecklist = connectionChecked && !dismissed && !hasConnectedChannel;
  const [checklistOpen, setChecklistOpen] = useState(() => {
    try {
      return typeof window === "undefined" || window.localStorage.getItem("sayvors.onboarding.checklist.open") !== "0";
    } catch {
      return true;
    }
  });
  const toggleChecklist = useCallback(() => {
    const next = !checklistOpen;
    try {
      window.localStorage.setItem("sayvors.onboarding.checklist.open", next ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
    setChecklistOpen(next);
    persistOnboarding({ open: next });
  }, [checklistOpen]);

  // DB is the source of truth for "show / hide" and step progress: hydrate the
  // local mirror once on mount so a new device (or a cleared browser) shows the
  // same checklist state the tenant already decided on.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const state = await apiFetch("/api/v1/onboarding");
        if (cancelled || !state) return;
        try {
          if (typeof state.dismissed === "boolean") {
            window.localStorage.setItem(
              "sayvors.onboarding.checklist.dismissed",
              state.dismissed ? "1" : "0",
            );
            setDismissed(state.dismissed);
          }
          if (typeof state.open === "boolean") {
            window.localStorage.setItem(
              "sayvors.onboarding.checklist.open",
              state.open ? "1" : "0",
            );
            setChecklistOpen(state.open);
          }
          if (state.steps && typeof state.steps === "object") {
            const merged = { ...readChecklist(), ...state.steps };
            window.localStorage.setItem(CHECKLIST_KEY, JSON.stringify(merged));
            checklistListeners.forEach((listener) => listener());
          }
        } catch {
          /* storage unavailable — the server state still governs next load */
        }
      } catch {
        /* offline / older backend — the local mirror remains authoritative */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6 space-y-5 bg-fog dark:bg-ink">
      {/* Getting Started checklist - first thing a new user must see */}
      {showChecklist && (
        <section
          aria-label={t.dashboard.start.title}
          className="relative overflow-hidden rounded-[8px] bg-white dark:bg-[#1d1636] p-5 shadow-md shadow-deep-violet/[0.08] ring-2 ring-deep-violet/30 dark:ring-violet-soft/20"
        >
          <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-1 bg-deep-violet dark:bg-violet-soft" />
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet text-white shadow-sm">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4" aria-hidden>
                <path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 00-2.91-.09z" />
                <path d="M12 15l-3-3a22 22 0 012-3.95A12.88 12.88 0 0122 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 01-4 2z" />
                <path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0" />
                <path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5" />
              </svg>
            </span>
            <button
              onClick={toggleChecklist}
              aria-expanded={checklistOpen}
              aria-controls="onboarding-checklist-body"
              className="flex min-w-0 flex-1 items-center gap-2 rounded-[8px] text-start outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
            >
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="text-[15px] font-bold text-ink dark:text-fog">{t.dashboard.start.title}</span>
                  <span className="rounded-[8px] bg-deep-violet/[0.08] dark:bg-violet-soft/[0.08] px-2.5 py-0.5 text-[11px] font-bold tabular-nums text-deep-violet dark:text-violet-soft">
                    {allDone ? t.dashboard.start.allSet : t.dashboard.start.doneOf.replace("{done}", String(completed)).replace("{total}", String(total))}
                  </span>
                </span>
                <span className="mt-0.5 block text-[12px] text-ink/65 dark:text-fog/65">
                  {allDone
                    ? t.dashboard.start.subtitleDone
                    : t.dashboard.start.subtitleTodo}
                </span>
              </span>
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className={`h-4 w-4 shrink-0 text-ink/65 dark:text-fog/65 transition-transform ${checklistOpen ? "rotate-180" : ""}`}>
                <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <button
              onClick={dismissChecklist}
              title="Hide this checklist (saved to your account)"
              className="shrink-0 rounded-[8px] px-2 py-1 text-[12px] font-semibold text-ink/65 dark:text-fog/65 transition hover:bg-ink/[0.04] dark:hover:bg-fog/[0.04] hover:text-ink dark:hover:text-fog"
            >
              {t.dashboard.start.dismiss}
            </button>
          </div>

          {checklistOpen && (
          <div id="onboarding-checklist-body" className="mt-3">
          {/* Progress bar */}
          <div className="mb-4 h-2 w-full overflow-hidden rounded-[8px] bg-deep-violet/[0.08] dark:bg-violet-soft/[0.08]" role="progressbar" aria-valuenow={progress} aria-valuemin={0} aria-valuemax={100} aria-label={t.dashboard.start.title}>
            <div
              className="h-full rounded-[8px] bg-deep-violet transition-all duration-500 dark:bg-violet-soft"
              style={{ width: `${progress}%` }}
            />
          </div>

          <ol className="space-y-2">
            {checklistItems.map((item, index) => {
              const isDone = !!effectiveDone[item.id];
              const isNext = nextItem?.id === item.id;
              // "Connect your Google Business Profile" is derived from real
              // data, not a manual toggle - a connected tenant must not be
              // able to "reopen" it.
              const isAutoDone = hasConnectedChannel && item.id === "google";
              return (
                <li
                  key={item.id}
                  className={`flex items-center gap-3 rounded-[8px] border p-3 transition ${
                    isDone
                      ? "border-transparent bg-ink/[0.02] dark:bg-fog/[0.02]"
                      : isNext
                        ? "border-deep-violet/30 dark:border-violet-soft/30 bg-deep-violet/[0.04] dark:bg-violet-soft/[0.04] shadow-sm"
                        : "border-ink/[0.06] dark:border-fog/[0.06] bg-white dark:bg-[#1d1636]"
                  }`}
                >
                  <span
                    aria-hidden
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-[8px] text-[11px] font-bold tabular-nums ${
                      isDone
                        ? "bg-deep-violet text-white"
                        : isNext
                          ? "bg-deep-violet text-white ring-4 ring-deep-violet/15 dark:ring-violet-soft/15"
                          : "bg-ink/[0.06] dark:bg-fog/[0.06] text-ink/65 dark:text-fog/65"
                    }`}
                  >
                    {isDone ? (
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" className="h-3 w-3">
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    ) : (
                      index + 1
                    )}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className={`text-[13px] font-semibold ${isDone ? "text-ink/65 dark:text-fog/65 line-through" : "text-ink dark:text-fog"}`}>
                      {item.label}
                      {isNext && !isDone && (
                        <span className="ml-2 rounded-[8px] bg-deep-violet px-2 py-0.5 align-middle text-[8px] font-bold uppercase tracking-wide text-white">
                          {t.dashboard.start.upNext}
                        </span>
                      )}
                    </p>
                  </div>
                  {isNext && !isDone ? (
                    <Link
                      href={item.href}
                      className="shrink-0 rounded-[8px] bg-deep-violet px-3.5 py-2 text-[12px] font-bold text-white shadow-sm shadow-deep-violet/30 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.98]"
                    >
                      {t.dashboard.start.start}
                      <span aria-hidden> {dir === "rtl" ? "←" : "→"}</span>
                    </Link>
                  ) : (
                    <div className="flex shrink-0 items-center gap-1">
                      {!isAutoDone && (
                      <button
                        onClick={() => toggleItem(item.id)}
                        aria-label={isDone ? t.dashboard.start.reopenStep.replace("{label}", item.label) : t.dashboard.start.markDone.replace("{label}", item.label)}
                        title={isDone ? t.dashboard.start.reopen : t.dashboard.start.skip}
                        className={`rounded-[8px] px-2 py-1 text-[11px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 ${
                          isDone ? "text-ink/65 dark:text-fog/65 hover:text-ink/60 dark:hover:text-fog/60" : "text-deep-violet/70 dark:text-violet-soft/70 hover:bg-deep-violet/[0.06] dark:hover:bg-violet-soft/[0.06] hover:text-deep-violet dark:hover:text-violet-soft"
                        }`}
                      >
                        {isDone ? t.dashboard.start.reopen : t.dashboard.start.skip}
                      </button>
                      )}
                      <Link
                        href={item.href}
                        aria-label={t.dashboard.start.openStep.replace("{label}", item.label)}
                        className="flex h-8 w-8 items-center justify-center rounded-[8px] text-ink/65 dark:text-fog/65 outline-none transition hover:bg-deep-violet/[0.06] dark:hover:bg-violet-soft/[0.06] hover:text-deep-violet dark:hover:text-violet-soft focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                      >
                        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className="h-3.5 w-3.5">
                          <path d="M6 4l4 4-4 4" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                      </Link>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
          </div>
          )}
        </section>
      )}

      {/* Masthead: greeting on the left, the day on the right. */}
      <header className="flex flex-wrap items-end justify-between gap-2 border-b border-ink/[0.08] pb-4 dark:border-fog/[0.08]">
        <div className="min-w-0">
          <Greeting name={user?.first_name ?? t.dashboard.greetingFallback} />
          <p className="mt-1 text-[12px] text-ink/60 dark:text-fog/60 sm:text-[13px]">
            {t.dashboard.subtitle}
          </p>
        </div>
        <p className="hidden font-sans text-[10px] uppercase tracking-[0.16em] text-ink/65 dark:text-fog/65 sm:block">
          {new Date().toLocaleDateString(dateLocaleOf(locale), {
            weekday: "short",
            day: "2-digit",
            month: "short",
          })}
        </p>
      </header>

      {/* Today: two tabs — Branch pulse is the default first tab, Needs attention second. */}
      <div
        role="tablist"
        aria-label={t.ia.sections.today}
        className="flex w-full gap-1 overflow-x-auto rounded-[8px] bg-ink/[0.04] p-1 dark:bg-fog/[0.06] sm:w-auto sm:self-start"
      >
        {(
          [
            { key: "branchPulse", label: t.ia.tabs.branchPulse },
            { key: "needsDecision", label: t.ia.tabs.needsAttention },
          ] as const
        ).map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={todayTab === item.key}
            onClick={() => selectTodayTab(item.key)}
            className={`inline-flex min-h-9 shrink-0 items-center rounded-[6px] px-3.5 py-1.5 text-[12px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
              todayTab === item.key
                ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog"
                : "text-ink/65 hover:bg-white/60 hover:text-ink/80 dark:text-fog/65 dark:hover:bg-ink/40"
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {todayTab === "branchPulse" ? (
        <>
          <GlanceStrip />
          <LatestReviewsCard />
        </>
      ) : (
        <>
          <AttentionQueue />
          <ReviewTicketsCard />
        </>
      )}

    </div>
  );
}
