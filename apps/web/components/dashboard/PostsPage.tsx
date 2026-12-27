"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Image from "next/image";
import Link from "next/link";
import { apiFetch } from "@/lib/api-rag";
import LogoLoader from "@/components/LogoLoader";
import LocationMultiSelect from "@/components/LocationMultiSelect";
import { formatMetricCount } from "./PostsMediaFeed";
import { useLocationGroups } from "@/lib/location-groups";

// ── Future backend contract for scheduled deletion (UI-first: the UI
// speaks it today; the backend ignores unknown fields until it lands).
//   POST /api/v1/posts             accepts `delete_at: <ISO>|null`
//   PUT  /api/v1/posts/{id}        accepts `delete_at: <ISO>` to schedule,
//                                  `delete_at: null` to cancel
//   GET  /api/v1/posts[/{id}]      echoes `delete_at: <ISO>|null`
//   worker                         deletes rows whose delete_at has passed
// Until GET echoes it, this page keeps a session overlay (deleteOverlay)
// so a just-saved schedule stays visible across refreshes.

type PostStatus = "LIVE" | "SCHEDULED" | "ARCHIVED" | "DRAFT" | "FAILED";
type PostTab = "all" | "scheduled" | "archived";
type View = { kind: "list" } | { kind: "create" } | { kind: "detail"; id: string; editing: boolean };

export interface PostItem {
  id: string;
  title: string;
  locationId: string;
  locationName: string;
  businessName: string;
  description: string;
  tags: string[];
  keywords: string[];
  images: string[];
  status: PostStatus;
  createdAt: string;
  scheduledAt?: string;
  // Auto-deletion time (ISO). Absent = no scheduled deletion.
  deleteAt?: string;
  // Why the last publish attempt failed (backend stores it on failure).
  error?: string;
  // Google post type + type-specific fields (absent = update defaults).
  post_type?: string;
  start_date?: string;
  end_date?: string;
  coupon_code?: string;
  terms_conditions?: string;
  cta_type?: string | null;
  cta_url?: string | null;
  // Google per-post performance (reportInsights). null = never synced —
  // the backend needs a native Google connection; chips render only for
  // synced live posts.
  views?: number | null;
  clicks?: number | null;
}

interface LocationOption {
  id: string;
  name: string;
}

const BACKEND_STATUS: Record<string, PostStatus> = {
  published: "LIVE",
  scheduled: "SCHEDULED",
  archived: "ARCHIVED",
  draft: "DRAFT",
  failed: "FAILED",
};

export interface PostsPageProps {
  /** Start on this location when connected (feed passes its selection). */
  initialLocationId?: string | null;
  /** Open the composer on mount (unified page's "Create post"). */
  autoCreate?: boolean;
  /** Open this post's detail on mount (feed card click). */
  focusId?: string | null;
  /** When embedded in the unified page, back/cancel/success return there. */
  onExit?: () => void;
}

export default function PostsPage(props: PostsPageProps) {
  return (
    <Suspense>
      <PostsInner {...props} />
    </Suspense>
  );
}

