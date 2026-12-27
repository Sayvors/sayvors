"use client";

import { useEffect, useMemo, useState } from "react";
import PlatformMark from "@/components/channels/PlatformMark";
import GoogleBusinessLogo from "@/components/channels/GoogleBusinessLogo";
import LogoLoader from "@/components/LogoLoader";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { apiFetch } from "@/lib/api-rag";
import type { Dict } from "@/lib/i18n/en";
import {
  QUEUED_STATUSES,
  TERMINAL_STATUSES,
  isRemovableJob,
  usePublishJobs,
  type PublishJob,
} from "@/lib/use-publish-jobs";
import { useLocationPosts, type LocationPost } from "@/lib/location-posts";
import ScheduledPostsCalendar, { type ScheduledEntry } from "@/components/dashboard/ScheduledPostsCalendar";
import { PLATFORM_META, type PlatformKey } from "@/components/dashboard/publish/types";
import PostDetailDialog from "@/components/dashboard/publish/PostDetailDialog";

/*
 * Every post, on every connected network — Instagram, Facebook, WhatsApp
 * statuses and Google Business Profile. One list, newest first, with the
 * platform and the outcome on each card.
 *
 * Two sources feed the list: publishing jobs (the cross-platform composer)
 * and legacy Google location posts (the old per-branch flow). Composer posts
 * can be opened for details and edits, removed from the platform they went out
 * on (checked, then delete) or cancelled before they go out; legacy posts are
 * display-only because the Google-side copy keeps its own lifecycle.
 */

/** One feed row: a composer job or a legacy Google location post. */
type FeedEntry =
  | { kind: "job"; at: number; job: PublishJob }
  | { kind: "legacy"; at: number; post: LocationPost };

type Chip = { label: string; cls: string };

type StatusDict = Dict["publish"]["status"];

const AMBER = "bg-amber-500/15 text-amber-700 dark:text-amber-400";
const GREEN = "bg-[#e7f8ef] text-[#0c7a43]";
const RED = "bg-red-500/10 text-red-700 dark:text-red-400";
const GREY = "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.07] dark:text-fog/65";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

/** The state Google reports for a Google post, as recorded on the job. */
function googleState(job: PublishJob): string | null {
  const state = job.result?.state;
  return typeof state === "string" ? state : null;
}

function statusChip(job: PublishJob, c: StatusDict): Chip {
  if (job.status === "succeeded") {
    // A Google post is only "published" when Google says it is live. Its own
    // state (scheduled, processing, rejected, gone) is what the merchant needs.
    switch (googleState(job)) {
      case "SCHEDULED":
        return { label: c.scheduledOnGoogle, cls: AMBER };
      case "PROCESSING":
        return { label: c.reviewing, cls: AMBER };
      case "REJECTED":
        return { label: c.rejectedByGoogle, cls: RED };
      case "GONE":
        return { label: c.goneFromGoogle, cls: GREY };
      default:
        return { label: c.published, cls: GREEN };
    }
  }
  if (job.status === "running") return { label: c.publishing, cls: AMBER };
  if (job.status === "failed" || job.status === "dead") return { label: c.failed, cls: RED };
  if (job.status === "cancelled") {
    // A deleted post was removed from its platform; a cancelled one never
    // went out. Saying "deleted" for both would hide the difference.
    return job.result?.deleted === true
      ? { label: c.deleted, cls: GREY }
      : { label: c.cancelled, cls: GREY };
  }
  if (QUEUED_STATUSES.has(job.status)) {
    return { label: job.scheduled_at ? c.scheduled : c.queued, cls: AMBER };
  }
  return { label: job.status, cls: GREY };
}

