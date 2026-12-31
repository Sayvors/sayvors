"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-rag";
import { queryKeys } from "@/lib/query-keys";
import LogoLoader from "@/components/LogoLoader";
import TablePagination from "@/components/shared/TablePagination";
import Modal from "@/components/dashboard/media/Modal";
import { ALL_BRANCHES, groupValue, parseGroupValue, useLocationGroups } from "@/lib/location-groups";

interface LocationOption {
  id: string;
  name: string;
  channelId: string;
}

interface GoogleGalleryItem {
  name: string;
  mediaFormat?: string | null;
  category?: string | null;
  googleUrl?: string | null;
  thumbnailUrl?: string | null;
  description?: string | null;
  createTime?: string | null;
  channelId: string;
  locationName?: string;
}

const CATEGORY_FILTERS: { value: string; label: string }[] = [
  { value: "", label: "All categories" },
  { value: "COVER", label: "Banner (Cover)" },
  { value: "PROFILE", label: "Profile picture" },
  { value: "EXTERIOR", label: "Exterior" },
  { value: "INTERIOR", label: "Interior" },
  { value: "PRODUCT", label: "Product" },
  { value: "AT_WORK", label: "At work" },
  { value: "FOOD_AND_DRINK", label: "Food & drink" },
  { value: "MENU", label: "Menu" },
  { value: "COMMON_AREA", label: "Common area" },
  { value: "ROOMS", label: "Rooms" },
  { value: "TEAMS", label: "Teams" },
  { value: "ADDITIONAL", label: "Additional" },
];

