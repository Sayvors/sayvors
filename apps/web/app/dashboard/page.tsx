"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/lib/auth-context";
import { apiFetch } from "@/lib/api-rag";
import { approveReply, editReply, fetchOverview, generateReply, regenerateReply, retryReply, type ReviewReplyDTO } from "@/lib/api-analytics";
import { dedupeBusinesses } from "@/lib/channel-identity";
import GlanceStrip from "@/components/dashboard/GlanceStrip";
import LatestReviewsCard from "@/components/dashboard/LatestReviewsCard";
import ReviewTicketsCard from "@/components/dashboard/ReviewTicketsCard";
import TodayDecisionLinks from "@/components/dashboard/TodayDecisionLinks";
// import ReviewPipelineTester from "@/components/dashboard/ReviewPipelineTester";
import { useI18n } from "@/lib/i18n/I18nProvider";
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

interface AttentionItem {
  severity: "high" | "medium";
  title: string;
  detail: string;
  href: string;
}

/** One row per review — newest draft wins (the backend may hold older duplicates). */
function dedupeDraftsByReview(list: ReviewReplyDTO[]): ReviewReplyDTO[] {
  const seen = new Map<string, ReviewReplyDTO>();
  for (const d of list) {
    const prev = seen.get(d.review_id);
    if (!prev || d.created_at > prev.created_at) seen.set(d.review_id, d);
  }
  return [...seen.values()];
}

function detailFromError(e: unknown, fallback: string): string {
  // apiFetch throws the raw response body — extract the server's detail
  // (e.g. "Failed to post reply to Google: No refresh token available").
  if (e instanceof Error) {
    try {
      const parsed = JSON.parse(e.message) as { detail?: unknown };
      if (typeof parsed.detail === "string") return parsed.detail;
    } catch {
      /* not JSON — keep the fallback */
    }
  }
  return fallback;
}

interface EditedItem {
  id: string;
  review_id: string;
  channel_id: string;
  rating: number;
  review_text: string | null;
  reviewer_name: string | null;
  previous_rating: number | null;
}

interface ScheduledItem {
  kind: "post" | "photo";
  id: string;
  title: string;
  location: string;
  at: string;
}

/** Date-only formatter locale for the active UI language (Latin digits). */
function dateLocaleOf(locale: string): string {
  return locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
}