export default function PublishedPosts({ onPublish }: { onPublish: (date?: string) => void }) {
  const { jobs, error, busy, refresh, displayName, removeJobs, cancelJob, deletableIds } = usePublishJobs();
  const { posts: legacyPosts, error: legacyError, refresh: refreshLegacy } = useLocationPosts();
  const { t, locale } = useI18n();
  const p = t.publish;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [armDelete, setArmDelete] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [removingIds, setRemovingIds] = useState<Set<string>>(new Set());
  const [openId, setOpenId] = useState<string | null>(null);
  const [openLegacyId, setOpenLegacyId] = useState<string | null>(null);
  const [legacyBusy, setLegacyBusy] = useState<string | null>(null);
  const [legacyErrorState, setLegacyErrorState] = useState<string | null>(null);
  // One feed holds two different things: posts we published through the
  // pipeline (social + Google) and legacy Google posts. Filtering by source
  // is what makes a long feed readable.
  const [sourceFilter, setSourceFilter] = useState<"all" | "social" | "google">("all");
  // Default "published": the common case is checking what went out, not
  // scrolling drafts and failures. "All" is one click away.
  const [statusFilter, setStatusFilter] = useState<"published" | "all" | "scheduled" | "failed">(
    "published",
  );

  const feedError = error ?? legacyError;
  const openJob = openId ? (jobs ?? []).find((j) => j.job_id === openId) ?? null : null;
  const openLegacy = openLegacyId
    ? (legacyPosts ?? []).find((post) => post.id === openLegacyId) ?? null
    : null;

  useEffect(() => {
    if (!jobs) return;
    setRemovingIds((prev) => {
      const next = new Set<string>();
      prev.forEach((id) => {
        if (jobs.some((j) => j.job_id === id)) next.add(id);
      });
      return next.size === prev.size ? prev : next;
    });
  }, [jobs]);

  useEffect(() => {
    if (removingIds.size === 0) return;
    const t = setInterval(() => { void refresh(true); }, 4000);
    return () => clearInterval(t);
  }, [removingIds.size, refresh]);

  const scheduledEntries = useMemo<ScheduledEntry[]>(() => {
    return (jobs ?? [])
      .filter((j) => j.scheduled_at)
      .map((j) => ({
        id: j.job_id,
        name: (j.caption ?? j.method ?? "post").toString().slice(0, 40),
        scheduledAt: j.scheduled_at as string,
        platform: j.platform ?? "Google Business Profile",
        thumbnailUrl: (j.media_url as string) ?? undefined,
      }));
  }, [jobs]);

  const list = useMemo<FeedEntry[]>(() => {
    const entries: FeedEntry[] = [];
    for (const job of jobs ?? []) {
      entries.push({ kind: "job", at: Date.parse(job.created_at) || 0, job });
    }
    for (const post of legacyPosts ?? []) {
      // When it went out: publish time; when waiting: schedule time.
      const at = Date.parse(post.published_at ?? post.scheduled_on ?? post.created_at) || 0;
      entries.push({ kind: "legacy", at, post });
    }
    return entries.sort((a, b) => b.at - a.at);
  }, [jobs, legacyPosts]);

  const labels =
    locale === "ar"
      ? {
          all: "الكل",
          allPosts: "كل المنشورات",
          social: "منشورات التواصل",
          google: "منشورات Google",
          emptyFilter: "لا يوجد شيء في هذا التصنيف.",
        }
      : {
          all: "All",
          allPosts: "All posts",
          social: "Social posts",
          google: "Google Business posts",
          emptyFilter: "Nothing in this filter.",
        };
  const isGoogleEntry = (e: FeedEntry) =>
    e.kind === "legacy" || e.job.platform === "google_reviews";
  // One state per entry, shared by the filter and the card badges:
  // scheduled = still queued or waiting for its time, failed = terminal
  // without a platform artifact, published = everything that actually went out.
  const entryState = (e: FeedEntry): "published" | "scheduled" | "failed" => {
    if (e.kind === "job") {
      if (QUEUED_STATUSES.has(e.job.status) || e.job.status === "running") return "scheduled";
      // A post removed from its platform was published and then taken down:
      // it stays in the feed as a history card with a "Deleted" chip rather
      // than being binned under "Failed".
      if (e.job.status === "cancelled" && e.job.result?.deleted === true) return "published";
      if (TERMINAL_STATUSES.has(e.job.status)) return "failed";
      if (e.job.status === "succeeded" && e.job.scheduled_at && !e.job.result) return "scheduled";
      return "published";
    }
    const s = (e.post.status || "").toLowerCase();
    if (s === "failed" || s === "rejected") return "failed";
    if (s === "scheduled" || s === "draft" || s === "pending") return "scheduled";
    return "published";
  };
  const statusCounts = useMemo(() => {
    const counts = { all: list.length, published: 0, scheduled: 0, failed: 0 };
    for (const entry of list) counts[entryState(entry)] += 1;
    return counts;
  }, [list]);
  const statusList = useMemo(
    () =>
      statusFilter === "all"
        ? list
        : list.filter((entry) => entryState(entry) === statusFilter),
    [list, statusFilter],
  );
  const socialList = useMemo(() => statusList.filter((e) => !isGoogleEntry(e)), [statusList]);
  const googleList = useMemo(() => statusList.filter(isGoogleEntry), [statusList]);
  const filteredList =
    sourceFilter === "social"
      ? socialList
      : sourceFilter === "google"
        ? googleList
        : statusList;

  const toggle = (id: string) => {
    setArmDelete(false);
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectedDeletable = deletableIds.filter((id) => checked.has(id));

  const removeIds = async (ids: string[]) => {
    const res = await removeJobs(ids);
    if (res.queued) {
      setRemovingIds((prev) => {
        const next = new Set(prev);
        ids.forEach((id) => next.add(id));
        return next;
      });
    }
    setNotice(
      res.error
        ? { kind: "err", text: res.error }
        : res.queued
          ? { kind: "ok", text: p.removalStarted }
          : res.failed > 0
            ? { kind: "err", text: p.deleteFailed }
            : res.removed === 0
              ? { kind: "err", text: p.removedNone }
              : { kind: "ok", text: res.removed === 1 ? p.removedOne : fill(p.removedN, { n: fmt(res.removed) }) },
    );
    setTimeout(() => setNotice(null), 6000);
  };

  const bulkDelete = async () => {
    if (selectedDeletable.length === 0) return;
    await removeIds(selectedDeletable);
    setChecked(new Set());
    setArmDelete(false);
  };

  const doCancel = async (job: PublishJob) => {
    const res = await cancelJob(job.job_id);
    setNotice(
      res.error
        ? { kind: "err", text: res.error }
        : { kind: "ok", text: p.cancelledOk },
    );
    setTimeout(() => setNotice(null), 6000);
  };

  const removeLegacy = async (post: LocationPost) => {
    const id = post.id;
    setLegacyBusy(`remove:${id}`);
    setLegacyErrorState(null);
    try {
      await apiFetch(`/api/v1/posts/${encodeURIComponent(id)}/google`, { method: "DELETE" });
      setNotice({ kind: "ok", text: p.removedOne });
      setOpenLegacyId(null);
      await refreshLegacy();
    } catch (e) {
      setLegacyErrorState(e instanceof Error ? e.message : "Could not remove the post.");
    } finally {
      setLegacyBusy(null);
    }
  };

  const saveLegacy = async (patch: Record<string, unknown>) => {
    if (!openLegacy) return;
    const id = openLegacy.id;
    setLegacyBusy(`save:${id}`);
    setLegacyErrorState(null);
    try {
      await apiFetch(`/api/v1/posts/${encodeURIComponent(id)}/google`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      setNotice({ kind: "ok", text: p.detail.saved });
      await refreshLegacy();
    } catch (e) {
      setLegacyErrorState(e instanceof Error ? e.message : "Could not save the change.");
    } finally {
      setLegacyBusy(null);
    }
  };

  return (
    <div className="flex flex-col">
      {/* ── Header ── */}
      <div className="shrink-0 border-b border-ink/[0.06] bg-white px-6 py-5 dark:border-fog/[0.06] dark:bg-ink">
        <div className="mx-auto flex max-w-[1280px] flex-wrap items-end justify-between gap-4 xl:max-w-[1600px] 2xl:max-w-[1800px]">
          <div className="min-w-0">
            <h1 className="text-[22px] font-bold tracking-[-0.02em] text-ink dark:text-fog">{p.feedTitle}</h1>
            <p className="mt-1 max-w-xl text-[13px] leading-relaxed text-ink/65 dark:text-fog/65">
              {p.feedSub}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => onPublish()}
              className="flex items-center gap-2 rounded-[8px] bg-deep-violet px-5 py-2.5 text-[13px] font-bold text-white shadow-[0_10px_20px_-12px_rgba(61,29,110,0.9)] transition duration-200 hover:bg-deep-violet/90 active:translate-y-0.5 active:scale-[0.98] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" className="h-3.5 w-3.5">
                <path d="M12 19V5" strokeLinecap="round" />
                <path d="M5 12l7-7 7 7" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              {p.publish}
            </button>
            <button
              type="button"
              onClick={() => {
                void refresh();
                void refreshLegacy();
              }}
              aria-label={p.refreshAria}
              title={p.refreshTitle}
              className="flex h-10 w-10 items-center justify-center rounded-[8px] border border-ink/[0.08] bg-white text-ink/65 shadow-[0_8px_18px_-14px_rgba(61,29,110,0.6)] transition duration-200 hover:bg-ink/[0.04] hover:text-ink active:translate-y-0.5 active:scale-[0.98] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:border-fog/[0.1] dark:bg-fog/[0.04] dark:text-fog/65"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden>
                <path d="M20 11a8 8 0 1 0-2.3 5.7" strokeLinecap="round" />
                <path d="M20 4v7h-7" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
        </div>
      </div>

      {notice && (
        <div className="px-6 pt-4">
          <div className="mx-auto max-w-[1280px] xl:max-w-[1600px] 2xl:max-w-[1800px]">
            <p
              role={notice.kind === "err" ? "alert" : "status"}
              className={`flex items-start gap-2.5 rounded-[8px] border px-4 py-3 text-[13px] font-medium shadow-[0_12px_28px_-22px_rgba(61,29,110,0.45)] ${
                notice.kind === "err"
                  ? "border-red-500/40 bg-red-50 text-red-700 dark:border-red-400/20 dark:bg-red-400/10 dark:text-red-300"
                  : "border-emerald-500/40 bg-emerald-50 text-emerald-700 dark:border-emerald-400/20 dark:bg-emerald-400/10 dark:text-emerald-300"
              }`}
            >
              {notice.text}
            </p>
          </div>
        </div>
      )}

      {/* ── Feed ── */}
      <div className="px-6 pt-5">
        <div className="mx-auto max-w-[1280px] xl:max-w-[1600px] 2xl:max-w-[1800px]">
          <ScheduledPostsCalendar items={scheduledEntries} onScheduleDate={onPublish} />
        </div>
      </div>

      {/* Source filter: the feed holds pipeline posts and legacy Google posts,
          so "show me only Google" or "only social" has to be one click. */}
      <div className="px-6 pt-4">
        <div className="mx-auto flex max-w-[1280px] flex-wrap items-center gap-1.5 border-b border-ink/[0.06] pb-3 dark:border-fog/[0.08] xl:max-w-[1600px] 2xl:max-w-[1800px]">
          {/* Status first: it is the filter people reach for ("what went
              out?"), and Published is the default. Source narrows it after. */}
          {([
            { key: "published", label: p.status.published, count: statusCounts.published },
            { key: "all", label: labels.allPosts, count: statusCounts.all },
            { key: "scheduled", label: p.status.scheduled, count: statusCounts.scheduled },
            { key: "failed", label: p.status.failed, count: statusCounts.failed },
          ] as const).map((chip) => (
            <button
              key={chip.key}
              type="button"
              onClick={() => setStatusFilter(chip.key)}
              aria-pressed={statusFilter === chip.key}
              className={`rounded-full px-3.5 py-1.5 text-[12px] font-semibold transition ${
                statusFilter === chip.key
                  ? "bg-deep-violet text-white shadow-[0_8px_16px_-12px_rgba(61,29,110,0.9)]"
                  : "text-ink/65 hover:bg-ink/[0.04] dark:text-fog/65 dark:hover:bg-fog/[0.06]"
              }`}
            >
              {chip.label}
              <span className="ms-1.5 tabular-nums opacity-60">{chip.count}</span>
            </button>
          ))}
          <span aria-hidden className="mx-1 h-5 w-px self-center bg-ink/10 dark:bg-fog/10" />
          {([
            { key: "all", label: labels.all, count: statusList.length },
            { key: "social", label: labels.social, count: socialList.length },
            { key: "google", label: labels.google, count: googleList.length },
          ] as const).map((chip) => (
            <button
              key={chip.key}
              type="button"
              onClick={() => setSourceFilter(chip.key)}
              aria-pressed={sourceFilter === chip.key}
              className={`rounded-full px-3 py-1 text-[11.5px] font-semibold transition ${
                sourceFilter === chip.key
                  ? "bg-ink text-[var(--ui-on-ink)]"
                  : "text-ink/65 hover:bg-ink/[0.04] dark:text-fog/65 dark:hover:bg-fog/[0.06]"
              }`}
            >
              {chip.label}
              <span className="ms-1 tabular-nums opacity-60">{chip.count}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="px-6 pb-6 pt-5">
        <div className="mx-auto max-w-[1280px] xl:max-w-[1600px] 2xl:max-w-[1800px]">
          {jobs === null && legacyPosts === null && !feedError && (
            <div className="flex h-56 items-center justify-center"><LogoLoader size={28} /></div>
          )}
          {feedError && (
            <p role="alert" className="rounded-[8px] border border-red-500/40 bg-red-50 px-4 py-3 text-[13px] font-medium text-red-700 shadow-[0_12px_28px_-22px_rgba(61,29,110,0.45)] dark:border-red-400/20 dark:bg-red-400/10 dark:text-red-300">
              {feedError}
            </p>
          )}
          {jobs !== null && legacyPosts !== null && list.length === 0 && !feedError && (
            <div className="flex flex-col items-center rounded-[8px] border border-dashed border-ink/[0.12] bg-white px-6 py-14 text-center shadow-[0_18px_44px_-30px_rgba(61,29,110,0.45)] dark:border-fog/[0.12] dark:bg-ink">
              <span className="flex h-14 w-14 items-center justify-center rounded-[8px] bg-deep-violet/10 text-deep-violet">
                <svg className="h-6 w-6" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                  <rect x="3" y="4" width="18" height="16" rx="2" />
                  <path d="M3 10h18M8 4v16" strokeLinecap="round" />
                </svg>
              </span>
              <p className="mt-4 text-[17px] font-bold text-ink dark:text-fog">{p.emptyTitle}</p>
              <p className="mx-auto mt-2 max-w-sm text-[13px] leading-relaxed text-ink/65 dark:text-fog/65">
                {p.emptyBody}
              </p>
              <button
                type="button"
                onClick={() => onPublish()}
                className="mt-6 rounded-[8px] bg-deep-violet px-5 py-2.5 text-[13px] font-bold text-white shadow-[0_10px_20px_-12px_rgba(61,29,110,0.9)] transition duration-200 hover:bg-deep-violet/90 active:translate-y-0.5 active:scale-[0.98]"
              >
                {p.publishCta}
              </button>
            </div>
          )}
          {list.length > 0 && filteredList.length === 0 && (
            <p className="rounded-[8px] bg-ink/[0.03] px-4 py-6 text-center text-[13px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
              {labels.emptyFilter}
            </p>
          )}
          {(["social", "google"] as const).map((sectionKey) => {
            const entries = sectionKey === "social" ? socialList : googleList;
            if (entries.length === 0) return null;
            if (sourceFilter !== "all" && sourceFilter !== sectionKey) return null;
            return (
              <section key={sectionKey} className="mt-8 first:mt-0">
                <div className="mb-4 flex items-center gap-2 rounded-[8px] bg-[var(--ui-ink)] px-3.5 py-2 text-[var(--ui-on-ink)]">
                  <h2 className="text-[12px] font-bold uppercase tracking-[0.12em]">
                    {labels[sectionKey]}
                  </h2>
                  <span className="rounded-full bg-white/15 px-2 py-0.5 text-[10.5px] font-bold tabular-nums">
                    {entries.length}
                  </span>
                </div>
                <div className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-5">
                  {entries.map((entry) =>
                    entry.kind === "job" ? (
                      <PostCard
                        key={entry.job.job_id}
                        job={entry.job}
                        destination={displayName(entry.job)}
                        checked={checked.has(entry.job.job_id)}
                        onToggle={() => toggle(entry.job.job_id)}
                        onCancel={() => void doCancel(entry.job)}
                        onOpen={() => setOpenId(entry.job.job_id)}
                        busy={busy}
                        removing={removingIds.has(entry.job.job_id)}
                      />
                    ) : (
                      <LegacyPostCard
                        key={entry.post.id}
                        post={entry.post}
                        onDetails={() => setOpenLegacyId(entry.post.id)}
                        onRemove={() => {
                          if (window.confirm(`${p.detail.removeNow}: ${entry.post.location_name || entry.post.business_name}?`)) {
                            void removeLegacy(entry.post);
                          }
                        }}
                        busy={legacyBusy === `remove:${entry.post.id}`}
                        removing={false}
                      />
                    ),
                  )}
                </div>
              </section>
            );
          })}
        </div>
      </div>

      {/* ── Bulk removal bar ── */}
      {checked.size > 0 && (
        <div className="sticky bottom-3 z-20 mt-4 rounded-[8px] border border-ink/[0.08] bg-white px-5 py-3 shadow-[0_24px_48px_-24px_rgba(20,16,31,0.55)] dark:border-fog/[0.1] dark:bg-ink">
          <div className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-1 text-[13px] font-semibold text-ink/65 dark:text-fog/65">
              {fill(p.selectedLine, { n: fmt(selectedDeletable.length) })}
            </p>
            <button
              type="button"
              onClick={() => {
                const next = new Set<string>();
                deletableIds.forEach((id) => next.add(id));
                setChecked(next);
              }}
              className="rounded-[8px] border border-ink/[0.1] px-4 py-2 text-[12px] font-bold text-ink/60 transition duration-200 hover:bg-ink/[0.04] active:translate-y-0.5 active:scale-[0.98] dark:border-fog/[0.12] dark:text-fog/60"
            >
              {p.selectAll}
            </button>
            {selectedDeletable.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  if (!armDelete) {
                    setArmDelete(true);
                    return;
                  }
                  void bulkDelete();
                }}
                disabled={busy}
                className={`rounded-[8px] px-5 py-2.5 text-[13px] font-bold text-white shadow-[0_10px_20px_-12px_rgba(61,29,110,0.9)] transition duration-200 active:translate-y-0.5 active:scale-[0.98] disabled:opacity-50 ${
                  armDelete ? "bg-[#FF4F6E]" : "bg-deep-violet hover:bg-deep-violet/90"
                }`}
              >
                {busy ? p.working : armDelete ? fill(p.deleteNow, { n: fmt(selectedDeletable.length) }) : p.deleteFrom}
              </button>
            )}
          </div>
        </div>
      )}

      {openJob && (
        <PostDetailDialog
          key={openJob.job_id}
          job={openJob}
          destination={displayName(openJob)}
          chip={statusChip(openJob, p.status)}
          onClose={() => setOpenId(null)}
          onChanged={() => void refresh(true)}
          onRemove={(id) => {
            setOpenId(null);
            void removeIds([id]);
          }}
        />
      )}

      {openLegacy && (
        <GooglePostDetailDialog
          key={openLegacy.id}
          post={openLegacy}
          onClose={() => setOpenLegacyId(null)}
          onSave={(patch) => saveLegacy(patch)}
          onRemove={() => {
            if (window.confirm(`${p.detail.removeNow}: ${openLegacy.location_name || openLegacy.business_name}?`)) {
              void removeLegacy(openLegacy);
            }
          }}
          saving={legacyBusy === `save:${openLegacy.id}`}
          removing={legacyBusy === `remove:${openLegacy.id}`}
          error={legacyErrorState}
        />
      )}
    </div>
  );
}

/** Detail + edit dialog for a Google post that lives on Google directly. */
function GooglePostDetailDialog({
  post,
  onClose,
  onSave,
  onRemove,
  saving,
  removing,
  error,
}: {
  post: LocationPost;
  onClose: () => void;
  onSave: (patch: Record<string, unknown>) => void;
  onRemove: () => void;
  saving: boolean;
    removing: boolean;
  error: string | null;
}) {
  const { t } = useI18n();
  const d = t.publish.detail;
  const isEvent = post.post_type === "event" || post.post_type === "offer";
  const [caption, setCaption] = useState(post.title ?? "");
  const [description, setDescription] = useState(post.description ?? "");
  const [ctaType, setCtaType] = useState(post.cta_type ?? "");
  const [ctaUrl, setCtaUrl] = useState(post.cta_url ?? "");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4 py-6"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="google-post-detail-title"
        className="flex max-h-full w-full max-w-2xl flex-col overflow-hidden rounded-[8px] bg-white shadow-[0_40px_80px_-32px_rgba(20,16,31,0.65)] dark:bg-ink"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-ink/[0.06] px-5 py-4 dark:border-fog/[0.06]">
          <div className="flex min-w-0 items-center gap-2">
            <GoogleBusinessLogo size={16} />
            <div className="min-w-0">
              <h2 id="google-post-detail-title" className="truncate text-[15px] font-bold text-ink dark:text-fog">
                {post.location_name || post.business_name || "Google Business Profile"}
              </h2>
              <p className="mt-0.5 text-[12px] text-ink/65 dark:text-fog/65">
                {post.post_type}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            autoFocus
            aria-label={d.close}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] text-ink/65 transition hover:bg-ink/[0.04] hover:text-ink focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:text-fog/65"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden>
              <path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className="flex-1 space-y-3 overflow-y-auto p-5">
          <label className="block text-[12px] font-semibold text-ink/60 dark:text-fog/60">
            {d.caption}
            <textarea
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              rows={2}
              maxLength={500}
              className="mt-1 w-full resize-y rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-2.5 text-[13px] text-[var(--ui-text)] outline-none focus-visible:border-deep-violet/60"
            />
          </label>
          <label className="block text-[12px] font-semibold text-ink/60 dark:text-fog/60">
            {d.description}
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={4}
              maxLength={1500}
              className="mt-1 w-full resize-y rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-2.5 text-[13px] text-[var(--ui-text)] outline-none focus-visible:border-deep-violet/60"
            />
          </label>
          {!isEvent && (
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-[12px] font-semibold text-ink/60 dark:text-fog/60">
                {d.button}
                <select
                  value={ctaType}
                  onChange={(e) => setCtaType(e.target.value)}
                  className="mt-1 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-2.5 text-[13px] text-[var(--ui-text)] outline-none focus-visible:border-deep-violet/60"
                >
                  <option value="">{d.noButton}</option>
                  <option value="book">Book</option>
                  <option value="order">Order</option>
                  <option value="shop">Shop</option>
                  <option value="learn_more">Learn more</option>
                  <option value="sign_up">Sign up</option>
                  <option value="call">Call</option>
                </select>
              </label>
              {ctaType && ctaType !== "call" && (
                <label className="block text-[12px] font-semibold text-ink/60 dark:text-fog/60">
                  {d.buttonLink}
                  <input
                    type="url"
                    value={ctaUrl}
                    onChange={(e) => setCtaUrl(e.target.value)}
                    placeholder="https://…"
                    className="mt-1 w-full rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-2.5 text-[13px] text-[var(--ui-text)] outline-none focus-visible:border-deep-violet/60"
                  />
                </label>
              )}
            </div>
          )}
          {error && (
            <p role="alert" className="text-[12px] font-semibold text-red-600 dark:text-red-400">{error}</p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-ink/[0.06] px-5 py-3 dark:border-fog/[0.06]">
          <button
            type="button"
            onClick={() =>
              onSave({
                title: caption,
                description,
                cta_type: ctaType || null,
                cta_url: ctaUrl || null,
              })
            }
            disabled={saving}
            className="rounded-[8px] bg-deep-violet px-5 py-2.5 text-[13px] font-bold text-white shadow-[0_10px_20px_-12px_rgba(61,29,110,0.9)] transition duration-200 hover:bg-deep-violet/90 active:translate-y-0.5 active:scale-[0.98] disabled:opacity-50"
          >
            {saving ? d.saving : d.save}
          </button>
          <button
            type="button"
            onClick={onClose}
            disabled={saving || removing}
            className="rounded-[8px] border border-ink/[0.1] px-5 py-2.5 text-[13px] font-bold text-ink/60 transition duration-200 hover:bg-ink/[0.04] active:translate-y-0.5 active:scale-[0.98] disabled:opacity-50 dark:border-fog/[0.12] dark:text-fog/60"
          >
            {d.discard}
          </button>
          <button
            type="button"
            onClick={onRemove}
            disabled={saving || removing}
            className="ms-auto rounded-[8px] border border-red-500/40 px-5 py-2.5 text-[13px] font-bold text-red-700 transition duration-200 hover:bg-red-500/10 active:translate-y-0.5 active:scale-[0.98] disabled:opacity-50 dark:text-red-400"
          >
            {removing ? d.saving : d.removeNow}
          </button>
        </div>
      </div>
    </div>
  );
}

function legacyChip(post: LocationPost, c: StatusDict): Chip {
  if (post.status === "published") return { label: c.published, cls: GREEN };
  if (post.status === "scheduled") return { label: c.scheduled, cls: AMBER };
  if (post.status === "failed") return { label: c.failed, cls: RED };
  if (post.status === "archived") return { label: c.archived, cls: GREY };
  return { label: c.draft, cls: GREY };
}

/** A Google post that lives on Google (imported or legacy). It can be edited
 *  and removed through the Google API, so it gets the same details dialog as
 *  composer posts — the difference is that its actions talk to Google
 *  directly instead of the job queue. */
function LegacyPostCard({
  post,
  onDetails,
  onRemove,
  busy,
  removing,
}: {
  post: LocationPost;
  onDetails: () => void;
  onRemove: () => void;
  busy: boolean;
  removing: boolean;
}) {
  const { t, locale } = useI18n();
  const c = t.publish;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const chip = legacyChip(post, c.status);
  const text = post.title ? [post.title, post.description].filter(Boolean).join(" — ") : post.description;
  const hasMetrics = post.views !== null || post.cta_clicks !== null;
  const shownAt = post.published_at ?? post.created_at;
  const googleManageable = Boolean(post.google_post_id) && post.status !== "draft";

  return (
    <div className="group flex w-full flex-col overflow-hidden rounded-[8px] border border-ink/[0.06] bg-white text-left shadow-[0_18px_44px_-30px_rgba(61,29,110,0.45)] transition duration-200 hover:-translate-y-0.5 hover:shadow-[0_28px_52px_-28px_rgba(61,29,110,0.55)] dark:border-fog/[0.07] dark:bg-ink">
      <button
        type="button"
        onClick={onDetails}
        aria-label={`${c.detail.title}: ${post.location_name || post.business_name || "Google"}`}
        disabled={!googleManageable}
        className="relative block aspect-video w-full overflow-hidden bg-ink/[0.04] text-left focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 disabled:cursor-default dark:bg-fog/[0.06]"
      >
        <JobThumb url={post.image_urls[0] ?? null} platform="google_reviews" />
        <span className="absolute left-3 top-3 rounded-[8px] bg-white/90 px-2 py-0.5 text-[10px] font-bold uppercase tracking-[0.08em] text-deep-violet dark:bg-ink/85">
          Google
        </span>
        <span className={`absolute right-3 top-3 rounded-[8px] px-2 py-0.5 text-[10px] font-bold uppercase tracking-[0.08em] ${chip.cls}`}>
          {chip.label}
        </span>
      </button>
      <div className="flex flex-1 flex-col p-4">
        <span className="truncate text-[14px] font-bold text-ink dark:text-fog">
          {post.location_name || post.business_name || "Google Business Profile"}
        </span>
        {text && (
          <span className="mt-1.5 line-clamp-2 text-[13px] leading-relaxed text-ink/65 dark:text-fog/65">{text}</span>
        )}
        {post.status === "failed" && post.error && (
          <span className="mt-1 line-clamp-2 text-[11px] font-medium text-red-600 dark:text-red-400" title={post.error}>
            {post.error}
          </span>
        )}
        <span className="mt-auto flex flex-wrap items-center gap-1.5 pt-3">
          {googleManageable && (
            <button
              type="button"
              onClick={onDetails}
              className="rounded-[8px] border border-ink/[0.1] px-2 py-0.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] dark:border-fog/[0.12] dark:text-fog/60"
            >
              {c.detail.open}
            </button>
          )}
          {googleManageable && (
            <label className="flex cursor-pointer items-center gap-1.5 rounded-[8px] bg-ink/[0.05] px-2 py-1 text-[11px] font-semibold text-ink/60 dark:bg-fog/[0.07] dark:text-fog/60">
              <input
                type="checkbox"
                checked={removing}
                disabled={busy}
                onChange={onRemove}
                aria-label={fill(c.removeAria, { platform: "Google" })}
                className="h-3.5 w-3.5 accent-deep-violet"
              />
              {busy ? c.working : c.remove}
            </label>
          )}
          {post.status === "scheduled" && post.scheduled_on && (
            <span className="rounded-[8px] bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-700 dark:bg-amber-500/10 dark:text-amber-400">
              {new Date(post.scheduled_on).toLocaleDateString(dateLocale)}
            </span>
          )}
          {hasMetrics && (
            <span className="rounded-[8px] bg-ink/[0.05] px-2 py-0.5 text-[11px] font-semibold text-ink/65 dark:bg-fog/[0.07] dark:text-fog/65">
              {fill(c.views, { n: fmt(post.views ?? 0) })}{post.cta_clicks ? fill(c.clicks, { n: fmt(post.cta_clicks) }) : ""}
            </span>
          )}
          <span className="ml-auto shrink-0 text-[10px] text-ink/65 dark:text-fog/65">
            {new Date(shownAt).toLocaleDateString(dateLocale)}
          </span>
        </span>
      </div>
    </div>
  );
}

function PostCard({
  job,
  destination,
  checked,
  onToggle,
  onCancel,
  onOpen,
  busy,
  removing = false,
}: {
  job: PublishJob;
  destination: string;
  checked: boolean;
  onToggle: () => void;
  onCancel: () => void;
  onOpen: () => void;
  busy: boolean;
  removing?: boolean;
}) {
  const { t, locale } = useI18n();
  const c = t.publish;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const chip = statusChip(job, c.status);
  const metaLabel = (m: string) => c.methods[m as keyof typeof c.methods]?.label ?? m;
  const platform = job.platform as PlatformKey | null;
  const meta = platform ? PLATFORM_META[platform] : null;
  const removable = isRemovableJob(job);
  const cancellable = QUEUED_STATUSES.has(job.status);
  // A post that has already come down has no future date to show.
  const alreadyGone = job.result?.deleted === true;

  return (
    <div className="group flex w-full flex-col rounded-[8px] border border-ink/[0.06] bg-white shadow-[0_18px_44px_-30px_rgba(61,29,110,0.45)] transition duration-200 hover:-translate-y-0.5 hover:shadow-[0_28px_52px_-28px_rgba(61,29,110,0.55)] dark:border-fog/[0.07] dark:bg-ink">
      {/* Flags first: network, format and state read as one line of tags. */}
      <div className="flex items-center gap-2 border-b border-ink/[0.05] px-3.5 py-2 dark:border-fog/[0.07]">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-ink/[0.04] dark:bg-fog/[0.06]">
          <PlatformMark platform={platform ?? "google_reviews"} size={14} />
        </span>
        <span className="truncate text-[10.5px] font-bold uppercase tracking-[0.08em] text-ink/65 dark:text-fog/65">
          {meta?.label ?? c.postFallback}
        </span>
        {job.method && (
          <span className="shrink-0 rounded-full bg-deep-violet/10 px-2 py-0.5 text-[9px] font-bold uppercase tracking-[0.06em] text-deep-violet">
            {metaLabel(job.method)}
          </span>
        )}
        <span className={`ms-auto shrink-0 rounded-full px-2 py-0.5 text-[9px] font-bold uppercase tracking-[0.06em] ${chip.cls}`}>
          {chip.label}
        </span>
      </div>

      <button
        type="button"
        onClick={onOpen}
        aria-label={`${c.detail.title}: ${destination}`}
        className="flex items-start gap-3 px-3.5 pt-3 text-left focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40"
      >
        {job.media_url && (
          <span className="relative block h-12 w-12 shrink-0 overflow-hidden rounded-[8px] bg-ink/[0.04] dark:bg-fog/[0.06]">
            <JobThumb url={job.media_url} platform={platform} />
          </span>
        )}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-bold text-ink dark:text-fog">
            {destination}
          </span>
          <span className="mt-0.5 line-clamp-2 block text-[12px] leading-relaxed text-ink/65 dark:text-fog/65">
            {job.caption || c.noCaption}
          </span>
        </span>
      </button>

      {job.status === "failed" && job.last_error && (
        <p className="mx-3.5 mt-1 line-clamp-2 text-[11px] font-medium text-red-600 dark:text-red-400" title={job.last_error}>
          {job.last_error}
        </p>
      )}
      {typeof job.result?.delete_error === "string" && (
        <p className="mx-3.5 mt-1 line-clamp-2 text-[11px] font-medium text-red-600 dark:text-red-400" title={String(job.result.delete_error)}>
          {c.deleteFailed}
        </p>
      )}

      <div className="mt-auto flex flex-wrap items-center gap-1.5 border-t border-ink/[0.05] px-3.5 py-2.5 dark:border-fog/[0.07]">
        <button
          type="button"
          onClick={onOpen}
          className="rounded-[8px] border border-ink/[0.1] px-2 py-0.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] dark:border-fog/[0.12] dark:text-fog/60"
        >
          {c.detail.open}
        </button>
        {removable && !removing && (
          <label className="flex cursor-pointer items-center gap-1.5 rounded-[8px] bg-ink/[0.05] px-2 py-1 text-[11px] font-semibold text-ink/60 dark:bg-fog/[0.07] dark:text-fog/60">
            <input
              type="checkbox"
              checked={checked}
              onChange={onToggle}
              aria-label={fill(c.removeAria, { platform: meta?.label ?? c.unknownPlatform })}
              className="h-3.5 w-3.5 accent-deep-violet"
            />
            {c.remove}
          </label>
        )}
        {job.delete_at && !alreadyGone && (
          <span
            className="rounded-[8px] bg-ink/[0.05] px-2 py-0.5 text-[11px] font-semibold text-ink/65 dark:bg-fog/[0.07] dark:text-fog/65"
            title={fill(c.comesDownTitle, { date: new Date(job.delete_at).toLocaleString(dateLocale) })}
          >
            {fill(c.comesDown, { date: new Date(job.delete_at).toLocaleDateString(dateLocale) })}
          </span>
        )}
        {job.scheduled_at && (
          <span className="rounded-[8px] bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-700 dark:bg-amber-500/10 dark:text-amber-400">
            {new Date(job.scheduled_at).toLocaleDateString(dateLocale)}
          </span>
        )}
        {cancellable && (
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="rounded-[8px] border border-ink/[0.1] px-2 py-0.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] disabled:opacity-50 dark:border-fog/[0.12] dark:text-fog/60"
          >
            {c.cancel}
          </button>
        )}
        <span className="ml-auto shrink-0 text-[10px] text-ink/65 dark:text-fog/65">
          {new Date(job.created_at).toLocaleDateString(dateLocale)}
        </span>
      </div>
    </div>
  );
}

/** The post's own media, with the platform mark as fallback: a media URL
 * that 404s (deleted at the provider, expired storage link) must not leave
 * a broken-image glyph in the feed. */
function JobThumb({ url, platform }: { url?: string | null; platform: PlatformKey | null }) {
  const [failed, setFailed] = useState(false);
  if (!url || failed) {
    return (
      <span className="grid h-full w-full place-items-center text-ink/65 dark:text-fog/65">
        {platform === "google_reviews" ? <GoogleBusinessLogo size={28} /> : platform ? <PlatformMark platform={platform} size={28} /> : null}
      </span>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element -- provider + storage hosts (no next.config allowlist)
    <img
      src={url}
      alt=""
      loading="lazy"
      onError={() => setFailed(true)}
      className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]"
    />
  );
}
