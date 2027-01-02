"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import Breadcrumbs from "@/components/Breadcrumbs";
import LogoLoader from "@/components/LogoLoader";
import { apiFetch } from "@/lib/api-rag";
import { queryKeys } from "@/lib/query-keys";
import { useOutboxReplyAction } from "@/lib/mutation-hooks";
import { ALL_BRANCHES, groupTargets, groupValue, parseGroupValue, useLocationGroups } from "@/lib/location-groups";
import {
  approveReply,
  rejectReply,
  retryReply,
  verifyPostedReplies,
  type ReviewReplyDTO,
  type ReviewInsight,
} from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { hasPermission } from "@/lib/permissions";
import type { Dict } from "@/lib/i18n/en";

type OutboxDict = Dict["outbox"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

function humanError(err: string | null | undefined): string | null {
  if (!err) return null;
  // Strip internal prefixes/codes (e.g. "budget: ...") for client-facing UI.
  const cleaned = err.replace(/^[a-z_]+:\s*/i, "").trim();
  return cleaned || null;
}

let arRtf: Intl.RelativeTimeFormat | null = null;
function timeAgo(iso: string, locale?: string): string {
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms)) return "";
  if (locale === "ar") {
    arRtf ??= new Intl.RelativeTimeFormat("ar", { numeric: "auto" });
    const m = Math.floor(ms / 60000);
    if (m < 1) return "الآن";
    if (m < 60) return arRtf.format(-m, "minute");
    const h = Math.floor(m / 60);
    if (h < 24) return arRtf.format(-h, "hour");
    const d = Math.floor(h / 24);
    if (d < 30) return arRtf.format(-d, "day");
    return new Date(iso).toLocaleDateString("ar-SA-u-nu-latn", { month: "short", day: "numeric" });
  }
  const m = Math.floor(ms / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d}d ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

interface ChannelOption {
  id: string;
  display_name: string | null;
  listing_id?: string | null;
}

type StatusFilter = "pending_approval" | "posted" | "failed";

function initialsOf(name: string | null, fallback = "Anonymous"): string {
  const parts = (name ?? fallback).trim().split(/\s+/).filter(Boolean);
  if (parts.length > 1) return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  return (parts[0]?.slice(0, 2) ?? "A").toUpperCase();
}

const STATUS_PILL: Record<StatusFilter, string> = {
  pending_approval: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  posted: "bg-emerald-600/15 text-emerald-700 dark:text-emerald-300",
  failed: "bg-red-500/15 text-red-600 dark:text-red-400",
};

function apiDetail(e: unknown): string {
  if (e instanceof Error) {
    try {
      const parsed = JSON.parse(e.message) as { detail?: unknown };
      if (typeof parsed.detail === "string") return parsed.detail;
    } catch {
      /* not JSON */
    }
  }
  return "";
}

/** Shared pager — shown only when a tab overflows one page. */
function Pager({ page, totalPages, onPage }: {
  page: number;
  totalPages: number;
  onPage: (p: number) => void;
}) {
  const { t, locale } = useI18n();
  const ob = t.outbox;
  const fmt = (n: number) => new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  if (totalPages <= 1) return null;
  return (
    <div className="flex items-center justify-center gap-3 pt-1">
      <button
        onClick={() => onPage(page - 1)}
        disabled={page <= 1}
        className="rounded-lg bg-ink/[0.04] px-3 py-1.5 text-[11px] font-semibold text-ink/60 outline-none transition hover:bg-ink/[0.07] focus-visible:ring-2 focus-visible:ring-deep-violet/40 disabled:opacity-40 dark:bg-fog/[0.06] dark:text-fog/60"
      >
        {ob.pagerPrev}
      </button>
      <span className="text-[11px] font-medium tabular-nums text-ink/65 dark:text-fog/65">
        {fill(ob.pagerLine, { p: fmt(page), t: fmt(totalPages) })}
      </span>
      <button
        onClick={() => onPage(page + 1)}
        disabled={page >= totalPages}
        className="rounded-lg bg-ink/[0.04] px-3 py-1.5 text-[11px] font-semibold text-ink/60 outline-none transition hover:bg-ink/[0.07] focus-visible:ring-2 focus-visible:ring-deep-violet/40 disabled:opacity-40 dark:bg-fog/[0.06] dark:text-fog/60"
      >
        {ob.pagerNext}
      </button>
    </div>
  );
}