/** "Today 6:00 PM" / "tomorrow 9:00 AM" / "Sep 25 9:00 AM" (localized). */
function fmtWhen(
  iso: string,
  locale: string,
  words: { today: string; tomorrow: string },
): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const tag = dateLocaleOf(locale);
  const time = d.toLocaleTimeString(tag, { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return `${words.today} ${time}`;
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  if (d.toDateString() === tomorrow.toDateString()) return `${words.tomorrow} ${time}`;
  return `${d.toLocaleDateString(tag, { month: "short", day: "numeric" })} ${time}`;
}

function AttentionQueue() {
  const { t, dir, locale } = useI18n();
  const [items, setItems] = useState<AttentionItem[] | null>(null);
  const [drafts, setDrafts] = useState<ReviewReplyDTO[]>([]);
  const [draftTotal, setDraftTotal] = useState(0);
  const [channelIds, setChannelIds] = useState<string[]>([]);
  const [channelNames, setChannelNames] = useState<Record<string, string>>({});
  const [draftsOpen, setDraftsOpen] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [enginingId, setEnginingId] = useState<string | null>(null);
  const [approvingAll, setApprovingAll] = useState(false);
  const [approveProgress, setApproveProgress] = useState({ done: 0, total: 0 });
  const [draftError, setDraftError] = useState<string | null>(null);
  // Inline editing of a draft right on its dashboard card.
  const [editingDraftId, setEditingDraftId] = useState<string | null>(null);
  const [editingDraftText, setEditingDraftText] = useState("");
  const [savingDraftId, setSavingDraftId] = useState<string | null>(null);
  const [failed, setFailed] = useState<ReviewReplyDTO[]>([]);
  const [failedTotal, setFailedTotal] = useState(0);
  const [failedOpen, setFailedOpen] = useState(false);
  const [generatingId, setGeneratingId] = useState<string | null>(null);
  const [remakingAll, setRemakingAll] = useState(false);
  const [remakeProgress, setRemakeProgress] = useState({ done: 0, total: 0 });
  const [failedError, setFailedError] = useState<string | null>(null);
  const [flagged, setFlagged] = useState<{ channel_id: string; review_id: string; rating: number; review_text: string | null; reviewer_name: string | null }[]>([]);
  const [flaggedTotal, setFlaggedTotal] = useState(0);
  const [flaggedOpen, setFlaggedOpen] = useState(false);
  const [edited, setEdited] = useState<EditedItem[]>([]);
  const [editedTotal, setEditedTotal] = useState(0);
  const [editedOpen, setEditedOpen] = useState(false);
  const [editedDrafts, setEditedDrafts] = useState<Record<string, ReviewReplyDTO>>({});
  const [editedApprovingId, setEditedApprovingId] = useState<string | null>(null);
  const [editedRewritingId, setEditedRewritingId] = useState<string | null>(null);
  const [editedGeneratingId, setEditedGeneratingId] = useState<string | null>(null);
  const [editedError, setEditedError] = useState<string | null>(null);
  // Scheduled posts + photos: shown only when something is actually queued.
  const [scheduled, setScheduled] = useState<ScheduledItem[]>([]);
  const [scheduledTotal, setScheduledTotal] = useState(0);
  const [scheduledOpen, setScheduledOpen] = useState(false);

  useQuery({
    queryKey: ["attention", "queue"],
    queryFn: async () => {
      const found: AttentionItem[] = [];
      try {
        const [overview, channelData] = await Promise.all([
          fetchOverview(30, null).catch(() => null),
          apiFetch("/api/v1/channels?limit=100").catch(() => null),
        ]);
        const rawChannels: DashboardChannel[] = (channelData?.channels ?? []).filter(
          (c: { platform: string }) => c.platform === "google_reviews"
        );
        const googleChannels = dedupeBusinesses(rawChannels);
        setChannelIds(googleChannels.map((c: { id: string }) => c.id));
        const names: Record<string, string> = {};
        for (const ch of channelData?.channels ?? []) {
          if (ch?.id) names[ch.id] = ch.display_name ?? "Google location";
        }
        setChannelNames(names);
        let pendingTotal = 0;
        const pendingLists: ReviewReplyDTO[][] = await Promise.all(
          googleChannels.map(async (c: { id: string }) => {
            try {
              const r = await apiFetch(`/api/v1/channels/${c.id}/reviews?status=pending_approval&limit=5`);
              pendingTotal += r.pending ?? 0;
              return (r.replies ?? []) as ReviewReplyDTO[];
            } catch {
              return [];
            }
          })
        );
        if (pendingTotal > 0) {
          setDraftTotal(pendingTotal);
          setDrafts(dedupeDraftsByReview(pendingLists.flat()).slice(0, 5));
        }
        const failedLists = await Promise.all(
          googleChannels.map(async (c: { id: string }) => {
            try {
              const r = await apiFetch(`/api/v1/channels/${c.id}/reviews?status=failed&limit=100`);
              return (r.replies ?? []) as ReviewReplyDTO[];
            } catch {
              return [];
            }
          })
        );
        const uniqueFailed = dedupeDraftsByReview(failedLists.flat());
        setFailedTotal(uniqueFailed.length);
        setFailed(uniqueFailed.slice(0, 5));
        try {
          const data = await apiFetch("/api/v1/analytics/reviews/insights?status=skipped&limit=20");
          const total = data.total ?? 0;
          setFlaggedTotal(total);
          setFlagged((data.items ?? []).map((it: { channel_id: string; review_id: string; rating: number; review_text: string | null; reviewer_name: string | null }) => ({
            channel_id: it.channel_id,
            review_id: it.review_id,
            rating: it.rating,
            review_text: it.review_text,
            reviewer_name: it.reviewer_name,
          })));
        } catch {
          /* flagged section hidden on error */
        }
        try {
          const data = await apiFetch("/api/v1/analytics/reviews/insights?edited=true&limit=50");
          const flagged = ((data.items ?? []) as { id: string; review_id: string; channel_id: string; rating: number; review_text: string | null; reviewer_name: string | null; previous_rating: number | null; edited?: boolean }[])
            .filter((it) => it.edited === true);
          const topEdited = flagged.slice(0, 5).map((it) => ({
            id: it.id,
            review_id: it.review_id,
            channel_id: it.channel_id,
            rating: it.rating,
            review_text: it.review_text,
            reviewer_name: it.reviewer_name,
            previous_rating: it.previous_rating,
          }));
          setEditedTotal(flagged.length);
          setEdited(topEdited);
          const channelSet = new Set(topEdited.map((it) => it.channel_id));
          const editedReviewIds = new Set(topEdited.map((it) => it.review_id));
          const draftMap: Record<string, ReviewReplyDTO> = {};
          await Promise.all(
            [...channelSet].map(async (chId) => {
              try {
                const r = await apiFetch(`/api/v1/channels/${chId}/reviews?status=pending_approval&limit=100`);
                for (const d of (r.replies ?? []) as ReviewReplyDTO[]) {
                  if (!editedReviewIds.has(d.review_id)) continue;
                  const prev = draftMap[d.review_id];
                  if (!prev || (d.created_at ?? "") > (prev.created_at ?? "")) draftMap[d.review_id] = d;
                }
              } catch {
                /* queue unavailable */
              }
            })
          );
          const drafts = topEdited.map((it) => draftMap[it.review_id]).filter(Boolean) as ReviewReplyDTO[];
          setEditedDrafts(Object.fromEntries(drafts.map((d) => [d.review_id, d])));
        } catch {
          /* edited section hidden on error */
        }
        try {
          // Scheduled items are keyed by the native Google location id. The
          // dashboard never reads legacy provider listings.
          const locs = googleChannels
            .filter((c) => c.listing_id)
            .slice(0, 10);
          const locNames: Record<string, string> = {};
          for (const c of locs) {
            if (c.listing_id) locNames[c.listing_id] = c.display_name ?? "Location";
          }
          const sched: ScheduledItem[] = [];
          await Promise.all(locs.map(async (loc) => {
            const lid = loc.listing_id!;
            const [postRows, mediaRows] = await Promise.all([
              (async () => {
                try {
                  const d = await apiFetch(`/api/v1/posts?listing_id=${encodeURIComponent(lid)}`);
                  return (Array.isArray(d) ? d : []) as Record<string, unknown>[];
                } catch {
                  return [] as Record<string, unknown>[];
                }
              })(),
              (async () => {
                try {
                  const d = await apiFetch(`/api/v1/media?listing_id=${encodeURIComponent(lid)}`);
                  const arr = Array.isArray(d) ? d : (d as { media?: unknown }).media;
                  return (Array.isArray(arr) ? arr : []) as Record<string, unknown>[];
                } catch {
                  return [] as Record<string, unknown>[];
                }
              })(),
            ]);
            for (const p of postRows) {
              if (p.status === "scheduled" && typeof p.scheduled_on === "string") {
                sched.push({
                  kind: "post", id: String(p.id ?? ""),
                  title: String(p.title || "Untitled post"),
                  location: locNames[lid] ?? "Location", at: p.scheduled_on,
                });
              }
            }
            for (const m of mediaRows) {
              if (m.status === "scheduled" && typeof m.scheduled_on === "string") {
                const caption = typeof m.caption === "string" && m.caption.trim()
                  ? m.caption.trim()
                  : `Photo · ${String(m.category ?? "gallery").replace(/_/g, " ")}`;
                sched.push({
                  kind: "photo", id: String(m.id ?? ""),
                  title: caption, location: locNames[lid] ?? "Location",
                  at: m.scheduled_on,
                });
              }
            }
          }));
          sched.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));
          setScheduledTotal(sched.length);
          setScheduled(sched.slice(0, 5));
        } catch {
          /* scheduled row hidden on error */
        }
        const delta = overview?.period.rating_delta;
        if (typeof delta === "number" && delta < 0) {
          found.push({
            severity: "high",
            title: t.dashboard.attention.ratingDippedTitle(delta),
            detail: t.dashboard.attention.ratingDippedDetail,
            // The rating trend and distribution charts live in Analytics;
            // deep-link to the rating movement analysis section.
            href: "/dashboard/analytics#rating-movement",
          });
        }
        // Only claim a field is missing when Google actually answered the
        // profile query. Channels fetched before phone/website were in the
        // read mask carry profile_fields_checked=false and stay quiet.
        const profiled = googleChannels.filter(
          (c) => c.profile_fields_checked === true
        );
        const missingPhone = profiled.filter((c) => !c.phone);
        if (missingPhone.length > 0) {
          found.push({
            severity: "medium",
            title: missingPhone.length === 1
              ? t.dashboard.attention.noPhoneTitle(missingPhone[0].display_name ?? "your profile")
              : t.dashboard.attention.noPhoneTitlePlural(missingPhone.length),
            detail: t.dashboard.attention.noPhoneDetail,
            href: "/dashboard/locations?tab=details",
          });
        }
        const missingSite = profiled.filter((c) => !(c.website || "").trim());
        if (missingSite.length > 0) {
          found.push({
            severity: "medium",
            title: missingSite.length === 1
              ? t.dashboard.attention.noSiteTitle(missingSite[0].display_name ?? "your profile")
              : t.dashboard.attention.noSiteTitlePlural(missingSite.length),
            detail: t.dashboard.attention.noSiteDetail,
            href: "/dashboard/locations?tab=details",
          });
        }
      } catch {
        /* offline — card stays hidden */
      }
      setItems(found.slice(0, 3));
      return null;
    },
    staleTime: 60 * 1000,
  });

  // Sync: attentionQuery drives nothing extra — state is set inside queryFn.
  // (Kept as side effects for incremental migration; ideal form derives state.)


  async function approveDraft(channelId: string, replyId: string) {    setApprovingId(replyId);
    setDraftError(null);
    try {
      await approveReply(channelId, replyId);
      setDrafts((prev) => prev.filter((d) => d.id !== replyId));
      setDraftTotal((t) => Math.max(0, t - 1));
    } catch (e) {
      // apiFetch throws the raw response body — extract the server's detail
      // (e.g. "Failed to post reply to Google: No refresh token available").
      let msg = t.dashboard.attention.couldNotPublishReply;
      if (e instanceof Error) {
        try {
          const parsed = JSON.parse(e.message) as { detail?: unknown };
          if (typeof parsed.detail === "string") msg = parsed.detail;
        } catch {
          /* not JSON — keep the generic message */
        }
      }
      setDraftError(msg);
    } finally {
      setApprovingId(null);
    }
  }

  async function saveDraftText(d: ReviewReplyDTO) {
    const text = editingDraftText.trim();
    if (!text) return;
    setSavingDraftId(d.id);
    setDraftError(null);
    try {
      const saved = await editReply(d.channel_id, d.id, text);
      setDrafts((prev) => prev.map((x) => (x.id === d.id ? { ...x, reply_text: saved.reply_text } : x)));
      setEditingDraftId(null);
    } catch (e) {
      setDraftError(detailFromError(e, t.dashboard.attention.couldNotSaveEdit));
    } finally {
      setSavingDraftId(null);
    }
  }

  async function approveEditedDraft(d: ReviewReplyDTO, reviewId: string) {
    setEditedApprovingId(d.id);
    setEditedError(null);
    try {
      await approveReply(d.channel_id, d.id);
      // Publishing the updated reply clears the edited flag server-side
      // (review.replied → posted) — drop the card locally right away.
      setEdited((prev) => prev.filter((x) => x.review_id !== reviewId));
      setEditedTotal((t) => Math.max(0, t - 1));
      setEditedDrafts((prev) => {
        const next = { ...prev };
        delete next[reviewId];
        return next;
      });
    } catch (e) {
      setEditedError(detailFromError(e, "Could not publish that reply. Try again."));
    } finally {
      setEditedApprovingId(null);
    }
  }

  async function rewriteEditedDraft(d: ReviewReplyDTO) {
    if (editedRewritingId !== null) return;
    setEditedRewritingId(d.id);
    setEditedError(null);
    try {
      const fresh = await regenerateReply(d.channel_id, d.id, true);
      setEditedDrafts((prev) => ({
        ...prev,
        [d.review_id]: {
          ...d,
          reply_text: fresh.reply_text,
          generation_attempt: fresh.generation_attempt ?? (d.generation_attempt ?? 1) + 1,
        },
      }));
    } catch (e) {
      setEditedError(detailFromError(e, t.dashboard.attention.engineRewriteFailed));
    } finally {
      setEditedRewritingId(null);
    }
  }

  async function generateEditedDraft(d: EditedItem) {
    if (editedGeneratingId !== null) return;
    setEditedGeneratingId(d.id);
    setEditedError(null);
    try {
      const fresh = await generateReply(d.channel_id, {
        review_id: d.review_id,
        rating: d.rating,
        review_text: d.review_text,
        reviewer_name: d.reviewer_name,
      });
      setEditedDrafts((prev) => ({ ...prev, [d.review_id]: fresh }));
    } catch (e) {
      setEditedError(detailFromError(e, t.dashboard.attention.couldNotDraftReply));
    } finally {
      setEditedGeneratingId(null);
    }
  }

  async function engineRedraft(d: ReviewReplyDTO) {
    if (enginingId !== null) return;
    setEnginingId(d.id);
    setDraftError(null);
    try {
      const fresh = await regenerateReply(d.channel_id, d.id, true);
      setDrafts((prev) => prev.map((x) => (x.id === d.id ? { ...x, reply_text: fresh.reply_text, generation_attempt: fresh.generation_attempt ?? (x.generation_attempt ?? 1) + 1 } : x)));
    } catch (e) {
      // apiFetch throws the raw response body — extract the server's detail
      // (e.g. "Engine generation failed: 403 Access denied").
      let msg = "Engine rewrite failed. Try again.";
      if (e instanceof Error) {
        try {
          const parsed = JSON.parse(e.message) as { detail?: unknown };
          if (typeof parsed.detail === "string") msg = parsed.detail;
        } catch {
          /* not JSON — keep the generic message */
        }
      }
      setDraftError(msg);
    } finally {
      setEnginingId(null);
    }
  }

  async function approveAll() {
    if (approvingAll || approvingId !== null || enginingId !== null) return;
    setApprovingAll(true);
    setDraftError(null);
    try {
      const lists = await Promise.all(
        channelIds.map(async (id) => {
          try {
            const r = await apiFetch(`/api/v1/channels/${id}/reviews?status=pending_approval&limit=100`);
            return (r.replies ?? []) as ReviewReplyDTO[];
          } catch {
            return [];
          }
        })
      );
      const all = dedupeDraftsByReview(lists.flat());
      setApproveProgress({ done: 0, total: all.length });
      let ok = 0;
      const failed: string[] = [];
      for (const d of all) {
        try {
          await approveReply(d.channel_id, d.id);
          ok += 1;
        } catch {
          failed.push(d.id);
        }
        setApproveProgress({ done: ok + failed.length, total: all.length });
      }
      setDrafts((prev) => prev.filter((d) => failed.includes(d.id)));
      setDraftTotal((t) => Math.max(0, t - ok));
      if (failed.length > 0) {
        setDraftError(t.dashboard.attention.publishedOfFailed(ok, all.length, failed.length));
      }
    } catch {
      setDraftError(t.dashboard.attention.couldNotPublish);
    } finally {
      setApprovingAll(false);
      setApproveProgress({ done: 0, total: 0 });
    }
  }

  async function remakeDraft(d: ReviewReplyDTO) {
    if (generatingId !== null || remakingAll) return;
    // A live draft already covers this review — drop the stale failed row.
    if (drafts.some((x) => x.review_id === d.review_id)) {
      setFailed((prev) => prev.filter((x) => x.id !== d.id));
      setFailedTotal((t) => Math.max(0, t - 1));
      return;
    }
    setGeneratingId(d.id);
    setFailedError(null);
    try {
      // Backend retry regenerates the text when generation failed, or
      // simply returns the row to the approval queue when publishing failed.
      const fresh = await retryReply(d.channel_id, d.id);
      setFailed((prev) => prev.filter((x) => x.id !== d.id));
      setFailedTotal((t) => Math.max(0, t - 1));
      setDrafts((prev) => dedupeDraftsByReview([...prev, fresh]).slice(0, 5));
      setDraftTotal((t) => t + 1);
    } catch {
      setFailedError(t.dashboard.attention.retryFailed);
    } finally {
      setGeneratingId(null);
    }
  }

  async function remakeAll() {
    if (remakingAll || generatingId !== null) return;
    setRemakingAll(true);
    setFailedError(null);
    try {
      const lists = await Promise.all(
        channelIds.map(async (id) => {
          try {
            const r = await apiFetch(`/api/v1/channels/${id}/reviews?status=failed&limit=100`);
            return (r.replies ?? []) as ReviewReplyDTO[];
          } catch {
            return [];
          }
        })
      );
      const targets = dedupeDraftsByReview(lists.flat()).filter(
        (d) => !drafts.some((x) => x.review_id === d.review_id)
      );
      setRemakeProgress({ done: 0, total: targets.length });
      const freshOnes: ReviewReplyDTO[] = [];
      const stillFailed: ReviewReplyDTO[] = [];
      for (const d of targets) {
        try {
          const f = await retryReply(d.channel_id, d.id);
          freshOnes.push(f);
        } catch {
          stillFailed.push(d);
        }
        setRemakeProgress({ done: freshOnes.length + stillFailed.length, total: targets.length });
      }
      if (freshOnes.length > 0) {
        setDrafts((prev) => dedupeDraftsByReview([...prev, ...freshOnes]).slice(0, 5));
        setDraftTotal((t) => t + freshOnes.length);
      }
      // Refresh the failed list fresh — rows covered by live drafts stay hidden.
      const covered = new Set(freshOnes.map((f) => f.review_id));
      const remaining = dedupeDraftsByReview(stillFailed).filter((d) => !covered.has(d.review_id));
      setFailed(remaining.slice(0, 5));
      setFailedTotal(remaining.length);
      if (stillFailed.length > 0) {
        setFailedError(`${stillFailed.length} could not be retried. Try again.`);
      }
    } catch {
      setFailedError(t.dashboard.attention.couldNotRetryDrafts);
    } finally {
      setRemakingAll(false);
      setRemakeProgress({ done: 0, total: 0 });
    }
  }

  if (items === null) return null;
    const showDrafts = draftTotal > 0;
    const showScheduled = scheduledTotal > 0;
    const showFailed = failedTotal > 0;
    const showFlagged = flaggedTotal > 0;
    const showEdited = editedTotal > 0;
    const allClear = !showDrafts && !showScheduled && !showFailed && !showFlagged && !showEdited && items.length === 0;
    const draftTitle = t.dashboard.attention.draftsTitle(draftTotal);
    const scheduledTitle =
      t.dashboard.attention.scheduledTitle(scheduledTotal);
   const failedTitle =
     t.dashboard.attention.failedTitle(failedTotal);
   // Token-flavored failures genuinely need a Google re-consent; anything
   // else (API hiccups, transient errors) just needs a retry.
   const needsReconnect = failed.some((d) =>
     /refresh token|access token|invalid_grant|expired|auth|401|permission/i.test(d.error ?? "")
   );
    const flaggedTitle =
      t.dashboard.attention.flaggedTitle(flaggedTotal);
   const editedTitle =
     t.dashboard.attention.editedTitle(editedTotal);
   return (
      <section
      aria-label="Needs attention"
      data-tour="attention"
      className={`rounded-[12px] border bg-white shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:bg-[#1d1636] dark:shadow-none ${allClear ? "border-emerald-500/15 px-4 py-3" : "border-red-200 p-4"}`}
    >
      <div className={`${allClear ? "" : "mb-2 "}flex items-center gap-2`}>
        <span className={`h-2 w-2 rounded-full ${allClear ? "bg-emerald-500" : "bg-red-500"}`} aria-hidden />
        <h2 className="text-[13px] font-semibold tracking-tight text-ink dark:text-fog">{allClear ? t.dashboard.attention.allClear : t.dashboard.attention.needsAttention}</h2>
        {allClear && <span className="text-[12px] text-ink/65 dark:text-fog/65">{t.dashboard.attention.nothingUrgent}</span>}
      </div>
      {!allClear && (
        <ul className="divide-y divide-ink/[0.05] dark:divide-fog/[0.05]">
          {showDrafts && (
            <li>
              <button
                onClick={() => setDraftsOpen((o) => !o)}
                aria-expanded={draftsOpen}
                aria-controls="attention-drafts-body"
                className="group flex w-full items-center gap-3 rounded-[8px] px-2 py-2.5 text-start outline-none transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.02] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
              >
                <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-red-500" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold text-ink dark:text-fog">{draftTitle}</span>
                  <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">{t.dashboard.attention.checkAndPublish}</span>
                </span>
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className={`h-3.5 w-3.5 shrink-0 text-ink/65 dark:text-fog/65 transition group-hover:text-deep-violet dark:group-hover:text-violet-soft ${draftsOpen ? "rotate-180" : ""}`}>
                  <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
              {draftsOpen && (
                <div id="attention-drafts-body" className="space-y-2 px-2 pb-3 pt-1">
                  {draftError && (
                    <p className="rounded-[8px] bg-red-50 px-3 py-2 text-[11px] font-medium text-red-600">{draftError}</p>
                  )}
                   {drafts.map((d) => {
                     const busy = approvingId === d.id;
                     const locName = channelNames[d.channel_id] ?? "Location";
                     return (
                       <div key={d.id} className="rounded-[8px] border border-ink/[0.06] dark:border-fog/[0.06] bg-white dark:bg-[#1d1636] p-3">
                         <div className="flex items-center gap-1.5 text-[11px] text-ink/65 dark:text-fog/65">
                           <span aria-label={`${d.rating} out of 5 stars`} className="font-bold text-amber-600">{"★".repeat(Math.max(0, Math.min(5, d.rating)))}</span>
                           <span dir="auto" className="truncate font-semibold text-ink dark:text-fog">{d.reviewer_name ?? t.dashboard.attention.anonymous}</span>
                           <span className="rounded-[8px] bg-ink/[0.06] dark:bg-fog/[0.06] px-2 py-0.5 text-[10px] font-medium text-ink/65 dark:text-fog/65">{locName}</span>
                         </div>
                        {d.review_text && (
                          <p dir="auto" className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">“{d.review_text}”</p>
                        )}
                        <div className="mt-2 rounded-[8px] bg-deep-violet/[0.05] dark:bg-violet-soft/[0.05] p-2.5">
                          <p className="text-[9px] font-bold uppercase tracking-wide text-deep-violet/75 dark:text-violet-soft/60">
                            {t.dashboard.attention.aiDraftLabel}{(d.generation_attempt ?? 1) > 1 ? ` · ${t.dashboard.attention.tryN(d.generation_attempt ?? 1)}` : ""}
                          </p>
                          {editingDraftId === d.id ? (
                            <>
                              <textarea
                                dir="auto"
                                value={editingDraftText}
                                onChange={(e) => setEditingDraftText(e.target.value)}
                                rows={4}
                                maxLength={1000}
                                autoFocus
                                className="mt-1.5 min-h-[80px] w-full resize-y rounded-[8px] border border-deep-violet/25 dark:border-violet-soft/25 bg-white dark:bg-[#1d1636] px-2.5 py-2 text-[12px] leading-relaxed text-ink dark:text-fog outline-none focus:border-deep-violet/50 dark:focus:border-violet-soft/50"
                              />
                              <div className="mt-1.5 flex items-center justify-end gap-2">
                                <button
                                  onClick={() => setEditingDraftId(null)}
                                  disabled={savingDraftId !== null}
                                  className="rounded-[8px] px-2.5 py-1 text-[11px] font-semibold text-ink/65 dark:text-fog/65 hover:bg-ink/[0.04] dark:hover:bg-fog/[0.04] disabled:opacity-40"
                                >
                                  {t.dashboard.attention.cancel}
                                </button>
                                <button
                                  onClick={() => void saveDraftText(d)}
                                  disabled={!editingDraftText.trim() || savingDraftId !== null}
                                  className="rounded-[8px] bg-deep-violet px-3 py-1 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50"
                                >
                                  {savingDraftId === d.id ? t.dashboard.attention.saving : t.dashboard.attention.save}
                                </button>
                              </div>
                            </>
                          ) : (
                            <p dir="auto" className="mt-0.5 line-clamp-3 text-[12px] leading-relaxed text-ink/80 dark:text-fog/80">{d.reply_text}</p>
                          )}
                        </div>
                        <div className="mt-2 flex items-center justify-end gap-2">
                          {editingDraftId !== d.id && (
                            <button
                              onClick={() => { setEditingDraftId(d.id); setEditingDraftText(d.reply_text ?? ""); setDraftError(null); }}
                              disabled={enginingId !== null || approvingId !== null || approvingAll}
                              className="rounded-[8px] px-3 py-1.5 text-[11px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.08] dark:hover:bg-violet-soft/[0.08] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 disabled:opacity-50"
                            >
                              {t.dashboard.attention.edit}
                            </button>
                          )}
                          <button
                            onClick={() => void engineRedraft(d)}
                            disabled={enginingId !== null || approvingId !== null || approvingAll || editingDraftId !== null}
                            title="Re-run the full AI pipeline: analysis, strategies, databank tools, validation"
                            className="inline-flex items-center gap-1 rounded-[8px] bg-deep-violet/[0.08] dark:bg-violet-soft/[0.08] px-3 py-1.5 text-[11px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.15] dark:hover:bg-violet-soft/[0.15] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 disabled:opacity-50"
                          >
                            {enginingId === d.id ? (
                              <><span className="h-3 w-3 animate-spin rounded-full border-2 border-deep-violet/30 border-t-deep-violet dark:border-violet-soft/30 dark:border-t-violet-soft" /> t.dashboard.attention.engineRewrite</>
                            ) : (
                              <>
                                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3" aria-hidden>
                                  <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z" strokeLinecap="round" strokeLinejoin="round" />
                                </svg>
                                {t.dashboard.attention.didntLikeRewrite}
                              </>
                            )}
                          </button>
                          <button
                            onClick={() => void approveDraft(d.channel_id, d.id)}
                            disabled={approvingId !== null || approvingAll || enginingId !== null || editingDraftId !== null}
                            className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.98] disabled:opacity-50"
                          >
                            {busy ? t.dashboard.attention.publishing : t.dashboard.attention.approvePublish}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                  {draftTotal > drafts.length && (
                    <Link
                      href="/dashboard/analytics"
                      className="flex items-center justify-center gap-1 rounded-[8px] bg-deep-violet/[0.06] dark:bg-violet-soft/[0.06] px-3 py-2.5 text-[12px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.1] dark:hover:bg-violet-soft/[0.1] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                    >
                      t.dashboard.attention.seeAllAndApprove(draftTotal)
                      <span aria-hidden> →</span>
                    </Link>
                  )}
                  <div className="flex gap-2">
                    <button
                      onClick={() => void approveAll()}
                      disabled={approvingAll || approvingId !== null || enginingId !== null || draftTotal === 0 || editingDraftId !== null}
                      className="flex-1 rounded-[8px] bg-deep-violet px-3 py-2.5 text-[12px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.99] disabled:opacity-50"
                    >
                       {approvingAll
                         ? `t.dashboard.attention.publishingProgress(approveProgress.done, approveProgress.total)`
                         : t.dashboard.attention.approvePublishAll(draftTotal)}
                     </button>
<Link
                       href="/dashboard/reviews?tab=need_approval"
                       className="relative flex items-center justify-center gap-1 rounded-[8px] bg-deep-violet/[0.06] dark:bg-violet-soft/[0.06] px-3 py-2.5 text-[12px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.1] dark:hover:bg-violet-soft/[0.1] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                     >
                       {t.dashboard.attention.visitAllReviews}
                       <span aria-hidden> →</span>
                       {draftTotal > 0 && (
                         <span aria-hidden className="absolute -right-1 -top-1 flex h-3 w-3">
                           <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-500 opacity-60" />
                           <span className="relative inline-flex h-3 w-3 rounded-full bg-red-500 ring-2 ring-white dark:ring-[#1d1636]" />
                         </span>
                       )}
                     </Link>
                  </div>
                </div>
              )}
            </li>
          )}
          {showScheduled && (
            <li>
              <button
                onClick={() => setScheduledOpen((o) => !o)}
                aria-expanded={scheduledOpen}
                aria-controls="attention-scheduled-body"
                className="group flex w-full items-center gap-3 rounded-[8px] px-2 py-2.5 text-start outline-none transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.02] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
              >
                <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-sky-500" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold text-ink dark:text-fog">{scheduledTitle}</span>
                  <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">
                    {scheduled[0]
                      ? `${t.dashboard.attention.next}: ${scheduled[0].title} · ${fmtWhen(scheduled[0].at, locale, { today: t.dashboard.attention.todayWord, tomorrow: t.dashboard.attention.tomorrowWord })}`
                      : t.dashboard.attention.queuedToPublish}
                  </span>
                </span>
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className={`h-3.5 w-3.5 shrink-0 text-ink/65 dark:text-fog/65 transition group-hover:text-deep-violet dark:group-hover:text-violet-soft ${scheduledOpen ? "rotate-180" : ""}`}>
                  <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
              {scheduledOpen && (
                <div id="attention-scheduled-body" className="space-y-2 px-2 pb-3 pt-1">
                  {scheduled.map((s) => (
                    <div key={`${s.kind}-${s.id}`} className="rounded-[8px] border border-ink/[0.06] dark:border-fog/[0.06] bg-white dark:bg-[#1d1636] p-3">
                      <div className="flex items-center gap-2">
                        <span aria-hidden className="text-[13px]">{s.kind === "post" ? "📝" : "📸"}</span>
                        <span className="min-w-0 flex-1">
                          <span dir="auto" className="block truncate text-[12px] font-semibold text-ink dark:text-fog">{s.title}</span>
                          <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">{s.location} · {t.dashboard.attention.goesLive} {fmtWhen(s.at, locale, { today: t.dashboard.attention.todayWord, tomorrow: t.dashboard.attention.tomorrowWord })}</span>
                        </span>
                      </div>
                    </div>
                  ))}
                  <div className="flex gap-2">
                    {scheduled.some((s) => s.kind === "post") && (
                      <Link
                        href="/dashboard/posts-media"
                        className="flex flex-1 items-center justify-center gap-1 rounded-[8px] bg-deep-violet/[0.06] dark:bg-violet-soft/[0.06] px-3 py-2.5 text-[12px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.1] dark:hover:bg-violet-soft/[0.1] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                      >
                        {t.dashboard.attention.managePosts} <span aria-hidden> →</span>
                      </Link>
                    )}
                    {scheduled.some((s) => s.kind === "photo") && (
                      <Link
                        href="/dashboard/posts-media"
                        className="flex flex-1 items-center justify-center gap-1 rounded-[8px] bg-deep-violet/[0.06] dark:bg-violet-soft/[0.06] px-3 py-2.5 text-[12px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.1] dark:hover:bg-violet-soft/[0.1] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                      >
                        {t.dashboard.attention.manageMedia} <span aria-hidden> →</span>
                      </Link>
                    )}
                  </div>
                </div>
              )}
            </li>
          )}
          {showFailed && (
            <li>
              <button
                onClick={() => setFailedOpen((o) => !o)}
                aria-expanded={failedOpen}
                aria-controls="attention-failed-body"
                className="group flex w-full items-center gap-3 rounded-[8px] px-2 py-2.5 text-start outline-none transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.02] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
              >
                <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-red-500" aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold text-ink dark:text-fog">{failedTitle}</span>
                  <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">
                    {needsReconnect
                      ? t.dashboard.attention.googleAccessExpired
                      : t.dashboard.attention.publishingFailed}
                  </span>
                </span>
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className={`h-3.5 w-3.5 shrink-0 text-ink/65 dark:text-fog/65 transition group-hover:text-deep-violet dark:group-hover:text-violet-soft ${failedOpen ? "rotate-180" : ""}`}>
                  <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
              {failedOpen && (
                <div id="attention-failed-body" className="space-y-2 px-2 pb-3 pt-1">
                  {failedError && (
                    <p className="rounded-[8px] bg-red-50 px-3 py-2 text-[11px] font-medium text-red-600">{failedError}</p>
                  )}
                   {failed.map((d) => {
                     const busy = generatingId === d.id;
                     const locName = channelNames[d.channel_id] ?? "Location";
                     return (
                       <div key={d.id} className="rounded-[8px] border border-ink/[0.06] dark:border-fog/[0.06] bg-white dark:bg-[#1d1636] p-3">
                         <div className="flex items-center gap-1.5 text-[11px] text-ink/65 dark:text-fog/65">
                           <span aria-label={`${d.rating} out of 5 stars`} className="font-bold text-amber-600">{"★".repeat(Math.max(0, Math.min(5, d.rating)))}</span>
                           <span dir="auto" className="truncate font-semibold text-ink dark:text-fog">{d.reviewer_name ?? t.dashboard.attention.anonymous}</span>
                           <span className="rounded-[8px] bg-ink/[0.06] dark:bg-fog/[0.06] px-2 py-0.5 text-[10px] font-medium text-ink/65 dark:text-fog/65">{locName}</span>
                         </div>
                        {d.review_text && (
                          <p dir="auto" className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">“{d.review_text}”</p>
                        )}
                        <div className="mt-2 rounded-[8px] bg-ink/[0.03] dark:bg-fog/[0.03] p-2.5">
                          <p className="text-[9px] font-bold uppercase tracking-wide text-ink/65 dark:text-fog/65">
                            {t.dashboard.attention.failedDraftLabel}{(d.generation_attempt ?? 1) > 1 ? ` · ${t.dashboard.attention.tryN(d.generation_attempt ?? 1)}` : ""}
                          </p>
                          <p dir="auto" className="mt-0.5 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">{d.reply_text || "—"}</p>
                        </div>
                        {d.error && (
                          <p className="mt-1.5 rounded-[8px] bg-red-50 px-2.5 py-1.5 text-[11px] font-medium leading-relaxed text-red-600">
                            {d.error}
                          </p>
                        )}
                        <div className="mt-2 flex items-center justify-end">
                          <button
                            onClick={() => void remakeDraft(d)}
                            disabled={generatingId !== null || remakingAll}
                            className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.98] disabled:opacity-50"
                          >
                            {busy ? t.dashboard.attention.retrying : d.reply_text ? t.dashboard.attention.retryPublishing : t.dashboard.attention.retryAIDrafting}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                  <div className="flex gap-2">
                    <Link
                      href="/dashboard/outbox"
                      className="flex flex-1 items-center justify-center gap-1 rounded-[8px] bg-deep-violet px-3 py-2.5 text-[12px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                    >
                      {t.dashboard.attention.openOutbox}
                      <span aria-hidden> →</span>
                    </Link>
                    <Link
                      href="/dashboard/channels"
                      className="flex flex-1 items-center justify-center gap-1 rounded-[8px] bg-ink/[0.04] dark:bg-fog/[0.04] px-3 py-2.5 text-[12px] font-bold text-ink/60 dark:text-fog/60 outline-none transition hover:bg-ink/[0.07] dark:hover:bg-fog/[0.07] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
                    >
                      {needsReconnect ? t.dashboard.attention.reconnectGoogle : t.dashboard.attention.manageConnection}
                      <span aria-hidden> →</span>
                    </Link>
                  </div>
                  <button
                    onClick={() => void remakeAll()}
                    disabled={remakingAll || generatingId !== null || failedTotal === 0}
                    className="w-full rounded-[8px] bg-deep-violet px-3 py-2.5 text-[12px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.99] disabled:opacity-50"
                  >
                    {remakingAll
                      ? t.dashboard.attention.retryingProgress(remakeProgress.done, remakeProgress.total)
                      : t.dashboard.attention.retryAll(failedTotal)}
                  </button>
                </div>
              )}
             </li>
           )}
           {showEdited && (
             <li>
               <button
                 onClick={() => setEditedOpen((o) => !o)}
                 aria-expanded={editedOpen}
                 aria-controls="attention-edited-body"
                 className="group flex w-full items-center gap-3 rounded-[8px] px-2 py-2.5 text-start outline-none transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.02] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
               >
                 <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-deep-violet" aria-hidden />
                 <span className="min-w-0 flex-1">
                   <span className="block truncate text-[13px] font-semibold text-ink dark:text-fog">{editedTitle}</span>
                   <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">{t.dashboard.attention.seeWhatChanged}</span>
                 </span>
                 <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className={`h-3.5 w-3.5 shrink-0 text-ink/65 dark:text-fog/65 transition group-hover:text-deep-violet dark:group-hover:text-violet-soft ${editedOpen ? "rotate-180" : ""}`}>
                   <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
                 </svg>
               </button>
               {editedOpen && (
                 <div id="attention-edited-body" className="space-y-2 px-2 pb-3 pt-1">
                   {editedError && (
                     <p className="rounded-[8px] bg-red-50 px-3 py-2 text-[11px] font-medium text-red-600">{editedError}</p>
                   )}
                   {edited.map((d) => {
                     const locName = channelNames[d.channel_id] ?? "Location";
                     const draft = editedDrafts[d.review_id];
                     const busy = draft != null && editedApprovingId === draft.id;
                     return (
                       <div key={d.id} className="rounded-[8px] border border-ink/[0.06] dark:border-fog/[0.06] bg-white dark:bg-[#1d1636] p-3">
                         <div className="flex items-center gap-1.5 text-[11px] text-ink/65 dark:text-fog/65">
                           <span aria-label={`${d.rating} out of 5 stars`} className="font-bold text-amber-600">{"★".repeat(Math.max(0, Math.min(5, d.rating)))}</span>
                           {d.previous_rating != null && d.previous_rating !== d.rating && (
                             <span aria-label={`was ${d.previous_rating} stars`} className="text-[10px] font-medium text-ink/65 dark:text-fog/65 line-through">{d.previous_rating}★</span>
                           )}
                           <span dir="auto" className="truncate font-semibold text-ink dark:text-fog">{d.reviewer_name ?? t.dashboard.attention.anonymous}</span>
                           <span className="rounded-[8px] bg-ink/[0.06] dark:bg-fog/[0.06] px-2 py-0.5 text-[10px] font-medium text-ink/65 dark:text-fog/65">{locName}</span>
                         </div>
                         {d.review_text && (
                           <p dir="auto" className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">“{d.review_text}”</p>
                         )}
                         {draft ? (
                           <div className="mt-2 rounded-[8px] bg-deep-violet/[0.05] dark:bg-violet-soft/[0.05] p-2.5">
                             <p className="text-[9px] font-bold uppercase tracking-wide text-deep-violet/75 dark:text-violet-soft/60">
                               {t.dashboard.attention.aiDraftRefreshed}{(draft.generation_attempt ?? 1) > 1 ? ` · ${t.dashboard.attention.tryN(draft.generation_attempt ?? 1)}` : ""}
                             </p>
                             <p dir="auto" className="mt-0.5 line-clamp-3 text-[12px] leading-relaxed text-ink/80 dark:text-fog/80">{draft.reply_text}</p>
                             <div className="mt-2 flex items-center justify-end gap-2">
                               <button
                                 onClick={() => void rewriteEditedDraft(draft)}
                                 disabled={editedRewritingId !== null || busy}
                                 title={t.dashboard.attention.rerunPipelineTitle}
                                 className="inline-flex items-center gap-1 rounded-[8px] bg-deep-violet/[0.08] dark:bg-violet-soft/[0.08] px-3 py-1.5 text-[11px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.15] dark:hover:bg-violet-soft/[0.15] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 disabled:opacity-50"
                               >
                                 {editedRewritingId === draft.id ? t.dashboard.attention.rewriting : t.dashboard.attention.rewrite}
                               </button>
                               <button
                                 onClick={() => void approveEditedDraft(draft, d.review_id)}
                                 disabled={busy || editedApprovingId !== null}
                                 className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.98] disabled:opacity-50"
                               >
                                 {busy ? t.dashboard.attention.publishing : t.dashboard.attention.approvePublish}
                               </button>
                             </div>
                           </div>
                         ) : (
                           <div className="mt-2 flex items-center justify-between gap-2 rounded-[8px] bg-ink/[0.03] dark:bg-fog/[0.03] px-3 py-2.5">
                             <p className="text-[11px] leading-4 text-ink/65 dark:text-fog/65">{t.dashboard.attention.noAiDraftYet}</p>
                             <button
                               onClick={() => void generateEditedDraft(d)}
                               disabled={editedGeneratingId === d.id}
                               className="shrink-0 rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40 active:scale-[0.98] disabled:opacity-50"
                             >
                               {editedGeneratingId === d.id ? (
                                 <><span className="me-1 inline-block h-3 w-3 animate-spin rounded-full border-2 border-white/30 border-t-white align-[-2px]" /> {t.dashboard.attention.draftingShort}</>
                               ) : (
                                 t.dashboard.attention.generateDraftNow
                               )}
                             </button>
                           </div>
                         )}
                         <div className="mt-2 flex items-center justify-between">
                           <span className="text-[10px] font-bold uppercase tracking-wide text-deep-violet/75 dark:text-violet-soft/60">{t.dashboard.attention.editedAfterSync}</span>
                           <Link href="/dashboard/reviews?tab=edited" className="text-[11px] font-bold text-deep-violet dark:text-violet-soft underline underline-offset-2 hover:text-deep-violet/80 dark:hover:text-violet-soft/80">{t.dashboard.attention.seeWhatChangedArrow}</Link>
                         </div>
                       </div>
                     );
                   })}
                   <Link href="/dashboard/reviews?tab=edited" className="flex items-center justify-center gap-1 rounded-[8px] bg-deep-violet/[0.06] dark:bg-violet-soft/[0.06] px-3 py-2.5 text-[12px] font-bold text-deep-violet dark:text-violet-soft outline-none transition hover:bg-deep-violet/[0.1] dark:hover:bg-violet-soft/[0.1] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40">
                     {t.dashboard.attention.reviewAndRespondAll(editedTotal)}
                   </Link>
                 </div>
               )}
             </li>
           )}
           {showFlagged && (
             <li>
               <button
                 onClick={() => setFlaggedOpen((o) => !o)}
                 aria-expanded={flaggedOpen}
                 aria-controls="attention-flagged-body"
                 className="group flex w-full items-center gap-3 rounded-[8px] px-2 py-2.5 text-start outline-none transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.02] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40"
               >
                 <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" aria-hidden />
                 <span className="min-w-0 flex-1">
                   <span className="block truncate text-[13px] font-semibold text-ink dark:text-fog">{flaggedTitle}</span>
                   <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">{t.dashboard.attention.markedUnavailable}</span>
                 </span>
                 <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className={`h-3.5 w-3.5 shrink-0 text-ink/65 dark:text-fog/65 transition group-hover:text-deep-violet dark:group-hover:text-violet-soft ${flaggedOpen ? "rotate-180" : ""}`}>
                   <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
                 </svg>
               </button>
               {flaggedOpen && (
                 <div id="attention-flagged-body" className="space-y-2 px-2 pb-3 pt-1">
                   {flagged.map((d) => {
                     const locName = channelNames[d.channel_id] ?? "Location";
                     return (
                       <div key={d.review_id} className="rounded-[8px] border border-ink/[0.06] dark:border-fog/[0.06] bg-white dark:bg-[#1d1636] p-3">
                         <div className="flex items-center gap-1.5 text-[11px] text-ink/65 dark:text-fog/65">
                           <span aria-label={`${d.rating} out of 5 stars`} className="font-bold text-amber-600">{"★".repeat(Math.max(0, Math.min(5, d.rating)))}</span>
                           <span dir="auto" className="truncate font-semibold text-ink dark:text-fog">{d.reviewer_name ?? t.dashboard.attention.anonymous}</span>
                           <span className="rounded-[8px] bg-ink/[0.06] dark:bg-fog/[0.06] px-2 py-0.5 text-[10px] font-medium text-ink/65 dark:text-fog/65">{locName}</span>
                         </div>
                         {d.review_text && (
                           <p dir="auto" className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-ink/60 dark:text-fog/60">&quot;{d.review_text}&quot;</p>
                         )}
                         <div className="mt-2 flex items-center justify-between">
                           <span className="text-[10px] font-bold uppercase tracking-wide text-amber-600/60">{t.dashboard.attention.unavailableOnGoogle}</span>
                           <Link href="/dashboard/reviews?tab=flagged" className="text-[11px] font-bold text-deep-violet dark:text-violet-soft underline underline-offset-2 hover:text-deep-violet/80 dark:hover:text-violet-soft/80">{t.dashboard.attention.viewAllFlagged} →</Link>
                         </div>
                       </div>
                     );
                   })}
                   <Link href="/dashboard/reviews?tab=flagged" className="flex items-center justify-center gap-1 rounded-[8px] bg-ink/[0.04] dark:bg-fog/[0.04] px-3 py-2.5 text-[12px] font-bold text-ink/60 dark:text-fog/60 outline-none transition hover:bg-ink/[0.07] dark:hover:bg-fog/[0.07] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40">
                     {t.dashboard.attention.seeAllFlagged(flaggedTotal)} <span aria-hidden> →</span>
                   </Link>
                 </div>
               )}
             </li>
           )}
           {items.map((item) => (
            <li key={item.title}>
              <Link href={item.href} className="group flex items-center gap-3 rounded-[8px] px-2 py-2.5 outline-none transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.02] focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:focus-visible:ring-violet-soft/40">
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${item.severity === "high" ? "bg-red-500" : "bg-amber-500"}`} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span dir="auto" className="block truncate text-[13px] font-semibold text-ink dark:text-fog">{item.title}</span>
                  <span className="block truncate text-[11px] text-ink/65 dark:text-fog/65">{item.detail}</span>
                </span>
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className="h-3.5 w-3.5 shrink-0 text-ink/65 dark:text-fog/65 transition group-hover:translate-x-0.5 group-hover:text-deep-violet dark:group-hover:text-violet-soft">
                  <path d="M6 4l4 4-4 4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </Link>
            </li>
          ))}
        </ul>
      )}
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

type TodayTab = "needsDecision" | "branchPulse";

export default function DashboardPage() {
  const { user } = useAuth();
  const { dir, t, locale } = useI18n();
  const [todayTab, setTodayTab] = useState<TodayTab>("needsDecision");
  const done = useSyncExternalStore(subscribeChecklist, readChecklist, getServerChecklist);

  useEffect(() => {
    try {
      const raw = new URLSearchParams(window.location.search).get("tab");
      if (raw === "branchPulse" || raw === "branch-pulse") setTodayTab("branchPulse");
      else if (raw === "needsDecision" || raw === "needs-decision") setTodayTab("needsDecision");
    } catch {
      /* SSR / malformed query */
    }
  }, []);

  const selectTodayTab = (next: TodayTab) => {
    setTodayTab(next);
    try {
      const url = new URL(window.location.href);
      if (next === "needsDecision") url.searchParams.delete("tab");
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

      {/* Today: two tabs — decisions first, branch health second. */}
      <div
        role="tablist"
        aria-label={t.ia.sections.today}
        className="flex w-full gap-1 overflow-x-auto rounded-[8px] bg-ink/[0.04] p-1 dark:bg-fog/[0.06] sm:w-auto sm:self-start"
      >
        {(
          [
            { key: "needsDecision", label: t.ia.tabs.needsDecision },
            { key: "branchPulse", label: t.ia.tabs.branchPulse },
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
          <TodayDecisionLinks />
          <AttentionQueue />
          <ReviewTicketsCard />
        </>
      )}

    </div>
  );
}