function PostsInner({ initialLocationId, autoCreate, focusId, onExit }: PostsPageProps) {
  const { groups } = useLocationGroups();
  const queryClient = useQueryClient();
  const [loading, setLoading] = useState(true);
  const [locations, setLocations] = useState<LocationOption[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [posts, setPosts] = useState<PostItem[]>([]);
  const [tab, setTab] = useState<PostTab>("all");
  const [view, setView] = useState<View>({ kind: "list" });
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const [title, setTitle] = useState("");
  const [postLocationId, setPostLocationId] = useState("");
  // Create-mode only: every checked location gets its own copy of the post
  // (one POST per branch — works against today's single-listing endpoint;
  // a native bulk endpoint can replace the fan-out later). Always visible,
  // even with a single branch.
  const [selectedLocIds, setSelectedLocIds] = useState<string[]>([]);
  const [businessName, setBusinessName] = useState("");
  // Google post type. Drives which fields Google accepts: updates take
  // text+images+button; offers add coupon/redeem/terms/end; events need a
  // title plus start/end date & time.
  const [postType, setPostType] = useState<"update" | "offer" | "event">("update");
  const [description, setDescription] = useState("");
  const [eventStart, setEventStart] = useState("");
  const [eventEnd, setEventEnd] = useState("");
  const [coupon, setCoupon] = useState("");
  const [terms, setTerms] = useState("");
  const [ctaType, setCtaType] = useState("");
  const [ctaUrl, setCtaUrl] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState("");
  const [keywords, setKeywords] = useState<string[]>([]);
  const [keywordInput, setKeywordInput] = useState("");
  const [images, setImages] = useState<string[]>([]);
  const [imageUrlInput, setImageUrlInput] = useState("");
  const [scheduleEnabled, setScheduleEnabled] = useState(false);
  const [scheduledAt, setScheduledAt] = useState("");
  const [deleteEnabled, setDeleteEnabled] = useState(false);
  const [deleteAt, setDeleteAt] = useState("");
  // Session overlay for scheduled deletion until the backend echoes
  // delete_at (see contract note at top). Key present = overlay wins:
  // ISO string = pending schedule, null = pending cancel.
  const [deleteOverlay, setDeleteOverlay] = useState<Record<string, string | null>>({});
  const [submitting, setSubmitting] = useState(false);
  const [aiDrafting, setAiDrafting] = useState(false);
  const [tagFilter, setTagFilter] = useState<string | null>(null);

  const handleAiDraft = async () => {
    if (!title.trim()) {
      showBannerTimed("err", "Add a title first — the AI writes from it.");
      return;
    }
    setAiDrafting(true);
    try {
      const r = await apiFetch("/api/v1/posts/ai-draft", {
        method: "POST",
        body: JSON.stringify({
          title: title.trim(),
          post_type: postType,
          business_name: businessName.trim() || undefined,
        }),
      });
      if (typeof r.description === "string" && r.description) setDescription(r.description);
      if (Array.isArray(r.tags) && r.tags.length > 0) {
        setTags((prev) => [...prev, ...r.tags.filter((t: unknown) => typeof t === "string" && !(prev as string[]).includes(t as string))].slice(0, 20));
      }
      if (Array.isArray(r.keywords) && r.keywords.length > 0) {
        setKeywords((prev) => [...prev, ...r.keywords.filter((k: unknown) => typeof k === "string" && !(prev as string[]).includes(k as string))].slice(0, 20));
      }
      showBannerTimed("ok", "AI draft ready — edit anything you like.");
    } catch (e) {
      // Backend sends {"detail": "..."} — show the message, never raw JSON.
      let msg = "AI drafting failed. Try again.";
      if (e instanceof Error) {
        try {
          const parsed = JSON.parse(e.message) as { detail?: unknown };
          if (typeof parsed.detail === "string" && parsed.detail.trim()) {
            msg = parsed.detail.slice(0, 200);
          }
        } catch {
          if (e.message.trim()) msg = e.message.slice(0, 200);
        }
      }
      showBannerTimed("err", msg);
    } finally {
      setAiDrafting(false);
    }
  };

  const locationsQuery = useQuery({
    queryKey: ["posts", "locations", initialLocationId],
    queryFn: async () => {
      // Feed selection wins when the branch is reachable; else first connected.
      const preferredId = (locs: LocationOption[]) =>
        initialLocationId && locs.some((l) => l.id === initialLocationId)
          ? initialLocationId
          : locs[0]?.id ?? null;
      // Native Google channels are the single source of locations now.
      const data = await apiFetch("/api/v1/channels?limit=100");
      const googleChannels = (data.channels ?? [])
        .filter((channel: { platform: string }) => channel.platform === "google_reviews")
        .map((channel: {
          id: string;
          display_name: string | null;
          listing_id?: string | null;
        }) => ({
          // Publishing resolves the Google location by listing/location id,
          // not by the local channel row id.
          id: channel.listing_id ?? channel.id,
          name: channel.display_name ?? "Google location",
        }));
      return { locations: googleChannels, selectedId: preferredId(googleChannels) };
    },
    staleTime: 5 * 60 * 1000,
  });

  useEffect(() => {
    const d = locationsQuery.data;
    if (!d) return;
    setLocations(d.locations);
    if (selectedId === null) setSelectedId(d.selectedId);
    setLoading(false);
  }, [locationsQuery.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadPosts = async (overlay?: Record<string, string | null>) => {
    const q = selectedId ? `?listing_id=${encodeURIComponent(selectedId)}` : "";
    const data = await apiFetch(`/api/v1/posts/${q}`);
    return normalizePosts(data, overlay ?? deleteOverlay);
  };

  const postsQuery = useQuery({
    queryKey: ["posts", "list", selectedId],
    queryFn: async () => {
      const items = await loadPosts();
      return items;
    },
    enabled: !!selectedId,
    staleTime: 30 * 1000,
  });

  useEffect(() => {
    const items = postsQuery.data;
    if (items) setPosts(items);
  }, [postsQuery.data]);



  // Fresh Google numbers for live posts (throttled in syncPostMetricsThrottled).
  useEffect(() => {
    if (view.kind !== "list" || !selectedId) return;
    if (!posts.some((p) => p.status === "LIVE")) return;
    let cancelled = false;
    (async () => {
      const fresh = await syncPostMetricsThrottled(selectedId);
      if (!cancelled && fresh) {
        queryClient.setQueryData(["posts", "list", selectedId], (prev: PostItem[] | undefined) =>
          prev ? mergePostMetrics(prev, fresh) : prev,
        );
      }
    })();
    return () => { cancelled = true; };
  }, [view.kind, selectedId, posts]);

  const counts = useMemo(() => ({
    all: posts.filter((p) => p.status === "LIVE").length,
    scheduled: posts.filter((p) => p.status === "SCHEDULED").length,
    archived: posts.filter((p) => p.status === "ARCHIVED").length,
  }), [posts]);

  const filtered = posts.filter((p) => {
    if (tagFilter && !p.tags.includes(tagFilter)) return false;
    if (tab === "scheduled") return p.status === "SCHEDULED";
    if (tab === "archived") return p.status === "ARCHIVED";
    return p.status === "LIVE" || p.status === "FAILED" || p.status === "DRAFT";
  });

  const activePost = view.kind === "detail" ? posts.find((p) => p.id === view.id) ?? null : null;

  const resetForm = (locId?: string) => {
    setTitle("");
    const first = locId ?? selectedId ?? locations[0]?.id ?? "";
    setPostLocationId(first);
    setSelectedLocIds(first ? [first] : []);
    setBusinessName("Sayvors");
    setPostType("update");
    setDescription("");
    setEventStart("");
    setEventEnd("");
    setCoupon("");
    setTerms("");
    setCtaType("");
    setCtaUrl("");
    setTags([]);
    setTagInput("");
    setKeywords([]);
    setKeywordInput("");
    setImages([]);
    setImageUrlInput("");
    setScheduleEnabled(false);
    setScheduledAt("");
    setDeleteEnabled(false);
    setDeleteAt("");
  };

  const openCreate = () => {
    resetForm();
    setView({ kind: "create" });
  };

  const toggleCreateLoc = (id: string) => {
    setSelectedLocIds((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]);
  };

  const selectAllCreateLocs = () => {
    setSelectedLocIds((prev) => prev.length === locations.length && locations.length > 0 ? [] : locations.map((l) => l.id));
  };

  /* Ticking a group in the picker adds its members to the current selection
     rather than replacing it, so a group plus one extra branch still works. */
  const selectGroupCreateLocs = (memberIds: string[]) => {
    setSelectedLocIds((prev) => {
      const allOn = memberIds.every((id) => prev.includes(id));
      return allOn
        ? prev.filter((id) => !memberIds.includes(id))
        : [...new Set([...prev, ...memberIds])];
    });
  };

  /* Posts key locations on listing_id, same as groups do, so a group only
     needs its members intersected with the connected locations. */
  const pickerGroups = groups
    .map((g) => ({ id: g.id, name: g.name, memberIds: g.listing_ids.filter((id) => locations.some((l) => l.id === id)) }))
    .filter((g) => g.memberIds.length > 0);

  const openDetail = (id: string, editing = false) => {
    const p = posts.find((x) => x.id === id);
    if (!p) return;
    setTitle(p.title);
    setPostLocationId(p.locationId);
    setSelectedLocIds(p.locationId ? [p.locationId] : []);
    setBusinessName(p.businessName);
    setPostType(p.post_type === "offer" || p.post_type === "event" ? p.post_type : "update");
    setDescription(p.description);
    setEventStart((p.start_date ?? "").slice(0, 16));
    setEventEnd((p.end_date ?? "").slice(0, 16));
    setCoupon(p.coupon_code ?? "");
    setTerms(p.terms_conditions ?? "");
    setCtaType(p.cta_type ?? "");
    setCtaUrl(p.cta_url ?? "");
    setTags(p.tags);
    setKeywords(p.keywords);
    setImages(p.images);
    setScheduleEnabled(p.status === "SCHEDULED");
    setScheduledAt((p.scheduledAt ?? "").slice(0, 16));
    setDeleteEnabled(!!p.deleteAt);
    setDeleteAt((p.deleteAt ?? "").slice(0, 16));
    setView({ kind: "detail", id, editing });
  };

  const backToList = () => setView({ kind: "list" });

  const addChip = (value: string, list: string[], setList: (v: string[]) => void) => {
    const v = value.trim().toLowerCase();
    if (v && !list.includes(v)) setList([...list, v]);
  };

  const handleFiles = async (files: FileList | null) => {
    if (!files) return;
    const remaining = Math.max(0, 5 - images.length);
    const selected = Array.from(files).slice(0, remaining);
    if (!selected.length) return;
    setSubmitting(true);
    try {
      const uploaded: string[] = [];
      for (const file of selected) {
        const form = new FormData();
        form.append("file", file);
        const result = await apiFetch("/api/v1/storage/upload", {
          method: "POST",
          body: form,
        });
        if (typeof result?.url !== "string" || !result.url.startsWith("https://")) {
          throw new Error("This server stores uploads on local HTTP storage. Add a publicly hosted HTTPS image URL below instead; Google must be able to fetch it.");
        }
        uploaded.push(result.url);
      }
      setImages((prev) => [...prev, ...uploaded].slice(0, 5));
      showBannerTimed("ok", `${uploaded.length} media file(s) uploaded and ready for your post.`);
    } catch (e) {
      showBannerTimed("err", e instanceof Error ? e.message.slice(0, 180) : "Media upload failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const addHostedImageUrl = () => {
    const value = imageUrlInput.trim();
    if (!value) return;
    let parsed: URL;
    try {
      parsed = new URL(value);
    } catch {
      showBannerTimed("err", "Enter a valid public image URL.");
      return;
    }
    if (parsed.protocol !== "https:") {
      showBannerTimed("err", "Use an HTTPS image URL that Google can access publicly.");
      return;
    }
    if (images.includes(value)) {
      showBannerTimed("err", "That image URL is already attached.");
      return;
    }
    if (images.length >= 5) {
      showBannerTimed("err", "A post can include up to 5 images.");
      return;
    }
    setImages((prev) => [...prev, value]);
    setImageUrlInput("");
  };

  // Scheduled deletion must be in the future — and after the scheduled
  // publish time when both are set.
  const deleteErr = (() => {
    if (!deleteEnabled) return null;
    if (!deleteAt) return "Pick a deletion date and time.";
    const t = new Date(deleteAt).getTime();
    if (Number.isNaN(t)) return "Pick a valid date and time.";
    if (t <= Date.now()) return "Deletion must be in the future.";
    if (scheduleEnabled && scheduledAt) {
      const s = new Date(scheduledAt).getTime();
      if (!Number.isNaN(s) && t <= s) return "Deletion must be after the scheduled publish time.";
    }
    return null;
  })();

  const targetIds = view.kind === "create"
    ? selectedLocIds.filter(Boolean)
    : [postLocationId];
  // Per-type rules mirror Google: both events and offers need a complete,
  // chronological start/end interval.
  const typeErr = (() => {
    if (postType !== "event" && postType !== "offer") return null;
    const noun = postType === "offer" ? "Offers" : "Events";
    if (!eventStart) return `${noun} need a start date and time.`;
    if (!eventEnd) return `${noun} need an end date and time.`;
    const s = new Date(eventStart).getTime();
    const e = new Date(eventEnd).getTime();
    if (Number.isNaN(s) || Number.isNaN(e)) return `Pick valid ${postType} dates.`;
    if (e <= s) return `${noun} end must be after the start.`;
    return null;
  })();
  const valid = title.trim() && businessName.trim() && description.trim() && targetIds.length > 0 && targetIds.every(Boolean) && (!scheduleEnabled || scheduledAt) && !deleteErr && !typeErr;

  const showBannerTimed = (kind: "ok" | "err", text: string) => {
    setBanner({ kind, text });
    setTimeout(() => setBanner(null), 4000);
  };

  const refreshPosts = async (overlay?: Record<string, string | null>) => {
    await queryClient.invalidateQueries({ queryKey: ["posts", "list", selectedId] });
  };

  const handleCreate = async () => {
    if (!valid) return;
    setSubmitting(true);
    try {
      const ids = selectedLocIds.filter(Boolean);
      const list = ids.length > 0 ? ids : [postLocationId].filter(Boolean);
      const deleteIso = deleteEnabled && deleteAt ? new Date(deleteAt).toISOString() : null;
      const scheduleIso = scheduleEnabled && scheduledAt ? new Date(scheduledAt).toISOString() : null;
      let ok = 0;
      let failed = 0;
      let firstErr = "";
      let skipped = 0;
      let nextOverlay = deleteOverlay;
      for (const lid of list) {
        try {
          const res = await apiFetch("/api/v1/posts", {
            method: "POST",
            body: JSON.stringify({
              listing_id: lid,
              location_name: locations.find((l) => l.id === lid)?.name ?? "",
              business_name: businessName.trim(),
              title: title.trim(),
              post_type: postType,
              description: description.trim(),
              start_date: (postType === "event" || postType === "offer") && eventStart ? new Date(eventStart).toISOString() : null,
              end_date: (postType === "event" || postType === "offer") && eventEnd ? new Date(eventEnd).toISOString() : null,
              coupon_code: postType === "offer" && coupon.trim() ? coupon.trim() : null,
              terms_conditions: postType === "offer" && terms.trim() ? terms.trim() : null,
              cta_type: ctaType || null,
              cta_url: ctaUrl.trim() || null,
              tags,
              keywords,
              image_urls: images,
              action: scheduleEnabled ? "schedule" : "publish",
              scheduled_on: scheduleIso,
              // Future contract (ignored by the backend until scheduled
              // deletion lands — see note at top).
              delete_at: deleteIso,
            }),
          });
          ok += 1;
          skipped = Math.max(skipped, res?.images_skipped ?? 0);
          const newId = res?.post?.id ?? res?.id;
          if (deleteIso && newId) {
            nextOverlay = { ...nextOverlay, [String(newId)]: deleteIso };
          }
        } catch (e) {
          failed += 1;
          if (!firstErr) firstErr = e instanceof Error ? e.message.slice(0, 160) : "Request failed.";
        }
      }
      if (nextOverlay !== deleteOverlay) setDeleteOverlay(nextOverlay);
      await refreshPosts(nextOverlay);
      if (onExit) onExit();
      else setView({ kind: "list" });
      if (list.length > 1) {
        showBannerTimed(failed === 0 ? "ok" : "err",
          failed === 0
            ? `${scheduleEnabled ? "Scheduled" : "Published"} in all ${list.length} locations.`
            : `Done in ${ok} of ${list.length} locations, ${failed} failed — ${firstErr}`);
      } else {
        showBannerTimed("ok", scheduleEnabled
          ? "Post scheduled — our worker will publish it to Google at that time."
          : `Published to Google.${skipped ? ` ${skipped} local image(s) not sent — attach hosted URLs to include images.` : ""}`);
      }
    } catch (e) {
      showBannerTimed("err", e instanceof Error ? e.message.slice(0, 200) : "Could not save post.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleUpdate = async () => {
    if (view.kind !== "detail" || !valid) return;
    setSubmitting(true);
    try {
      const body: Record<string, unknown> = {
        location_name: locations.find((l) => l.id === postLocationId)?.name ?? "",
        business_name: businessName.trim(),
        title: title.trim(),
        post_type: postType,
        description: description.trim(),
        start_date: (postType === "event" || postType === "offer") && eventStart ? new Date(eventStart).toISOString() : null,
        end_date: (postType === "event" || postType === "offer") && eventEnd ? new Date(eventEnd).toISOString() : null,
        coupon_code: postType === "offer" && coupon.trim() ? coupon.trim() : null,
        terms_conditions: postType === "offer" && terms.trim() ? terms.trim() : null,
        cta_type: ctaType || null,
        cta_url: ctaUrl.trim() || null,
        tags,
        keywords,
        image_urls: images,
      };
      if (scheduleEnabled) {
        body.status = "scheduled";
        body.scheduled_on = scheduledAt ? new Date(scheduledAt).toISOString() : null;
      } else if (activePost?.status === "SCHEDULED" || activePost?.status === "DRAFT") {
        body.status = "draft";
        body.scheduled_on = null;
      }
      // Future contract: schedule / cancel auto-deletion (ignored by the
      // backend until scheduled deletion lands — see note at top).
      if (deleteEnabled && deleteAt) {
        body.delete_at = new Date(deleteAt).toISOString();
      } else if (activePost?.deleteAt) {
        body.delete_at = null;
      }
      await apiFetch(`/api/v1/posts/${view.id}`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      let nextOverlay = deleteOverlay;
      if (deleteEnabled && deleteAt) {
        nextOverlay = { ...deleteOverlay, [view.id]: new Date(deleteAt).toISOString() };
        setDeleteOverlay(nextOverlay);
      } else if (activePost?.deleteAt) {
        nextOverlay = { ...deleteOverlay, [view.id]: null };
        setDeleteOverlay(nextOverlay);
      }
      await refreshPosts(nextOverlay);
      setView({ kind: "detail", id: view.id, editing: false });
      showBannerTimed("ok", "Post updated.");
    } catch (e) {
      showBannerTimed("err", e instanceof Error ? e.message.slice(0, 200) : "Could not update post.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (!confirm("Delete this post permanently? Published copies on Google stay.")) return;
    try {
      await apiFetch(`/api/v1/posts/${id}`, { method: "DELETE" });
      setDeleteOverlay((prev) => {
        if (!(id in prev)) return prev;
        const next = { ...prev };
        delete next[id];
        return next;
      });
      void queryClient.invalidateQueries({ queryKey: ["posts", "list", selectedId] });
      showBannerTimed("ok", "Post deleted.");
    } catch {
      showBannerTimed("err", "Could not delete post.");
    }
    if (onExit) onExit();
    else setView({ kind: "list" });
  };

  const handleCancelDeletion = async (id: string) => {
    try {
      await apiFetch(`/api/v1/posts/${id}`, {
        method: "PUT",
        body: JSON.stringify({ delete_at: null }),
      });
      const nextOverlay = { ...deleteOverlay, [id]: null };
      setDeleteOverlay(nextOverlay);
      await refreshPosts(nextOverlay);
      showBannerTimed("ok", "Scheduled deletion cancelled.");
    } catch (e) {
      showBannerTimed("err", e instanceof Error ? e.message.slice(0, 200) : "Could not cancel scheduled deletion.");
    }
  };

  const handleArchive = async (id: string) => {
    try {
      await apiFetch(`/api/v1/posts/${id}`, {
        method: "PUT",
        body: JSON.stringify({ status: "archived" }),
      });
      await refreshPosts();
      showBannerTimed("ok", "Post archived.");
    } catch {
      showBannerTimed("err", "Could not archive post.");
    }
    if (onExit) onExit();
    else setView({ kind: "list" });
  };

  const handleRestore = async (id: string) => {
    try {
      await apiFetch(`/api/v1/posts/${id}`, {
        method: "PUT",
        body: JSON.stringify({ status: "published" }),
      });
      await refreshPosts();
      showBannerTimed("ok", "Post restored (already live on Google — not re-published).");
      setView({ kind: "detail", id, editing: false });
    } catch {
      showBannerTimed("err", "Could not restore post.");
    }
  };

  const handlePublishNow = async (id: string) => {
    try {
      const res = await apiFetch(`/api/v1/posts/${id}/publish`, { method: "POST" });
      await refreshPosts();
      const skipped = res?.images_skipped ?? 0;
      showBannerTimed("ok", `Published to Google.${skipped ? ` ${skipped} local image(s) not sent.` : ""}`);
    } catch (e) {
      showBannerTimed("err", e instanceof Error ? e.message.slice(0, 200) : "Publish failed.");
      await refreshPosts();
    }
  };

  // Embedded in the unified page: jump straight into the requested view once
  // data is ready (create composer / a card's detail). Applied once per mount.
  const createApplied = useRef(false);
  useEffect(() => {
    if (!autoCreate || createApplied.current || loading || locations.length === 0) return;
    createApplied.current = true;
    openCreate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoCreate, loading, locations.length]);

  const focusApplied = useRef(false);
  useEffect(() => {
    if (!focusId || focusApplied.current) return;
    if (!posts.some((p) => p.id === focusId)) return;
    focusApplied.current = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- opening the requested post on mount
    openDetail(focusId, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusId, posts]);

  if (loading) return <div className="flex h-full items-center justify-center"><LogoLoader size={32} /></div>;

  return (
    <div className="flex h-full flex-col">
      <div className="shrink-0 border-b border-ink/[0.06] bg-white/80 px-6 py-4 backdrop-blur dark:border-fog/[0.06] dark:bg-ink/80">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-[18px] font-bold text-ink dark:text-fog">Posts</h1>
            <p className="text-[12px] text-ink/65 dark:text-fog/65">{counts.all} live · {counts.scheduled} scheduled · {counts.archived} archived</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <select value={selectedId ?? ""} onChange={(e) => setSelectedId(e.target.value)}
                className="w-52 appearance-none rounded-[8px] border border-ink/[0.08] bg-white py-2 pl-3 pr-9 text-[13px] font-medium text-ink outline-none dark:border-fog/[0.1] dark:bg-ink dark:text-fog">
                {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </select>
              <svg className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink/65" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M6 9l6 6 6-6" strokeLinecap="round" strokeLinejoin="round" /></svg>
            </div>
            {view.kind === "list" && (
              <button onClick={openCreate} className="rounded-[8px] bg-deep-violet px-4 py-2 text-[13px] font-semibold text-white transition hover:opacity-90">
                + Create Post
              </button>
            )}
            {view.kind === "list" && (
              // Cross-network posting lives in the shared Publish composer
              // (Google Business Profile + Facebook + Instagram in one draft).
              // This is only a signpost: the Google post pipeline is unchanged.
              <Link
                href="/dashboard/channels/publish"
                className="rounded-[8px] border border-ink/[0.1] px-4 py-2 text-[13px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] dark:border-fog/[0.1] dark:text-fog/60 dark:hover:bg-fog/[0.05]"
              >
                Publish everywhere →
              </Link>
            )}
          </div>
        </div>
        {banner && (
          <div className={`mt-3 rounded-[8px] px-3 py-1.5 text-[12px] font-medium ${banner.kind === "ok" ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-700"}`}>{banner.text}</div>
        )}
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-6">
        <div className="w-full space-y-4">
          {view.kind !== "list" && (
            <nav className="flex items-center gap-1.5 text-[12px] text-ink/65 dark:text-fog/65">
              <button onClick={onExit ?? backToList} className="font-medium hover:text-deep-violet">{onExit ? "Posts & Media" : "Posts"}</button>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3"><path d="M9 18l6-6-6-6" strokeLinecap="round" strokeLinejoin="round" /></svg>
              <span className="font-semibold text-ink dark:text-fog">
                {view.kind === "create" ? "Create Post" : view.editing ? "Edit Post" : "Post Details"}
              </span>
            </nav>
          )}

          {view.kind === "list" && (
            <>
              <div className="flex gap-1 overflow-x-auto rounded-[8px] bg-ink/[0.03] p-1 dark:bg-fog/[0.04]">
                {([
                  { key: "all", label: `All Posts (${counts.all})` },
                  { key: "scheduled", label: `Scheduled (${counts.scheduled})` },
                  { key: "archived", label: `Archived (${counts.archived})` },
                ] as const).map((t) => (
                  <button key={t.key} onClick={() => setTab(t.key)}
                    className={`whitespace-nowrap rounded-[8px] px-3 py-1.5 text-[12px] font-semibold transition ${tab === t.key ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog" : "text-ink/65 hover:text-ink/70 dark:text-fog/65"}`}>
                    {t.label}
                  </button>
                ))}
              </div>

              {tagFilter && (
                <div className="flex items-center gap-2 rounded-[8px] bg-deep-violet/[0.06] px-3 py-2 text-[12px]">
                  <span className="text-ink/65">Filtered by <strong className="font-semibold text-deep-violet">#{tagFilter}</strong></span>
                  <button onClick={() => setTagFilter(null)} className="ml-auto font-semibold text-deep-violet hover:underline">Clear ✕</button>
                </div>
              )}
              {filtered.length === 0 ? (
                <div className="flex flex-col items-center rounded-[8px] border border-dashed border-ink/[0.12] bg-white py-16 dark:border-fog/[0.12] dark:bg-ink">
                  <p className="text-[14px] font-medium text-ink/65 dark:text-fog/65">
                    {tab === "scheduled" ? "No scheduled posts" : tab === "archived" ? "No archived posts" : "No posts yet"}
                  </p>
                  <p className="mt-1 max-w-sm text-center text-[12px] text-ink/65 dark:text-fog/65">
                    Give it a title, description, tags, keywords and images.
                  </p>
                  {tab === "all" && (
                    <button onClick={openCreate} className="mt-4 rounded-[8px] bg-deep-violet px-4 py-2 text-[13px] font-semibold text-white">+ Create Post</button>
                  )}
                </div>
              ) : (
                <div className="space-y-2">
                  {filtered.map((p) => (
                    <div
                      key={p.id}
                      role="link"
                      tabIndex={0}
                      aria-label={`Open post ${p.title}`}
                      onClick={() => openDetail(p.id, false)}
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDetail(p.id, false); } }}
                      className="block w-full cursor-pointer rounded-[8px] border border-ink/[0.06] bg-white p-4 text-left outline-none transition hover:border-deep-violet/25 hover:shadow-sm focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:border-fog/[0.06] dark:bg-ink"
                    >
                      <span className="flex items-start justify-between gap-3">
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[14px] font-bold text-ink dark:text-fog">{p.title}</span>
                          <span className="mt-0.5 block text-[11px] text-ink/65 dark:text-fog/65">{p.businessName} · {p.locationName}</span>
                        </span>
                        <span className="flex shrink-0 flex-col items-end gap-1">
                          <StatusBadge status={p.status} />
                          {(p.post_type === "offer" || p.post_type === "event") && (
                            <span className="rounded-[8px] bg-sky-100 px-2 py-px text-[9px] font-bold uppercase tracking-wide text-sky-700">
                              {p.post_type}
                            </span>
                          )}
                        </span>
                      </span>
                      <span className="mt-2 line-clamp-2 block text-[13px] leading-relaxed text-ink/70 dark:text-fog/70">{p.description}</span>
                      <span className="mt-2 flex flex-wrap items-center gap-1.5">
                        {p.tags.slice(0, 3).map((t) => (
                          <button
                            key={t}
                            type="button"
                            title={`Filter by #${t}`}
                            onClick={(e) => { e.stopPropagation(); setTagFilter(t); }}
                            className="rounded-[8px] bg-deep-violet/10 px-2 py-0.5 text-[10px] font-semibold text-deep-violet outline-none transition hover:bg-deep-violet/20 focus-visible:ring-2 focus-visible:ring-deep-violet/40"
                          >
                            #{t}
                          </button>
                        ))}
                        {p.images.length > 0 && (
                          <span className="rounded-[8px] bg-ink/[0.05] px-2 py-0.5 text-[10px] font-medium text-ink/65 dark:bg-fog/[0.06]">📷 {p.images.length}</span>
                        )}
                        {p.status === "LIVE" && p.views != null && (
                          <span
                            className="flex items-center gap-1 rounded-[8px] bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-400"
                            title="Views on Google Search"
                          >
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3">
                              <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" />
                              <circle cx="12" cy="12" r="3" />
                            </svg>
                            {formatMetricCount(p.views)}
                          </span>
                        )}
                        {p.status === "LIVE" && p.clicks != null && (
                          <span
                            className="flex items-center gap-1 rounded-[8px] bg-sky-100 px-2 py-0.5 text-[10px] font-semibold text-sky-700 dark:bg-sky-500/10 dark:text-sky-400"
                            title="Call-to-action button clicks on Google"
                          >
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3">
                              <path d="M4 4l7.5 16 2.2-6.3L20 11.5 4 4z" strokeLinejoin="round" />
                            </svg>
                            {formatMetricCount(p.clicks)}
                          </span>
                        )}
                        {p.status === "SCHEDULED" && p.scheduledAt && (
                          <span className="ml-auto text-[11px] text-ink/65 dark:text-fog/65">Publishes {new Date(p.scheduledAt).toLocaleString()}</span>
                        )}
                        {p.deleteAt && (
                          <span className="rounded-[8px] bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-700 dark:bg-red-500/10 dark:text-red-400">
                            🗑 {new Date(p.deleteAt).toLocaleString()}
                          </span>
                        )}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {view.kind === "create" && (
            <PostForm
              title={title} setTitle={setTitle}
              postLocationId={postLocationId} setPostLocationId={setPostLocationId} locations={locations}
              multi selectedIds={selectedLocIds} onToggleLoc={toggleCreateLoc} onSelectAll={selectAllCreateLocs}
                  onSelectGroup={selectGroupCreateLocs} groups={pickerGroups} groupsLabel="Groups"
              businessName={businessName} setBusinessName={setBusinessName}
              postType={postType} setPostType={setPostType}
              description={description} setDescription={setDescription}
              eventStart={eventStart} setEventStart={setEventStart}
              eventEnd={eventEnd} setEventEnd={setEventEnd}
              coupon={coupon} setCoupon={setCoupon}
              terms={terms} setTerms={setTerms}
              ctaType={ctaType} setCtaType={setCtaType}
              ctaUrl={ctaUrl} setCtaUrl={setCtaUrl}
              typeErr={typeErr}
              tags={tags} tagInput={tagInput} setTagInput={setTagInput}
              onAddTag={() => { addChip(tagInput, tags, setTags); setTagInput(""); }}
              onRemoveTag={(t) => setTags(tags.filter((x) => x !== t))}
              keywords={keywords} keywordInput={keywordInput} setKeywordInput={setKeywordInput}
              onAddKeyword={() => { addChip(keywordInput, keywords, setKeywords); setKeywordInput(""); }}
              onRemoveKeyword={(k) => setKeywords(keywords.filter((x) => x !== k))}
              images={images} onFiles={(files) => void handleFiles(files)} onRemoveImage={(url) => setImages(images.filter((x) => x !== url))}
              imageUrlInput={imageUrlInput} setImageUrlInput={setImageUrlInput} onAddImageUrl={addHostedImageUrl}
              scheduleEnabled={scheduleEnabled} setScheduleEnabled={setScheduleEnabled}
              scheduledAt={scheduledAt} setScheduledAt={setScheduledAt}
              deleteEnabled={deleteEnabled} setDeleteEnabled={setDeleteEnabled}
              deleteAt={deleteAt} setDeleteAt={setDeleteAt}
              deleteErr={deleteErr}
              valid={!!valid}
              aiDrafting={aiDrafting} canAiDraft={!!title.trim()} onAiDraft={() => void handleAiDraft()}
              onBack={onExit ?? backToList} onSubmit={handleCreate} submitting={submitting}
              submitLabel={
                selectedLocIds.length > 1
                  ? scheduleEnabled
                    ? `Schedule for ${selectedLocIds.length} locations`
                    : `Publish to ${selectedLocIds.length} locations`
                  : scheduleEnabled ? "Schedule Post" : "Publish Post"
              }
              heading="New post" subheading="Title, location, description, tags, keywords and images."
            />
          )}

          {view.kind === "detail" && activePost && (
            <div className="space-y-3">
              {view.editing ? (
                <PostForm
                  title={title} setTitle={setTitle}
                  postLocationId={postLocationId} setPostLocationId={setPostLocationId} locations={locations}
                  multi={false} selectedIds={[]} onToggleLoc={() => {}} onSelectAll={() => {}}
              onSelectGroup={selectGroupCreateLocs} groups={pickerGroups} groupsLabel="Groups"
                  businessName={businessName} setBusinessName={setBusinessName}
                  postType={postType} setPostType={setPostType}
                  description={description} setDescription={setDescription}
                  eventStart={eventStart} setEventStart={setEventStart}
                  eventEnd={eventEnd} setEventEnd={setEventEnd}
                  coupon={coupon} setCoupon={setCoupon}
                  terms={terms} setTerms={setTerms}
                  ctaType={ctaType} setCtaType={setCtaType}
                  ctaUrl={ctaUrl} setCtaUrl={setCtaUrl}
                  typeErr={typeErr}
                  tags={tags} tagInput={tagInput} setTagInput={setTagInput}
                  onAddTag={() => { addChip(tagInput, tags, setTags); setTagInput(""); }}
                  onRemoveTag={(t) => setTags(tags.filter((x) => x !== t))}
                  keywords={keywords} keywordInput={keywordInput} setKeywordInput={setKeywordInput}
                  onAddKeyword={() => { addChip(keywordInput, keywords, setKeywords); setKeywordInput(""); }}
                  onRemoveKeyword={(k) => setKeywords(keywords.filter((x) => x !== k))}
                  images={images} onFiles={(files) => void handleFiles(files)} onRemoveImage={(url) => setImages(images.filter((x) => x !== url))}
                  imageUrlInput={imageUrlInput} setImageUrlInput={setImageUrlInput} onAddImageUrl={addHostedImageUrl}
                  scheduleEnabled={scheduleEnabled} setScheduleEnabled={setScheduleEnabled}
                  scheduledAt={scheduledAt} setScheduledAt={setScheduledAt}
                  deleteEnabled={deleteEnabled} setDeleteEnabled={setDeleteEnabled}
                  deleteAt={deleteAt} setDeleteAt={setDeleteAt}
                  deleteErr={deleteErr}
                  valid={!!valid}
                  aiDrafting={aiDrafting} canAiDraft={!!title.trim()} onAiDraft={() => void handleAiDraft()}
                  onBack={() => openDetail(activePost.id, false)} onSubmit={handleUpdate} submitting={submitting}
                  submitLabel="Save Changes" heading="Edit post" subheading="Update every field, then save."
                />
              ) : (
                <div className="overflow-hidden rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.06] dark:bg-ink">
                  {activePost.images.length > 0 && (
                    <div className="grid grid-cols-3 gap-1 bg-ink/[0.03] p-2 dark:bg-fog/[0.03]">
                      {activePost.images.map((img) => (
                        <PostThumb key={img} src={img} />
                      ))}
                    </div>
                  )}
                  <div className="p-6">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h2 className="text-[17px] font-bold text-ink dark:text-fog">{activePost.title}</h2>
                        <p className="mt-0.5 text-[12px] text-ink/65 dark:text-fog/65">{activePost.businessName} · {activePost.locationName}</p>
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-1.5">
                        <StatusBadge status={activePost.status} />
                        {(activePost.post_type === "offer" || activePost.post_type === "event") && (
                          <span className="rounded-[8px] bg-sky-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-sky-700">
                            {activePost.post_type}
                          </span>
                        )}
                      </div>
                    </div>
                    <p className="mt-3 text-[13px] leading-relaxed text-ink/80 dark:text-fog/80">{activePost.description}</p>
                    {(activePost.start_date || activePost.end_date) && (
                      <p className="mt-2 text-[12px] font-medium text-ink/60 dark:text-fog/60">
                        📅 {activePost.start_date ? new Date(activePost.start_date).toLocaleString() : "…"}
                        {activePost.end_date ? ` → ${new Date(activePost.end_date).toLocaleString()}` : ""}
                      </p>
                    )}
                    {activePost.coupon_code && (
                      <p className="mt-2 inline-block rounded-[8px] border border-dashed border-deep-violet/40 bg-deep-violet/[0.05] px-2.5 py-1 text-[12px] font-bold text-deep-violet">
                        🎟 {activePost.coupon_code}
                      </p>
                    )}
                    {activePost.terms_conditions && (
                      <p className="mt-2 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">Terms: {activePost.terms_conditions}</p>
                    )}
                    {activePost.cta_url && (
                      <a href={activePost.cta_url} target="_blank" rel="noreferrer" className="mt-2 inline-block rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-semibold text-white hover:opacity-90">
                        {activePost.cta_type ? activePost.cta_type.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) : "Learn more"} ↗
                      </a>
                    )}
                    {activePost.tags.length > 0 && (
                      <div className="mt-3 flex flex-wrap gap-1.5">
                        {activePost.tags.map((t) => (
                          <span key={t} className="rounded-[8px] bg-deep-violet/10 px-2.5 py-1 text-[11px] font-semibold text-deep-violet">#{t}</span>
                        ))}
                      </div>
                    )}
                    {activePost.keywords.length > 0 && (
                      <p className="mt-2 text-[11px] text-ink/65 dark:text-fog/65">Keywords: {activePost.keywords.join(", ")}</p>
                    )}
                    <p className="mt-3 text-[11px] text-ink/65 dark:text-fog/65">
                      Created {activePost.createdAt}
                      {activePost.status === "SCHEDULED" && activePost.scheduledAt ? ` · Publishes ${new Date(activePost.scheduledAt).toLocaleString()}` : ""}
                    </p>
                    {activePost.deleteAt && (
                      <p className="mt-2 flex flex-wrap items-center gap-2 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700 dark:bg-red-500/10 dark:text-red-300">
                        <span>🗑 Scheduled deletion {new Date(activePost.deleteAt).toLocaleString()}</span>
                        <button onClick={() => handleCancelDeletion(activePost.id)} className="ml-auto rounded-[8px] border border-red-200 px-2.5 py-1 text-[11px] font-semibold hover:bg-red-100 dark:hover:bg-red-500/20">
                          Cancel deletion
                        </button>
                      </p>
                    )}
                    {activePost.status === "FAILED" && activePost.error && (
                      <div className="mt-2 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 dark:border-red-500/20 dark:bg-red-500/10">
                        <p className="text-[11px] font-bold uppercase tracking-wide text-red-600 dark:text-red-300">Why publishing failed</p>
                        <p className="mt-1 break-words text-[12px] leading-relaxed text-red-700 dark:text-red-200">{activePost.error}</p>
                      </div>
                    )}
                    <div className="mt-4 flex flex-wrap gap-2 border-t border-ink/[0.05] pt-4">
                      {activePost.status !== "ARCHIVED" && (
                        <button onClick={() => openDetail(activePost.id, true)} className="btn-secondary">Edit</button>
                      )}
                      {(activePost.status === "SCHEDULED" || activePost.status === "FAILED" || activePost.status === "DRAFT") && (
                        <button onClick={() => handlePublishNow(activePost.id)} className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white hover:bg-deep-violet/90">
                          {activePost.status === "FAILED" ? "Retry publish" : "Publish now"}
                        </button>
                      )}
                      {activePost.status !== "ARCHIVED" ? (
                        <>
                          <button onClick={() => handleArchive(activePost.id)} className="rounded-[8px] border border-ink/[0.1] px-4 py-2 text-[12px] font-semibold text-ink/65 hover:bg-ink/[0.04] dark:text-fog/65">Archive</button>
                          <button onClick={() => handleDelete(activePost.id)} className="rounded-[8px] border border-red-200 px-4 py-2 text-[12px] font-semibold text-red-600 hover:bg-red-50">Delete</button>
                        </>
                      ) : (
                        <button onClick={() => handleRestore(activePost.id)} className="btn-primary">Restore</button>
                      )}
                    </div>
                  </div>
                </div>
              )}
              <button onClick={onExit ?? backToList} className="text-[12px] font-medium text-ink/65 hover:text-ink">← {onExit ? "Back to Posts & Media" : "Back to all posts"}</button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function PostThumb({ src }: { src: string }) {
  const [failed, setFailed] = useState(false);
  const isUrl = /^https?:\/\//i.test(src);
  if (!isUrl || failed) {
    // Bare filename (never hosted) or unreachable URL: identifier tile.
    return (
      <div
        className="flex aspect-video items-center justify-center rounded-[8px] bg-gradient-to-br from-violet-soft/40 to-sky/20 px-2 text-center"
        title={src}
      >
        <span className="truncate text-[10px] font-medium text-ink/65">{src}</span>
      </div>
    );
  }
  return (
    <div className="overflow-hidden rounded-[8px] bg-ink/[0.03]">
      {/* eslint-disable-next-line @next/next/no-img-element -- arbitrary remote hosts */}
      <img
        src={src}
        alt=""
        loading="lazy"
        onError={() => setFailed(true)}
        className="aspect-video h-full w-full object-cover"
      />
    </div>
  );
}

function StatusBadge({ status }: { status: PostStatus }) {  const cls =
    status === "LIVE"
      ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-400"
      : status === "SCHEDULED"
        ? "bg-amber-100 text-amber-700 dark:bg-amber-500/10 dark:text-amber-400"
        : status === "FAILED"
          ? "bg-red-100 text-red-700 dark:bg-red-500/10 dark:text-red-400"
          : status === "DRAFT"
            ? "bg-sky-100 text-sky-700 dark:bg-sky-500/10 dark:text-sky-400"
            : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65";
  return (
    <span className={`shrink-0 rounded-[8px] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${cls}`}>
      {status}
    </span>
  );
}

export function normalizePosts(raw: unknown, deleteOverlay?: Record<string, string | null>): PostItem[] {
  if (!Array.isArray(raw)) return [];
  return (raw as Record<string, unknown>[]).map((p: Record<string, unknown>, i: number) => {
    const id = String(p.id ?? `p_${i}`);
    const backendDelete = p.delete_at ? String(p.delete_at) : p.deleteAt ? String(p.deleteAt) : undefined;
    const overlayDelete = deleteOverlay && id in deleteOverlay ? deleteOverlay[id] : undefined;
    return {
      id,
      title: String(p.title ?? "Untitled post"),
      locationId: String(p.listing_id ?? p.locationId ?? p.location_id ?? ""),
      locationName: String(p.location_name ?? p.locationName ?? ""),
      businessName: String(p.business_name ?? p.businessName ?? "Sayvors"),
      description: String(p.description ?? ""),
      tags: Array.isArray(p.tags) ? p.tags.map(String) : [],
      keywords: Array.isArray(p.keywords) ? p.keywords.map(String) : [],
      images: Array.isArray(p.image_urls ?? p.images) ? ((p.image_urls ?? p.images) as unknown[]).map(String) : [],
      status: BACKEND_STATUS[String(p.status)] ?? "DRAFT",
      createdAt: String(p.created_at ?? p.createdAt ?? new Date().toISOString().slice(0, 10)).slice(0, 10),
      scheduledAt: p.scheduled_on ? String(p.scheduled_on) : p.scheduledAt ? String(p.scheduledAt) : undefined,
      deleteAt: backendDelete ?? overlayDelete ?? undefined,
      error: typeof p.error === "string" && p.error ? p.error : undefined,
      post_type: typeof p.post_type === "string" ? p.post_type : "update",
      start_date: p.start_date ? String(p.start_date) : undefined,
      end_date: p.end_date ? String(p.end_date) : undefined,
      coupon_code: typeof p.coupon_code === "string" ? p.coupon_code : undefined,
      terms_conditions: typeof p.terms_conditions === "string" ? p.terms_conditions : undefined,
      cta_type: typeof p.cta_type === "string" ? p.cta_type : undefined,
      cta_url: typeof p.cta_url === "string" ? p.cta_url : undefined,
      views: p.views == null ? null : Number(p.views) || 0,
      clicks: (p.cta_clicks ?? p.clicks) == null ? null : Number(p.cta_clicks ?? p.clicks) || 0,
    };
  });
}

/* Fresh per-post numbers from Google (reportInsights), throttled to one
   call per listing per 10 minutes across every surface that shows them.
   Returns null when throttled or when the backend can't sync (no native
   Google connection) — the stored numbers stay. */
const metricsLastSync: Record<string, number> = {};
const METRICS_SYNC_INTERVAL = 10 * 60 * 1000;

export async function syncPostMetricsThrottled(listingId: string): Promise<PostItem[] | null> {
  const last = metricsLastSync[listingId] ?? 0;
  if (Date.now() - last < METRICS_SYNC_INTERVAL) return null;
  metricsLastSync[listingId] = Date.now();
  try {
    const res = await apiFetch("/api/v1/posts/sync-metrics", {
      method: "POST",
      body: JSON.stringify({ listing_id: listingId }),
    });
    return normalizePosts(res?.posts);
  } catch {
    return null;
  }
}

/* Merge fresh views/clicks into the rows on screen (never the whole
   post — the list may hold newer composer state than the sync). */
export function mergePostMetrics(prev: PostItem[], rawUpdates: unknown): PostItem[] {
  const updates = normalizePosts(rawUpdates);
  if (!updates.length) return prev;
  const byId = new Map(updates.map((u) => [u.id, u]));
  return prev.map((p) => {
    const u = byId.get(p.id);
    return u ? { ...p, views: u.views, clicks: u.clicks } : p;
  });
}

function PostForm(props: {
  title: string; setTitle: (v: string) => void;
  postLocationId: string; setPostLocationId: (v: string) => void; locations: LocationOption[];
  multi: boolean; selectedIds: string[]; onToggleLoc: (id: string) => void; onSelectAll: () => void;
  onSelectGroup: (memberIds: string[]) => void; groups: { id: string; name: string; memberIds: string[] }[]; groupsLabel: string;
  businessName: string; setBusinessName: (v: string) => void;
  postType: "update" | "offer" | "event"; setPostType: (v: "update" | "offer" | "event") => void;
  description: string; setDescription: (v: string) => void;
  eventStart: string; setEventStart: (v: string) => void;
  eventEnd: string; setEventEnd: (v: string) => void;
  coupon: string; setCoupon: (v: string) => void;
  terms: string; setTerms: (v: string) => void;
  ctaType: string; setCtaType: (v: string) => void;
  ctaUrl: string; setCtaUrl: (v: string) => void;
  typeErr: string | null;
  tags: string[]; tagInput: string; setTagInput: (v: string) => void; onAddTag: () => void; onRemoveTag: (t: string) => void;
  keywords: string[]; keywordInput: string; setKeywordInput: (v: string) => void; onAddKeyword: () => void; onRemoveKeyword: (k: string) => void;
  images: string[]; onFiles: (f: FileList | null) => void; onRemoveImage: (n: string) => void;
  imageUrlInput: string; setImageUrlInput: (v: string) => void; onAddImageUrl: () => void;
  scheduleEnabled: boolean; setScheduleEnabled: (v: boolean) => void;
  scheduledAt: string; setScheduledAt: (v: string) => void;
  deleteEnabled: boolean; setDeleteEnabled: (v: boolean) => void;
  deleteAt: string; setDeleteAt: (v: string) => void;
  deleteErr: string | null;
  valid: boolean;
  aiDrafting: boolean; canAiDraft: boolean; onAiDraft: () => void;
  onBack: () => void; onSubmit: () => void; submitting: boolean;
  submitLabel: string; heading: string; subheading: string;
}) {
  const p = props;
  return (
    <div className="rounded-[8px] border border-ink/[0.06] bg-white p-6 dark:border-fog/[0.06] dark:bg-ink">
      <h2 className="text-[15px] font-bold text-ink dark:text-fog">{p.heading}</h2>
      <p className="mt-0.5 text-[12px] text-ink/65 dark:text-fog/65">{p.subheading}</p>
      <div className="mt-5 space-y-4">
        <div>
          <label className="mb-1 block text-[12px] font-medium text-ink/65">Title *</label>
          <input value={p.title} onChange={(e) => p.setTitle(e.target.value)} placeholder="e.g. Weekend Offer — 20% Off" className="input-field" autoFocus />
        </div>
        <div>
          <label className="mb-1 block text-[12px] font-medium text-ink/65">Post type *</label>
          <div className="flex rounded-[8px] bg-ink/[0.03] p-1 dark:bg-fog/[0.04]" role="radiogroup" aria-label="Post type">
            {([
              { key: "update", label: "Update", hint: "News & announcements" },
              { key: "offer", label: "Offer", hint: "Deals with coupon & end date" },
              { key: "event", label: "Event", hint: "Dated happening" },
            ] as const).map((t) => (
              <button
                key={t.key}
                type="button"
                role="radio"
                aria-checked={p.postType === t.key}
                onClick={() => p.setPostType(t.key)}
                title={t.hint}
                className={`flex-1 rounded-[8px] px-2 py-2 text-center outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${p.postType === t.key ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog" : "text-ink/65 hover:text-ink/70 dark:text-fog/65"}`}
              >
                <span className="block text-[12px] font-semibold">{t.label}</span>
                <span className="block text-[10px] opacity-70">{t.hint}</span>
              </button>
            ))}
          </div>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-[12px] font-medium text-ink/65">Location{p.multi && p.selectedIds.length > 1 ? "s" : ""} *</label>
            {p.multi ? (
              <LocationMultiSelect
                locations={p.locations}
                selectedIds={p.selectedIds}
                onToggle={p.onToggleLoc}
                onSelectAll={p.onSelectAll}
                onSelectGroup={p.onSelectGroup}
                groups={p.groups}
                groupsLabel={p.groupsLabel}
              />
            ) : (
              <select value={p.postLocationId} onChange={(e) => p.setPostLocationId(e.target.value)} className="input-field">
                {p.locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </select>
            )}
          </div>
          <div>
            <label className="mb-1 block text-[12px] font-medium text-ink/65">Business name *</label>
            <input value={p.businessName} onChange={(e) => p.setBusinessName(e.target.value)} placeholder="Sayvors" className="input-field" />
          </div>
        </div>
        <div>
          <div className="mb-1 flex items-center justify-between gap-2">
            <label className="block text-[12px] font-medium text-ink/65">Description *</label>
            <button
              type="button"
              onClick={() => p.onAiDraft()}
              disabled={p.aiDrafting || !p.canAiDraft}
              title="Sayvors AI writes the description, tags and keywords from your title"
              className="inline-flex shrink-0 items-center gap-1.5 rounded-[8px] bg-deep-violet/[0.08] px-2.5 py-1 text-[11px] font-semibold text-deep-violet outline-none transition hover:bg-deep-violet/[0.15] focus-visible:ring-2 focus-visible:ring-deep-violet/40 disabled:opacity-50"
            >
              {p.aiDrafting ? (
                <LogoLoader size={14} />
              ) : (
                <Image src="/Sayvors_Icon.png" alt="" width={14} height={14} className="rounded-[8px]" />
              )}
              {p.aiDrafting ? "Writing…" : "Generate with AI"}
            </button>
          </div>
          <textarea value={p.description} onChange={(e) => p.setDescription(e.target.value)} rows={4} maxLength={1500} placeholder="Full post text customers will see... — or generate it with AI" className="input-field resize-y" />
        </div>
        {(p.postType === "event" || p.postType === "offer") && (
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-[12px] font-medium text-ink/65">{p.postType === "offer" ? "Offer starts *" : "Event start *"}</label>
              <input type="datetime-local" value={p.eventStart} onChange={(e) => p.setEventStart(e.target.value)} className="input-field" />
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-ink/65">{p.postType === "offer" ? "Offer ends *" : "Event end *"}</label>
              <input type="datetime-local" value={p.eventEnd} onChange={(e) => p.setEventEnd(e.target.value)} className="input-field" />
            </div>
          </div>
        )}
        {p.postType === "offer" && (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-[12px] font-medium text-ink/65">Coupon code</label>
                <input value={p.coupon} onChange={(e) => p.setCoupon(e.target.value)} maxLength={64} placeholder="e.g. SAVE20" className="input-field" />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-[12px] font-medium text-ink/65">Terms &amp; conditions</label>
              <textarea value={p.terms} onChange={(e) => p.setTerms(e.target.value)} rows={2} maxLength={2000} placeholder="e.g. Valid till month end, dine-in only…" className="input-field resize-y" />
              <p className="mt-1 text-[10px] text-ink/65 dark:text-fog/65">Shown under the post text on Google.</p>
            </div>
          </>
        )}
        {p.typeErr && (
          <p className="rounded-[8px] bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">{p.typeErr}</p>
        )}
        <div className="rounded-[8px] border border-ink/[0.06] p-3 dark:border-fog/[0.06]">
          <p className="text-[12px] font-semibold text-ink dark:text-fog">Call-to-action button</p>
          <p className="text-[11px] text-ink/65">The button Google shows under your post.</p>
          <div className="mt-2 grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/65">Button action</label>
              <select value={p.ctaType} onChange={(e) => p.setCtaType(e.target.value)} className="input-field" aria-label="Button action">
                <option value="">No button</option>
                <option value="book">Book</option>
                <option value="order">Order</option>
                <option value="shop">Shop</option>
                <option value="learn_more">Learn more</option>
                <option value="sign_up">Sign up</option>
                <option value="call">Call</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/65">{p.postType === "offer" ? "Redeem URL" : "Button URL"}</label>
              <input value={p.ctaUrl} onChange={(e) => p.setCtaUrl(e.target.value)} placeholder="https://…" className="input-field" inputMode="url" />
            </div>
          </div>
        </div>
        <div className="rounded-[8px] border border-dashed border-ink/[0.1] p-3 dark:border-fog/[0.1]">
          <p className="text-[12px] font-semibold text-ink dark:text-fog">🏷️ Organize</p>
          <p className="text-[11px] text-ink/65">Private labels to find your posts — only you see them. Tap any tag to filter the list.</p>
          <div className="mt-3">
          <label className="mb-1 block text-[12px] font-medium text-ink/65">Tags</label>
          <div className="flex flex-wrap gap-1.5">
            {p.tags.map((t) => (
              <span key={t} className="inline-flex items-center gap-1 rounded-[8px] bg-deep-violet/10 px-2.5 py-1 text-[11px] font-semibold text-deep-violet">
                #{t}
                <button onClick={() => p.onRemoveTag(t)} className="opacity-50 hover:opacity-100">✕</button>
              </span>
            ))}
          </div>
          <div className="mt-2 flex gap-2">
            <input value={p.tagInput} onChange={(e) => p.setTagInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && p.onAddTag()} placeholder="Add tag + Enter" className="input-field flex-1" />
            <button onClick={p.onAddTag} className="btn-secondary">Add</button>
          </div>
        </div>
        <div>
          <label className="mb-1 block text-[12px] font-medium text-ink/65">Keywords</label>
          <div className="flex flex-wrap gap-1.5">
            {p.keywords.map((k) => (
              <span key={k} className="inline-flex items-center gap-1 rounded-[8px] bg-sky-100 px-2.5 py-1 text-[11px] font-medium text-sky-700">
                {k}
                <button onClick={() => p.onRemoveKeyword(k)} className="opacity-50 hover:opacity-100">✕</button>
              </span>
            ))}
          </div>
          <div className="mt-2 flex gap-2">
            <input value={p.keywordInput} onChange={(e) => p.setKeywordInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && p.onAddKeyword()} placeholder="Add keyword + Enter" className="input-field flex-1" />
            <button onClick={p.onAddKeyword} className="btn-secondary">Add</button>
          </div>
          </div>
        </div>
        <div>
          <label className="mb-1 block text-[12px] font-medium text-ink/65">Images (up to 5)</label>
          <label className="flex cursor-pointer flex-col items-center rounded-[8px] border-2 border-dashed border-ink/[0.12] py-6 text-[12px] text-ink/65">
              <span>{p.submitting ? "Uploading…" : "Click to upload images"}</span>
            <input type="file" accept="image/*" multiple className="hidden" onChange={(e) => { p.onFiles(e.target.files); e.currentTarget.value = ""; }} />
          </label>
          <div className="mt-2 flex gap-2">
            <input
              value={p.imageUrlInput}
              onChange={(e) => p.setImageUrlInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); p.onAddImageUrl(); } }}
              placeholder="Or paste a public HTTPS image URL"
              className="input-field min-w-0 flex-1"
              inputMode="url"
              aria-label="Public image URL"
            />
            <button type="button" onClick={p.onAddImageUrl} className="btn-secondary">Add URL</button>
          </div>
          <p className="mt-1 text-[10px] text-ink/65">Google must be able to fetch the image. Localhost and private-network URLs will not work.</p>
          {p.images.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {p.images.map((url) => (
                <span key={url} className="inline-flex items-center gap-1 rounded-[8px] bg-ink/[0.04] px-2 py-1 text-[11px] text-ink/60">
                  {decodeURIComponent(url.split("/").pop()?.split("?")[0] ?? "Uploaded media")}
                  <button onClick={() => p.onRemoveImage(url)} className="opacity-50 hover:opacity-100">✕</button>
                </span>
              ))}
            </div>
          )}
        </div>
        <label className="flex cursor-pointer items-center justify-between rounded-[8px] border border-ink/[0.06] p-3 dark:border-fog/[0.06]">
          <span>
            <span className="block text-[13px] font-semibold text-ink dark:text-fog">Schedule for later</span>
            <span className="block text-[11px] text-ink/65">Stored in Sayvors, published via Google at that time.</span>
          </span>
          <span onClick={() => p.setScheduleEnabled(!p.scheduleEnabled)}
            className={`h-5 w-9 shrink-0 rounded-full transition ${p.scheduleEnabled ? "bg-deep-violet" : "bg-ink/15 dark:bg-fog/15"}`}>
            <span className={`block h-4 w-4 rounded-full bg-white shadow transition-transform ${p.scheduleEnabled ? "translate-x-[18px]" : "translate-x-0.5"}`} />
          </span>
        </label>
        {p.scheduleEnabled && (
          <input type="datetime-local" value={p.scheduledAt} onChange={(e) => p.setScheduledAt(e.target.value)} className="input-field" />
        )}
        <label className="flex cursor-pointer items-center justify-between rounded-[8px] border border-ink/[0.06] p-3 dark:border-fog/[0.06]">
          <span>
            <span className="block text-[13px] font-semibold text-ink dark:text-fog">Schedule deletion</span>
            <span className="block text-[11px] text-ink/65">Auto-delete this post at that time (Google copy stays).</span>
          </span>
          <span onClick={() => p.setDeleteEnabled(!p.deleteEnabled)}
            className={`h-5 w-9 shrink-0 rounded-full transition ${p.deleteEnabled ? "bg-deep-violet" : "bg-ink/15 dark:bg-fog/15"}`}>
            <span className={`block h-4 w-4 rounded-full bg-white shadow transition-transform ${p.deleteEnabled ? "translate-x-[18px]" : "translate-x-0.5"}`} />
          </span>
        </label>
        {p.deleteEnabled && (
          <div>
            <input type="datetime-local" value={p.deleteAt} onChange={(e) => p.setDeleteAt(e.target.value)} className="input-field" />
            {p.deleteErr && <p className="mt-1 text-[11px] font-medium text-red-600">{p.deleteErr}</p>}
          </div>
        )}
        <div className="flex items-center justify-between pt-1">
          <button onClick={p.onBack} className="text-[12px] font-medium text-ink/65 hover:text-ink">Back</button>
          <button onClick={p.onSubmit} disabled={p.submitting || !p.valid} title={p.valid ? undefined : "Fill the required fields first"} className="btn-primary disabled:opacity-50">
            {p.submitting ? <span className="inline-flex items-center gap-1.5"><LogoLoader size={14} /> Saving...</span> : p.submitLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