/** Posted reply as a conversation: customer review → your live response. */
/** Google "G" in official colors. */
function GoogleG({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden>
      <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
      <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
      <path fill="#FBBC05" d="M5.84 14.1c-.22-.66-.35-1.36-.35-2.1s.13-1.44.35-2.1V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l3.66-2.84z" />
      <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z" />
    </svg>
  );
}

/** Posted reply: collapsed row (profile + stars + time + branch), expands to review + response. */
function PostedCard({ r, branchName, showBranch }: {
  r: ReviewReplyDTO;
  branchName: string;
  showBranch: boolean;
}) {
  const [open, setOpen] = useState(false);
  const { t, locale } = useI18n();
  const ob = t.outbox;
  const fmt = (n: number) => new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const reviewUrl = (r as ReviewReplyDTO & { review_url?: string }).review_url;
  return (
    <article className="overflow-hidden rounded-[8px] border border-ink/[0.06] bg-white shadow-sm dark:border-fog/[0.06] dark:bg-ink">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 p-3.5 text-left outline-none transition hover:bg-ink/[0.015] focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-deep-violet/40 dark:hover:bg-fog/[0.02]"
      >
        <GoogleG className="h-5 w-5 shrink-0" />
        <span aria-hidden className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-deep-violet/10 text-[11px] font-bold text-deep-violet">
          {initialsOf(r.reviewer_name, ob.anon)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <span dir="auto" className="truncate text-[13px] font-bold text-ink dark:text-fog">
              {r.reviewer_name ?? ob.anon}
            </span>
            <span aria-label={fill(ob.starAria, { value: fmt(r.rating) })} className="font-bold text-amber-600">
              {"★".repeat(Math.max(0, Math.min(5, r.rating)))}
            </span>
          </span>
          <span className="mt-0.5 flex items-center gap-1 truncate text-[11px] text-ink/65 dark:text-fog/65">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-3 w-3 shrink-0 text-emerald-600" aria-hidden>
              <path d="M3 21h18M5 21V7l7-4 7 4v14M9 21v-4h6v4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span className="truncate">{[showBranch ? branchName : null, timeAgo(r.created_at, locale)].filter(Boolean).join(" · ")}</span>
          </span>
        </span>
        <span className="hidden shrink-0 items-center gap-1 rounded-full bg-emerald-600/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-emerald-700 sm:inline-flex dark:text-emerald-300">
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
          {ob.live}
        </span>
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" className={`h-3.5 w-3.5 shrink-0 text-ink/65 transition-transform dark:text-fog/65 ${open ? "rotate-180" : ""}`} aria-hidden>
          <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open && (
        <div className="border-t border-ink/[0.06] px-4 pb-4 pt-3 dark:border-fog/[0.06]">
          {r.review_text && (
            <blockquote className="rounded-r-[8px] border-l-[3px] border-ink/15 bg-ink/[0.025] py-2.5 pl-3 pr-2 dark:border-fog/15 dark:bg-fog/[0.04]">
              <p dir="auto" className="text-[13px] italic leading-6 text-ink/70 dark:text-fog/70">“{r.review_text}”</p>
            </blockquote>
          )}

          <div className="mt-3 rounded-[8px] border border-emerald-600/15 bg-emerald-600/[0.05] p-3 dark:bg-emerald-500/[0.06]">
            <p className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-emerald-700/70 dark:text-emerald-300/70">
              {ob.replyLive}
            </p>
            <p dir="auto" className="whitespace-pre-wrap text-[13px] leading-6 text-ink/85 dark:text-fog/85">
              {r.reply_text || "—"}
            </p>
          </div>

          {reviewUrl && (
            <div className="mt-2.5 flex justify-end">
              <a
                href={reviewUrl}
                target="_blank"
                rel="noreferrer"
                onClick={(e) => e.stopPropagation()}
                className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-deep-violet underline-offset-2 transition hover:underline"
              >
                {ob.viewGoogle}
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-2.5 w-2.5" aria-hidden>
                  <path d="M7 17L17 7M9 7h8v8" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </a>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

type OutboxTab = "pending" | "posted" | "failed" | "flagged";

export default function OutboxPage({
  initialTab = "pending",
}: { initialTab?: OutboxTab } = {}) {
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<OutboxTab>(initialTab);
  const [busy, setBusy] = useState<string | null>(null);
  // Verification rewrites reply rows, so it takes `reviews.reply`; a read-only
  // member never sees a button that can only answer 403.
  const [canVerify, setCanVerify] = useState(false);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [page, setPage] = useState(1);
  const queryClient = useQueryClient();
  const replyAction = useOutboxReplyAction();
  const { t, locale } = useI18n();
  const ob: OutboxDict = t.outbox;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const PAGE_SIZE = 10;

  const channelsQuery = useQuery({
    queryKey: queryKeys.outbox.channels(),
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return ((data.channels ?? []) as (ChannelOption & { platform: string })[]).filter(
        (c) => c.platform === "google_reviews",
      );
    },
    staleTime: 30 * 1000,
  });
  const channels = channelsQuery.data ?? [];

  const { groups } = useLocationGroups();
  // Groups key on listing_id; this page works in channel IDs, so a group is
  // resolved through the listing->channel map the picker shows.
  const listingMap = useMemo(
    () =>
      Object.fromEntries(
        channels.filter((c) => c.listing_id).map((c) => [c.listing_id as string, c.id]),
      ),
    [channels],
  );

  /* A scope is "all", one channel, or a group. Group members that are no longer
     connected are dropped rather than queried as bogus channel IDs. */
  const resolveScope = useCallback(
    (scope: string | null, list: ChannelOption[]) => {
      if (!scope || scope === ALL_BRANCHES) return list.map((c) => c.id);
      const gid = parseGroupValue(scope);
      if (!gid) return [scope];
      const group = groups.find((g) => g.id === gid);
      if (!group) return [];
      return groupTargets(group, listingMap, list.map((c) => c.id));
    },
    [groups, listingMap],
  );

  const scopeIds = resolveScope;

  useEffect(() => {
    if (!selected && channels.length > 0) setSelected(ALL_BRANCHES);
  }, [channels, selected]);

  const scopeQuery = useQuery({
    queryKey: queryKeys.outbox.scope(selected, scopeIds(selected, channels)),
    enabled: channels.length > 0,
    staleTime: 30 * 1000,
    queryFn: async () => {
      const ids = scopeIds(selected, channels);
      const lists: ReviewReplyDTO[][] = await Promise.all(
        ids.map(async (id) => {
          try {
            const r = await apiFetch(`/api/v1/channels/${id}/reviews?limit=100`);
            return (r.replies ?? []) as ReviewReplyDTO[];
          } catch {
            return [];
          }
        }),
      );
      // One row per review — newest draft wins.
      const seen = new Map<string, ReviewReplyDTO>();
      for (const d of lists.flat()) {
        const prev = seen.get(d.review_id);
        if (!prev || d.created_at > prev.created_at) seen.set(d.review_id, d);
      }
      const names: Record<string, string> = {};
      for (const c of channels) names[c.id] = c.display_name || ob.locationFallback;
      let flagged: ReviewInsight[] = [];
      if (ids.length === 1 && selected && !parseGroupValue(selected)) {
        try {
          const data = await apiFetch(
            `/api/v1/analytics/reviews/insights?channel_id=${encodeURIComponent(selected)}&status=skipped&limit=100`,
          );
          flagged = (data.items ?? []) as ReviewInsight[];
        } catch {
          /* tab renders without flagged rows */
        }
      } else {
        const flaggedLists: ReviewInsight[][] = await Promise.all(
          ids.map(async (id) => {
            try {
              const data = await apiFetch(
                `/api/v1/analytics/reviews/insights?channel_id=${encodeURIComponent(id)}&status=skipped&limit=100`,
              );
              return (data.items ?? []) as ReviewInsight[];
            } catch {
              return [];
            }
          }),
        );
        flagged = flaggedLists.flat();
      }
      return {
        replies: [...seen.values()].sort((a, b) => (a.created_at < b.created_at ? 1 : -1)),
        flagged,
        channelNames: names,
      };
    },
  });

  const replies = scopeQuery.data?.replies ?? [];
  const flagged = scopeQuery.data?.flagged ?? [];
  const channelNames = scopeQuery.data?.channelNames ?? {};
  const loading = channelsQuery.isPending || (channels.length > 0 && scopeQuery.isPending);

  useEffect(() => {
    if (scopeQuery.isError) setBanner({ kind: "err", text: ob.loadFail });
  }, [scopeQuery.isError, ob.loadFail]);

  useEffect(() => {
    let cancelled = false;
    void hasPermission("reviews.reply").then((ok) => {
      if (!cancelled) setCanVerify(ok);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const changeScope = (scope: string) => {
    setSelected(scope);
    setPage(1);
  };

  const counts = {
    pending: replies.filter((r) => r.status === "pending_approval").length,
    posted: replies.filter((r) => r.status === "posted").length,
    failed: replies.filter((r) => r.status === "failed").length,
    flagged: flagged.length,
  };
  const visible = replies.filter((r) =>
    tab === "pending" ? r.status === "pending_approval"
    : tab === "posted" ? r.status === "posted"
    : tab === "failed" ? r.status === "failed"
    : false
  );

  // Client-side paging over the already-loaded scope (100/channel cap).
  const sourceLen = tab === "flagged" ? flagged.length : visible.length;
  const totalPages = Math.max(1, Math.ceil(sourceLen / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedReplies = visible.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  const pagedFlagged = flagged.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  const reload = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.outbox.all() });
  };

  const onRetry = async (r: ReviewReplyDTO) => {
    setBusy(r.id);
    setBanner(null);
    try {
      await replyAction.mutateAsync(() => retryReply(r.channel_id, r.id));
      setBanner({ kind: "ok", text: ob.returnedQueue });
      reload();
    } catch (e) {
      setBanner({ kind: "err", text: apiDetail(e) || ob.retryFail });
    } finally {
      setBusy(null);
    }
  };

  const onApprove = async (r: ReviewReplyDTO) => {
    setBusy(r.id);
    setBanner(null);
    try {
      await replyAction.mutateAsync(() => approveReply(r.channel_id, r.id));
      setBanner({ kind: "ok", text: ob.publishedLive });
      reload();
    } catch (e) {
      setBanner({ kind: "err", text: apiDetail(e) || ob.publishFail });
    } finally {
      setBusy(null);
    }
  };

  const onVerifyPosted = async () => {
    if (!selected || busy !== null) return;
    setBusy("verify");
    setBanner(null);
    try {
      const ids = scopeIds(selected, channels);
      let checked = 0, confirmed = 0, corrected = 0, skipped = 0;
      await replyAction.mutateAsync(async () => {
        for (const id of ids) {
          try {
            const res = await verifyPostedReplies(id) as {
              checked: number;
              confirmed: number;
              corrected: number;
              skipped_non_google?: number;
            };
            checked += res.checked;
            confirmed += res.confirmed;
            corrected += res.corrected;
            skipped += res.skipped_non_google ?? 0;
          } catch {
            /* one branch failing must not block the others */
          }
        }
      });
      let text: string;
      if (checked === 0 && skipped > 0) {
        text = skipped === 1 ? ob.legacyOne : fill(ob.legacyN, { n: fmt(skipped) });
      } else if (checked === 0) {
        text = ob.nothingVerify;
      } else if (corrected > 0) {
        text = fill(ob.movedBack, { corrected: fmt(corrected), checked: fmt(checked) });
      } else {
        text = fill(ob.allConfirmed, { n: fmt(confirmed) });
      }
      setBanner({
        kind: corrected > 0 ? "err" : "ok",
        text,
      });
      reload();
    } catch (e) {
      setBanner({ kind: "err", text: apiDetail(e) || ob.verifyFail });
    } finally {
      setBusy(null);
    }
  };

  const onDiscard = async (r: ReviewReplyDTO) => {
    setBusy(r.id);
    setBanner(null);
    try {
      await replyAction.mutateAsync(() => rejectReply(r.channel_id, r.id));
      reload();
    } catch {
      setBanner({ kind: "err", text: ob.discardFail });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto space-y-5 px-4 py-4 sm:px-6 sm:py-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <Breadcrumbs items={[{ label: ob.crumbs }]} />
          <h1 className="mt-2 text-[20px] font-bold text-ink dark:text-fog">{ob.title}</h1>
          <p className="mt-0.5 text-[13px] text-ink/65 dark:text-fog/65">
            {ob.sub}
          </p>
        </div>
        {channels.length > 0 && (
          <div className="relative">
            <select
              value={selected ?? ""}
              onChange={(e) => changeScope(e.target.value)}
              className="w-56 appearance-none rounded-[8px] border border-ink/[0.08] bg-white py-2 pl-3 pr-9 text-[13px] font-medium text-ink outline-none transition focus:border-deep-violet/30 focus:ring-2 focus:ring-deep-violet/[0.1] dark:border-fog/[0.1] dark:bg-ink dark:text-fog"
            >
              <option value={ALL_BRANCHES}>{fill(ob.allBranches, { n: fmt(channels.length) })}</option>
              {groups
                .map((g) => ({
                  id: g.id,
                  name: g.name,
                  n: g.listing_ids.filter((lid) => listingMap[lid]).length,
                }))
                .filter((g) => g.n > 0)
                .map((g) => (
                  <option key={g.id} value={groupValue(g.id)}>
                    {g.name} ({fmt(g.n)})
                  </option>
                ))}
              {channels.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.display_name || ob.locationFallback}
                </option>
              ))}
            </select>
            <svg className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink/65 dark:text-fog/65" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M6 9l6 6 6-6" />
            </svg>
          </div>
        )}
      </div>

      {banner && (
        <div
          role="status"
          className={`rounded-[8px] border p-3 text-[13px] ${
            banner.kind === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-700"
              : "border-red-200 bg-red-50 text-red-700"
          }`}
        >
          <div className="flex items-center justify-between gap-3">
            <span>{banner.text}</span>
            <button
              onClick={() => setBanner(null)}
              className="shrink-0 text-[12px] underline underline-offset-2"
            >
              {ob.dismiss}
            </button>
          </div>
        </div>
      )}

      {/* One tab bar — each tab owns its count, no cross-filter matrix */}
      <div className="flex rounded-lg bg-ink/[0.03] p-0.5 dark:bg-fog/[0.06]">
        {([
          { key: "pending", label: fill(ob.tabs.pending, { n: fmt(counts.pending) }) },
          { key: "posted", label: fill(ob.tabs.posted, { n: fmt(counts.posted) }) },
          { key: "failed", label: fill(ob.tabs.failed, { n: fmt(counts.failed) }) },
          { key: "flagged", label: fill(ob.tabs.flagged, { n: fmt(counts.flagged) }) },
        ] as { key: OutboxTab; label: string }[]).map((t) => (
          <button
            key={t.key}
            onClick={() => { setTab(t.key); setPage(1); }}
            aria-pressed={tab === t.key}
            className={`flex-1 rounded-[8px] px-2 py-1.5 text-[11px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
              tab === t.key
                ? "bg-white text-deep-violet shadow-sm dark:bg-ink"
                : "text-ink/65 hover:text-ink/70 dark:text-fog/65"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* The strip is legend + action ("Re-check any time"), so a member who
          cannot re-check is better served by no strip than a dead promise. */}
      {tab === "posted" && counts.posted > 0 && canVerify && (
        <div className="flex items-center justify-between gap-3 rounded-[8px] border border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-ink">
          <p className="text-[12px] text-ink/65 dark:text-fog/65">
            {ob.postedHint}
          </p>
          <button
            onClick={() => void onVerifyPosted()}
            disabled={busy !== null || !selected}
            className="shrink-0 rounded-lg bg-deep-violet px-3.5 py-1.5 text-[12px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90 disabled:opacity-50"
          >
            {busy === "verify" ? ob.verifying : ob.verifyBtn}
          </button>
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-16">
          <LogoLoader size={28} />
        </div>
      ) : channels.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-[8px] border border-ink/[0.06] bg-white py-14 text-center dark:border-fog/[0.06] dark:bg-ink">
          <p className="text-[14px] font-semibold text-ink/70 dark:text-fog/70">{ob.noLocations}</p>
          <p className="max-w-sm text-[12px] text-ink/65 dark:text-fog/65">
            {ob.noLocBody}
          </p>
          <Link
            href="/dashboard/channels"
            className="rounded-lg bg-deep-violet px-3.5 py-1.5 text-[12px] font-semibold text-white transition hover:opacity-90"
          >
            {ob.connectBtn}
          </Link>
        </div>
      ) : tab === "flagged" ? (
        flagged.length === 0 ? (
          <div className="rounded-[8px] border border-ink/[0.06] bg-white py-12 text-center text-[13px] text-ink/65 dark:border-fog/[0.06] dark:bg-ink dark:text-fog/65">
            {ob.flaggedEmpty}
          </div>
        ) : (
          <>
          <div className="space-y-3">
            {pagedFlagged.map((r) => (
              <div
                key={r.id}
                className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink"
              >
                <div className="flex items-center gap-1.5 text-[11px] text-ink/65 dark:text-fog/65">
                  <span aria-label={fill(ob.starAria, { value: fmt(r.rating) })} className="font-bold text-amber-600">
                    {"★".repeat(Math.max(0, Math.min(5, r.rating)))}
                  </span>
                  <span dir="auto" className="truncate font-semibold text-ink dark:text-fog">
                    {r.reviewer_name ?? ob.anon}
                  </span>
                  <span className="ml-auto rounded-full bg-gray-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-gray-600 dark:bg-fog/[0.06] dark:text-fog/65">
                    {ob.unavailable}
                  </span>
                </div>
                {r.review_text && (
                  <p dir="auto" className="mt-1.5 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">
                    “{r.review_text}”
                  </p>
                )}
                <p className="mt-1.5 text-[11px] text-ink/65">
                {ob.deletedNote}
                </p>
              </div>
            ))}
          </div>
          <Pager page={safePage} totalPages={totalPages} onPage={setPage} />
          </>
        )
      ) : visible.length === 0 ? (
        <div className="rounded-[8px] border border-ink/[0.06] bg-white py-12 text-center text-[13px] text-ink/65 dark:border-fog/[0.06] dark:bg-ink dark:text-fog/65">
          {tab === "pending" && ob.pendingEmpty}
          {tab === "posted" && ob.postedEmpty}
          {tab === "failed" && ob.failedEmpty}
        </div>
      ) : tab === "posted" ? (
        <>
        <div className="space-y-4">
          {pagedReplies.map((r) => (
            <PostedCard
              key={r.id}
              r={r}
              branchName={channelNames[r.channel_id] ?? ob.locationFallback}
              showBranch={selected === ALL_BRANCHES || parseGroupValue(selected) !== null}
            />
          ))}
          <Pager page={safePage} totalPages={totalPages} onPage={setPage} />
        </div>
        </>
      ) : (
        <div className="space-y-3">
          {pagedReplies.map((r) => {
            const reviewUrl = (r as ReviewReplyDTO & { review_url?: string }).review_url;
            return (
            <div
              key={r.id}
              className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink"
            >
              <div className="flex items-center gap-1.5 text-[11px] text-ink/65 dark:text-fog/65">
                <span aria-label={fill(ob.starAria, { value: fmt(r.rating) })} className="font-bold text-amber-600">
                  {"★".repeat(Math.max(0, Math.min(5, r.rating)))}
                </span>
                <span dir="auto" className="truncate font-semibold text-ink dark:text-fog">
                  {r.reviewer_name ?? ob.anon}
                </span>
                {reviewUrl && (
                  <a
                    href={reviewUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex shrink-0 items-center gap-0.5 text-[10px] font-semibold text-deep-violet underline-offset-2 transition hover:underline"
                  >
                    {ob.viewGoogle}
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-2.5 w-2.5" aria-hidden>
                      <path d="M7 17L17 7M9 7h8v8" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </a>
                )}
                <span className={`ml-auto rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${STATUS_PILL[r.status as StatusFilter] ?? ""}`}>
                  {ob.status[r.status as StatusFilter] ?? r.status}
                </span>
              </div>
              {r.review_text && (
                <p dir="auto" className="mt-1.5 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">
                  “{r.review_text}”
                </p>
              )}
              <div className="mt-2 rounded-lg bg-ink/[0.03] p-2.5 dark:bg-fog/[0.04]">
                <p className="text-[9px] font-bold uppercase tracking-wide text-ink/65">{ob.draftLabel}</p>
                <p dir="auto" className="mt-0.5 text-[12px] leading-relaxed text-ink/70 dark:text-fog/70">
                  {r.reply_text || "—"}
                </p>
              </div>
              {humanError(r.error) && (
                <p className="mt-1.5 rounded-lg bg-red-50 px-2.5 py-1.5 text-[11px] font-medium leading-relaxed text-red-600">
                  {humanError(r.error)}
                </p>
              )}
              <div className="mt-2 flex items-center justify-end gap-2">
                {r.status === "failed" && (
                  <>
                    <button
                      onClick={() => void onDiscard(r)}
                      disabled={busy !== null}
                      className="rounded-lg px-3 py-1.5 text-[11px] font-semibold text-ink/65 transition hover:bg-ink/[0.04] dark:text-fog/65 disabled:opacity-50"
                    >
                      {ob.discard}
                    </button>
                    <button
                      onClick={() => void onRetry(r)}
                      disabled={busy !== null}
                      className="rounded-lg bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.98] disabled:opacity-50"
                    >
                      {busy === r.id ? ob.retrying : ob.retry}
                    </button>
                  </>
                )}
                {r.status === "pending_approval" && (
                  <>
                    <button
                      onClick={() => void onDiscard(r)}
                      disabled={busy !== null}
                      className="rounded-lg px-3 py-1.5 text-[11px] font-semibold text-ink/65 transition hover:bg-ink/[0.04] dark:text-fog/65 disabled:opacity-50"
                    >
                      {ob.discard}
                    </button>
                    <button
                      onClick={() => void onApprove(r)}
                      disabled={busy !== null}
                      className="rounded-lg bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.98] disabled:opacity-50"
                    >
                      {busy === r.id ? ob.approving : ob.approve}
                    </button>
                  </>
                )}
              </div>
            </div>
            );
          })}
          <Pager page={safePage} totalPages={totalPages} onPage={setPage} />
        </div>
      )}
    </div>
  );
}