export default function GoogleLiveGallery({
  initialBranchId,
}: { initialBranchId?: string } = {}) {
  const { t } = useI18n();
  const gl = t.googleLive ?? {
    removeTitleOne: "Remove this photo from Google?",
    removeTitleMany: (n: number) => `Remove ${n} photos from Google?`,
    removeSubtitle: "This removes them from your Google Business Profile. This cannot be undone.",
    removeBodyOne: "The photo will be removed from Google.",
    removeBodyMany: (n: number) => `${n} photos will be removed from Google.`,
    keepThem: "Keep them",
    remove: "Remove",
    removing: "Removing…",
    removedOne: "Removed 1 photo from Google.",
    removedMany: (n: number) => `Removed ${n} photos from Google.`,
    removedPartial: (ok: number, fail: number) => `${ok} removed, ${fail} failed.`,
    removingProgress: (done: number, total: number) => `Removing ${done} of ${total}…`,
    selectAll: "Select all",
    clearSelection: "Clear selection",
    select: "Select",
    cancel: "Cancel",
  };
  const queryClient = useQueryClient();
  const { groups } = useLocationGroups();
  const [selectedId, setSelectedId] = useState<string>(() =>
    initialBranchId ? "" : ALL_BRANCHES,
  );
  const branchAppliedRef = useRef(false);
  const [category, setCategory] = useState<string>("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [selectionMode, setSelectionMode] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmRemove, setConfirmRemove] = useState<{ items: { name: string; channelId: string }[] } | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeProgress, setRemoveProgress] = useState<{ done: number; total: number } | null>(null);
  const [importing, setImporting] = useState(false);

  const channelsQuery = useQuery({
    queryKey: queryKeys.google.channels(),
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return ((data.channels ?? []) as Array<{ id: string; display_name: string | null; listing_id?: string | null; platform: string; status?: string }>)
        .filter((channel) => channel.platform === "google_reviews" && channel.status === "active")
        .map((channel) => ({
          id: channel.listing_id ?? channel.id,
          name: channel.display_name ?? "Google location",
          channelId: channel.id,
        })) as LocationOption[];
    },
    staleTime: 60_000,
  });

  const locations = useMemo(() => channelsQuery.data ?? [], [channelsQuery.data]);
  const loading = channelsQuery.isLoading;

  useEffect(() => {
    if (!loading && locations.length > 0 && !selectedId) setSelectedId(ALL_BRANCHES);
  }, [loading, locations.length, selectedId]);

  // Branch profile context: open on the selected branch's Google gallery.
  useEffect(() => {
    if (branchAppliedRef.current || !initialBranchId || loading) return;
    branchAppliedRef.current = true;
    const match = locations.find(
      (loc) => loc.id === initialBranchId || loc.channelId === initialBranchId,
    );
    setSelectedId(match ? match.channelId : ALL_BRANCHES);
  }, [initialBranchId, loading, locations]);

  const selectedGroupId = parseGroupValue(selectedId);
  const selectedGroup = selectedGroupId ? groups.find((g) => g.id === selectedGroupId) ?? null : null;

  const targetChannelIds = useMemo(() => {
    if (selectedId === ALL_BRANCHES) return locations.map((l) => l.channelId);
    if (selectedGroup) {
      return locations.filter((l) => selectedGroup.listing_ids.includes(l.id)).map((l) => l.channelId);
    }
    return selectedId ? [selectedId] : [];
  }, [selectedId, selectedGroup, locations]);

  const selectedSingleChannelId = selectedId !== ALL_BRANCHES && !selectedGroup ? selectedId : null;

  const mediaQuery = useQuery({
    queryKey: queryKeys.google.media(targetChannelIds, category),
    enabled: !loading,
    staleTime: 30_000,
    queryFn: async () => {
      if (targetChannelIds.length === 0) return [] as GoogleGalleryItem[];
      const q = new URLSearchParams({ page_size: "2500" });
      if (category) q.set("category", category);
      const pages = await Promise.all(
        targetChannelIds.map(async (cid) => {
          const data = await apiFetch(`/api/v1/channels/${encodeURIComponent(cid)}/google-media?${q.toString()}`);
          const list = Array.isArray(data?.media) ? data.media : [];
          const locName = locations.find((l) => l.channelId === cid)?.name;
          return (list as Omit<GoogleGalleryItem, "channelId" | "locationName">[]).map((m) => ({
            ...m,
            channelId: cid,
            locationName: locName,
          })) as GoogleGalleryItem[];
        }),
      );
      return pages.flat();
    },
  });

  const items = useMemo(() => mediaQuery.data ?? [], [mediaQuery.data]);
  const safePage = Math.min(
    Math.max(1, page),
    Math.max(1, Math.ceil(items.length / pageSize)),
  );
  const pageStart = (safePage - 1) * pageSize;
  const pagedItems = items.slice(pageStart, pageStart + pageSize);
  const galleryLoading = mediaQuery.isFetching;
  const error = mediaQuery.error instanceof Error ? mediaQuery.error.message.slice(0, 220) : mediaQuery.error ? "Could not load Google gallery." : null;
  const lastRefresh = mediaQuery.dataUpdatedAt ? new Date(mediaQuery.dataUpdatedAt) : null;

  const categoryCounts = useMemo(() => {
    const m = new Map<string, number>();
    for (const it of items) {
      const key = (it.category || "").toUpperCase();
      m.set(key, (m.get(key) ?? 0) + 1);
    }
    return m;
  }, [items]);

  const itemKey = (m: GoogleGalleryItem) => `${m.channelId}::${m.name}`;

  const invalidateMedia = async () => {
    await queryClient.invalidateQueries({ queryKey: ["google", "media"] });
  };

  const importFromGoogle = async () => {
    if (!selectedSingleChannelId) return;
    setImporting(true);
    try {
      await apiFetch(
        `/api/v1/channels/${encodeURIComponent(selectedSingleChannelId)}/google-content/import`,
        { method: "POST" },
      );
      setNotice({ kind: "ok", text: "Import started — posts and photos will appear shortly." });
      await invalidateMedia();
    } catch (e) {
      setNotice({ kind: "err", text: e instanceof Error ? e.message.slice(0, 220) : "Could not start the import." });
    } finally {
      setImporting(false);
    }
  };

  const removeMany = async (toRemove: { name: string; channelId: string }[]) => {
    setRemoving(true);
    setRemoveProgress({ done: 0, total: toRemove.length });
    let ok = 0, fail = 0;
    let done = 0;
    const concurrency = 4;
    let index = 0;
    const runNext = async (): Promise<void> => {
      while (index < toRemove.length) {
        const it = toRemove[index++];
        try {
          await apiFetch(
            `/api/v1/channels/${encodeURIComponent(it.channelId)}/google-media?name=${encodeURIComponent(it.name)}`,
            { method: "DELETE" },
          );
          ok++;
        } catch {
          fail++;
        } finally {
          done++;
          setRemoveProgress({ done, total: toRemove.length });
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(concurrency, toRemove.length) }, () => runNext()));
    await invalidateMedia();
    setRemoving(false);
    setRemoveProgress(null);
    setConfirmRemove(null);
    setSelected(new Set());
    setSelectionMode(false);
    if (fail === 0) setNotice({ kind: "ok", text: ok === 1 ? gl.removedOne : gl.removedMany(ok) });
    else setNotice({ kind: "err", text: gl.removedPartial(ok, fail) });
  };

  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(t);
  }, [notice]);

  if (loading) {
    return <div className="flex h-64 items-center justify-center"><LogoLoader size={28} /></div>;
  }

  if (locations.length === 0) {
    return (
      <div className="rounded-[8px] border border-dashed border-ink/15 bg-white p-10 text-center shadow-[0_18px_44px_-30px_rgba(61,29,110,0.45)]">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-deep-violet/10 text-[24px]">📍</div>
        <h3 className="mt-4 text-[17px] font-bold text-ink">No Google locations connected</h3>
        <p className="mt-1 text-[13px] text-ink/65">Connect a Google Business Profile location to see live photos.</p>
        <Link href="/dashboard/settings?tab=connections" className="mt-5 inline-flex rounded-[8px] bg-deep-violet px-5 py-2.5 text-[13px] font-bold text-white shadow-[0_10px_20px_-12px_rgba(61,29,110,0.9)] transition hover:bg-deep-violet/90">Connect Google</Link>
      </div>
    );
  }

  const selectedItems = items.filter((m) => selected.has(itemKey(m)));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-[20px] font-bold text-ink dark:text-fog">Live on Google</h2>
          <p className="mt-0.5 text-[13px] text-ink/65 dark:text-fog/65">
            Photos currently on your Google Business Profile. Filter by category to find what you need.
            {lastRefresh && <span className="ml-2 text-[11.5px] text-ink/65">· Updated {lastRefresh.toLocaleTimeString()}</span>}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!selectionMode ? (
            <button
              type="button"
              onClick={() => setSelectionMode(true)}
              disabled={items.length === 0}
              className="rounded-[8px] border border-ink/10 bg-white px-4 py-2.5 text-[13px] font-bold text-ink transition hover:bg-ink/[0.05] disabled:opacity-40 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:bg-white/[0.04] dark:text-fog"
            >
              {gl.select}
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => {
                  const allKeys = items.map(itemKey);
                  const allSelected = allKeys.length > 0 && allKeys.every((k) => selected.has(k));
                  setSelected(allSelected ? new Set() : new Set(allKeys));
                }}
                className="rounded-[8px] border border-ink/10 bg-white px-4 py-2.5 text-[13px] font-bold text-ink transition hover:bg-ink/[0.05] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:bg-white/[0.04] dark:text-fog"
              >
                {items.length > 0 && items.every((m) => selected.has(itemKey(m))) ? gl.clearSelection : gl.selectAll}
              </button>
              <button
                type="button"
                onClick={() => { setSelectionMode(false); setSelected(new Set()); }}
                className="rounded-[8px] border border-ink/10 bg-white px-4 py-2.5 text-[13px] font-bold text-ink transition hover:bg-ink/[0.05] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:bg-white/[0.04] dark:text-fog"
              >
                {gl.cancel}
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => void importFromGoogle()}
            disabled={importing || !selectedSingleChannelId}
            title={selectedSingleChannelId ? "Pull this location's posts and gallery photos from Google into Sayvors" : "Select a single location to import"}
            className="rounded-[8px] border border-ink/10 bg-white px-4 py-2.5 text-[13px] font-bold text-ink transition hover:bg-ink/[0.05] disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:bg-white/[0.04] dark:text-fog"
          >
            {importing ? "Importing…" : "Import from Google"}
          </button>
          <button
            type="button"
            onClick={() => void mediaQuery.refetch()}
            disabled={galleryLoading || targetChannelIds.length === 0}
            className="rounded-[8px] border border-ink/10 bg-white px-4 py-2.5 text-[13px] font-bold text-ink transition hover:bg-ink/[0.05] disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 dark:bg-white/[0.04] dark:text-fog"
          >
            {galleryLoading ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative">
          <select
            value={selectedId}
            onChange={(e) => { setSelectedId(e.target.value || ALL_BRANCHES); setSelectionMode(false); setSelected(new Set()); setPage(1); }}
            className="w-72 max-w-full appearance-none rounded-[8px] border border-ink/10 bg-white py-2.5 pl-4 pr-9 text-[13px] font-semibold text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/25 dark:bg-white/[0.04] dark:text-fog"
          >
            <option value={ALL_BRANCHES}>
              {locations.length > 0 ? `All locations (${locations.length})` : "All locations"}
            </option>
            {groups
              .map((g) => ({
                id: g.id,
                name: g.name,
                n: g.listing_ids.filter((id) => locations.some((l) => l.id === id)).length,
              }))
              .filter((g) => g.n > 0)
              .map((g) => (
                <option key={g.id} value={groupValue(g.id)}>
                  {g.name} ({g.n})
                </option>
              ))}
            {locations.map((l) => (
              <option key={l.channelId} value={l.channelId}>{l.name}</option>
            ))}
          </select>
          <svg className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink/65" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M6 9l6 6 6-6" strokeLinecap="round" strokeLinejoin="round" /></svg>
        </div>
        <div className="-mx-1 flex max-w-full gap-1.5 overflow-x-auto px-1 pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {CATEGORY_FILTERS.map((c) => {
            const count = c.value ? (categoryCounts.get(c.value) ?? 0) : items.length;
            const active = category === c.value;
            return (
              <button
                key={c.value || "all"}
                type="button"
                onClick={() => { setCategory(c.value); setPage(1); }}
                className={`shrink-0 whitespace-nowrap rounded-[8px] px-3.5 py-2 text-[12px] font-bold transition duration-200 active:scale-[0.97] ${active ? "bg-deep-violet text-white shadow-[0_10px_20px_-12px_rgba(61,29,110,0.9)]" : "bg-ink/[0.04] text-ink/65 hover:bg-ink/[0.08] dark:bg-white/[0.06] dark:text-fog/70"}`}
              >
                {c.label} <span className={active ? "opacity-80" : "opacity-60"}>({count})</span>
              </button>
            );
          })}
        </div>
      </div>

      {notice && (
        <div className={`flex items-start justify-between gap-3 rounded-[8px] px-4 py-3 text-[13px] font-medium ${notice.kind === "ok" ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300" : "border border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300"}`}>
          <p>{notice.text}</p>
          <button type="button" onClick={() => setNotice(null)} className="shrink-0 text-[16px] leading-none opacity-60 hover:opacity-100" aria-label="Dismiss">×</button>
        </div>
      )}
      {error && (
        <div className="flex items-center justify-between rounded-[8px] border border-red-500/40 bg-red-500/10 px-4 py-3 text-[13px] text-red-700 dark:text-red-300">
          <span>{error}</span>
          <button type="button" onClick={() => void mediaQuery.refetch()} className="rounded-[8px] border border-red-500/40 px-3 py-1 text-[12px] font-bold">Retry</button>
        </div>
      )}

      {galleryLoading && items.length === 0 ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-4">
          {Array.from({ length: 8 }).map((_, i) => <div key={i} className="aspect-[4/3] animate-pulse rounded-[8px] bg-ink/[0.06]" />)}
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center rounded-[8px] border border-dashed border-ink/15 bg-white p-12 text-center shadow-[0_18px_44px_-30px_rgba(61,29,110,0.45)]">
          <div className="flex h-14 w-14 items-center justify-center rounded-full bg-deep-violet/10 text-[24px]">📷</div>
          <h3 className="mt-4 text-[17px] font-bold text-ink">No live media found</h3>
          <p className="mt-1 max-w-sm text-[13px] text-ink/65">
            {category ? "No photos in this category for the selected location." : "Publish a photo to the gallery, profile or cover to see it here."}
          </p>
        </div>
      ) : (
        <>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-4">
          {pagedItems.map((m) => {
            const key = itemKey(m);
            const isSelected = selected.has(key);
            const isProfile = m.category === "PROFILE";
            const showLocation = targetChannelIds.length > 1 && m.locationName;
            return (
              <div
                key={key}
                className={`group relative overflow-hidden rounded-[8px] border bg-white shadow-[0_12px_28px_-20px_rgba(20,16,31,0.35)] transition hover:-translate-y-0.5 hover:shadow-[0_20px_40px_-22px_rgba(20,16,31,0.5)] ${isSelected ? "ring-2 ring-deep-violet" : "ring-1 ring-ink/[0.06]"} ${selectionMode ? "cursor-pointer" : ""}`}
                onClick={selectionMode ? () => setSelected((prev) => { const next = new Set(prev); if (next.has(key)) next.delete(key); else next.add(key); return next; }) : undefined}
                role={selectionMode ? "button" : undefined}
                tabIndex={selectionMode ? 0 : undefined}
                onKeyDown={selectionMode ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelected((prev) => { const next = new Set(prev); if (next.has(key)) next.delete(key); else next.add(key); return next; }); } } : undefined}
              >
                <div className="relative aspect-[4/3] overflow-hidden bg-ink/[0.04]">
                  {m.thumbnailUrl || m.googleUrl ? (
                    // eslint-disable-next-line @next/next/no-img-element -- Google-hosted media URLs vary
                    <img src={m.thumbnailUrl || m.googleUrl || ""} alt="" className="h-full w-full object-cover" loading="lazy" />
                  ) : (
                    <div className="flex h-full w-full items-center justify-center text-[32px] text-ink/65">🖼</div>
                  )}
                  {m.category && (
                    <span className="absolute left-2 top-2 rounded-full bg-black/60 px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-white">
                      {m.category === "COVER" ? "Banner" : m.category === "PROFILE" ? "Profile" : m.category.replace(/_/g, " ")}
                    </span>
                  )}
                  {selectionMode && (
                    <label className="absolute right-2 top-2 flex h-7 w-7 cursor-pointer items-center justify-center rounded-full bg-white/95 shadow ring-1 ring-ink/10" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={isSelected}
                        onChange={() => setSelected((prev) => {
                          const next = new Set(prev);
                          if (next.has(key)) next.delete(key); else next.add(key);
                          return next;
                        })}
                        className="h-4 w-4 accent-deep-violet"
                        aria-label="Select photo"
                      />
                    </label>
                  )}
                </div>
                <div className="space-y-1 p-3">
                  <p className="truncate text-[12.5px] font-bold text-ink dark:text-fog">
                    {m.category === "COVER" ? "Banner (Cover)" : m.category === "PROFILE" ? "Profile picture" : (m.category || "Media").replace(/_/g, " ")}
                  </p>
                  <p className="truncate text-[11px] text-ink/65 dark:text-fog/65">
                    {showLocation
                      ? m.locationName
                      : isProfile
                      ? (m.mediaFormat || "Photo")
                      : m.createTime
                      ? new Date(m.createTime).toLocaleString()
                      : (m.mediaFormat || "Photo")}
                  </p>
                </div>
                {!selectionMode && (
                  <div className="px-3 pb-3">
                    <button
                      type="button"
                      onClick={() => setConfirmRemove({ items: [{ name: m.name, channelId: m.channelId }] })}
                      className="w-full rounded-[8px] border border-red-200 bg-white px-3 py-1.5 text-[11.5px] font-bold text-red-600 transition hover:bg-red-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-red-400/40"
                    >
                      Remove from Google
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
        <div className="overflow-hidden rounded-[8px] border border-ink/10">
          <TablePagination
            total={items.length}
            page={safePage}
            pageSize={pageSize}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
            ariaLabel="Live on Google photos"
          />
        </div>
        </>
      )}

      {selectionMode && selected.size > 0 && (
        <div className="sticky bottom-3 z-10 mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-3 rounded-[8px] border border-ink/10 bg-white px-4 py-3 shadow-[0_24px_48px_-24px_rgba(20,16,31,0.6)]">
          <span className="text-[13px] font-bold text-ink">{selected.size} selected</span>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setConfirmRemove({ items: selectedItems.map((m) => ({ name: m.name, channelId: m.channelId })) })}
              disabled={removing}
              className="rounded-[8px] border border-red-300 bg-white px-4 py-2 text-[12px] font-bold text-red-600 transition hover:bg-red-50 disabled:opacity-50"
            >
              Remove ({selected.size})
            </button>
          </div>
        </div>
      )}

      {confirmRemove && (
        <Modal
          open
          onClose={() => { if (!removing) setConfirmRemove(null); }}
          title={confirmRemove.items.length === 1 ? gl.removeTitleOne : gl.removeTitleMany(confirmRemove.items.length)}
          subtitle={gl.removeSubtitle}
          busy={removing}
          width="max-w-[440px]"
        >
          <div className="space-y-4">
            <p className="text-[13px] text-ink/65">
              {confirmRemove.items.length === 1 ? gl.removeBodyOne : gl.removeBodyMany(confirmRemove.items.length)}
            </p>
            {removing && removeProgress ? (
              <p className="text-[12px] font-semibold text-ink/70" role="status">
                {gl.removingProgress(removeProgress.done, removeProgress.total)}
              </p>
            ) : null}
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button type="button" onClick={() => setConfirmRemove(null)} disabled={removing} className="rounded-[8px] border border-ink/10 bg-white px-5 py-2.5 text-[13px] font-bold text-ink transition hover:bg-ink/[0.05] disabled:opacity-50">{gl.keepThem}</button>
              <button type="button" onClick={() => void removeMany(confirmRemove.items)} disabled={removing} className="rounded-[8px] bg-red-600 px-5 py-2.5 text-[13px] font-bold text-white transition hover:bg-red-700 disabled:opacity-60">
                {removing && removeProgress ? gl.removingProgress(removeProgress.done, removeProgress.total) : gl.remove}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}