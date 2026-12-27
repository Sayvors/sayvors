"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Breadcrumbs from "@/components/Breadcrumbs";
import LogoLoader from "@/components/LogoLoader";
import { Switch } from "@/components/channels/ui";
import type { BellNotification } from "@/components/dashboard/NotificationsBell";
import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { queryKeys } from "@/lib/query-keys";
import {
  useMarkAllNotificationsRead,
  useMarkNotificationRead,
  useUpdateNotificationPref,
} from "@/lib/mutation-hooks";
import type { Dict } from "@/lib/i18n/en";

type NotifsDict = Dict["notifs"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

const TYPE_META: Record<string, { icon: string; tint: string }> = {
  sync_completed: { icon: "⟳", tint: "bg-sky-500/10 text-sky-600 dark:text-sky-300" },
  metrics_synced: { icon: "📈", tint: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" },
  sync_failed: { icon: "⚠", tint: "bg-red-500/10 text-red-600 dark:text-red-400" },
  review_pulled: { icon: "★", tint: "bg-amber-500/10 text-amber-600 dark:text-amber-300" },
  reply_posted: { icon: "✓", tint: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" },
  reply_failed: { icon: "!", tint: "bg-red-500/10 text-red-600 dark:text-red-400" },
  review_edited: { icon: "✎", tint: "bg-violet-500/10 text-deep-violet dark:text-violet-300" },
  review_ticket_created: { icon: "🎫", tint: "bg-red-50 text-red-600 dark:text-red-300" },
  review_ticket_updated: { icon: "✎", tint: "bg-violet-500/10 text-deep-violet dark:text-violet-300" },
  review_ticket_customer: { icon: "↩", tint: "bg-amber-500/10 text-amber-600 dark:text-amber-300" },
  post_scheduled: { icon: "🕑", tint: "bg-sky-500/10 text-sky-600 dark:text-sky-300" },
  post_published: { icon: "📝", tint: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" },
  post_failed: { icon: "!", tint: "bg-red-500/10 text-red-600 dark:text-red-400" },
  media_scheduled: { icon: "🕑", tint: "bg-sky-500/10 text-sky-600 dark:text-sky-300" },
  media_published: { icon: "📸", tint: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300" },
  media_failed: { icon: "!", tint: "bg-red-500/10 text-red-600 dark:text-red-400" },
  guard_change: { icon: "🛡", tint: "bg-amber-500/10 text-amber-600 dark:text-amber-300" },
  guard_threat: { icon: "🚨", tint: "bg-red-500/10 text-red-600 dark:text-red-400" },
  competitor_change: { icon: "↗", tint: "bg-amber-500/10 text-amber-600 dark:text-amber-300" },
};

function fullTime(iso: string, dateLocale: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(dateLocale, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function DetailRows({ n, d, fmt }: { n: BellNotification; d: NotifsDict; fmt: (n: number) => string }) {
  const data = n.data ?? {};
  const rows: [string, string][] = [];
  if (typeof data.listing === "string") rows.push([d.detailKeys.listing, data.listing]);
  if (typeof data.rating === "number") rows.push([d.detailKeys.rating, `${fmt(data.rating)} / ${fmt(5)}`]);
  if (typeof data.previous_rating === "number") rows.push([d.detailKeys.previous, `${fmt(data.previous_rating)} / ${fmt(5)}`]);
  if (typeof data.new_reviews === "number") rows.push([d.detailKeys.newReviews, fmt(data.new_reviews)]);
  if (typeof data.review_id === "string") rows.push([d.detailKeys.review, data.review_id.slice(-24)]);
  return rows.length === 0 ? null : (
    <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 rounded-lg bg-ink/[0.03] p-2.5 text-[11.5px] dark:bg-fog/[0.04]">
      {rows.map(([k, v]) => (
        <div key={k} className="flex gap-1.5">
          <dt className="shrink-0 font-semibold text-ink/65 dark:text-fog/65">{k}:</dt>
          <dd className="truncate text-ink/80 dark:text-fog/80">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const PREF_META = [
  { key: "messages" },
  { key: "leads" },
  { key: "tickets" },
] as const;
type PrefKey = (typeof PREF_META)[number]["key"];

/*
 * Live-toast preferences. Optimistic flip + PATCH; a failed save flips
 * back so the switch never lies about what the backend will honor.
 */
function NotificationPrefs() {
  const { t } = useI18n();
  const pf = t.notifs.prefs;
  const meta = {
    messages: { label: pf.messages, hint: pf.messagesHint },
    leads: { label: pf.leads, hint: pf.leadsHint },
    tickets: { label: pf.tickets, hint: pf.ticketsHint },
  } as const;
  const settingsQuery = useQuery({
    queryKey: queryKeys.notifications.settings(),
    queryFn: () => apiFetch("/api/v1/notifications/settings"),
  });
  const updatePref = useUpdateNotificationPref();
  const settings = (settingsQuery.data ?? {}) as Record<string, unknown>;
  const prefs: Record<PrefKey, boolean> = {
    messages: settings.messages !== false,
    leads: settings.leads !== false,
    tickets: settings.tickets !== false,
  };
  const loading = settingsQuery.isPending;

  async function toggle(key: PrefKey, value: boolean) {
    try {
      await updatePref.mutateAsync({ key, value });
    } catch {
      /* optimistic update rolls back in the mutation hook */
    }
  }

  return (
    <div className="team-ui rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
      <p className="text-[11px] font-bold uppercase tracking-wide text-[var(--ui-ink-2)]">
        {pf.title}
      </p>
      <div className="mt-3 space-y-3.5">
        {loading ? (
          PREF_META.map((m) => (
            <div key={m.key} className="flex items-center justify-between gap-4">
              <div className="min-w-0">
                <p className="text-[13px] font-semibold text-[var(--ui-text)]">{meta[m.key].label}</p>
                <p className="mt-0.5 text-[11.5px] leading-snug text-[var(--ui-ink-2)]">{meta[m.key].hint}</p>
              </div>
              <span className="h-6 w-10 rounded-full border border-[var(--ui-line-strong)] animate-pulse" />
            </div>
          ))
        ) : (
          PREF_META.map((m) => (
            <div key={m.key} className="flex items-center justify-between gap-4">
              <div className="min-w-0">
                <p className="text-[13px] font-semibold text-[var(--ui-text)]">{meta[m.key].label}</p>
                <p className="mt-0.5 text-[11.5px] leading-snug text-[var(--ui-ink-2)]">{meta[m.key].hint}</p>
              </div>
              <Switch
                checked={prefs[m.key]}
                disabled={updatePref.isPending}
                onChange={(v) => void toggle(m.key, v)}
                label=""
              />
            </div>
          ))
        )}
      </div>
    </div>
  );
}

export default function NotificationsPage() {
  const router = useRouter();
  const { t, locale } = useI18n();
  const nt = t.notifs;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const typeLabel = (type: string) =>
    (nt.types as Record<string, string>)[type] ?? type;
  const catLabel = (c: string) =>
    c === "all" ? nt.cats.all : c === "syncs" ? nt.cats.syncs : c === "reviews" ? nt.cats.reviews : c === "replies" ? nt.cats.replies : c === "guard" ? nt.cats.guard : c;
  const filterLabel = (f: string) => (f === "all" ? nt.cats.all : nt.cats.unread);
  const [filter, setFilter] = useState<"all" | "unread">("all");
  const [category, setCategory] = useState<"all" | "syncs" | "reviews" | "replies" | "guard">("all");
  const readOne = useMarkNotificationRead();
  const readAll = useMarkAllNotificationsRead();

  const categoriesQuery = useQuery({
    queryKey: queryKeys.notifications.categories(),
    queryFn: () => apiFetch("/api/v1/notifications/categories"),
  });
  const catCounts = (categoriesQuery.data?.categories ?? {}) as Record<
    string,
    { total: number; unread: number }
  >;

  const listQuery = useInfiniteQuery<{
    items?: BellNotification[];
    total?: number;
    unread?: number;
  }>({
    queryKey: queryKeys.notifications.list(filter, category),
    queryFn: ({ pageParam }) =>
      apiFetch(
        `/api/v1/notifications?limit=30&offset=${pageParam}${filter === "unread" ? "&unread_only=true" : ""}${category === "all" ? "" : `&category=${category}`}`,
      ),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const next = allPages.length * 30;
      return next < (lastPage.total ?? 0) ? next : undefined;
    },
  });

  const items = listQuery.data?.pages.flatMap((page) => page.items ?? []) ?? [];
  const total = listQuery.data?.pages[0]?.total ?? 0;
  const unread = listQuery.data?.pages[0]?.unread ?? 0;
  const loading = listQuery.isPending;
  const loadingMore = listQuery.isFetchingNextPage;

  async function openItem(n: BellNotification) {
    if (!n.read_at) {
      try {
        await readOne.mutateAsync(n.id);
      } catch {
        /* invalidation restores the truth on the next fetch */
      }
    }
    if (n.href) router.push(n.href);
  }

  async function markAllRead() {
    try {
      await readAll.mutateAsync();
    } catch {
      /* invalidation restores the truth on the next fetch */
    }
  }

  return (
    <div className="h-full overflow-y-auto px-4 py-4 sm:px-6 sm:py-6">
      <div className="w-full space-y-4">
        <div>
          <Breadcrumbs items={[{ label: nt.crumbs }]} />
          <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
            <div>
              <h1 className="text-[20px] font-bold text-ink dark:text-fog">{nt.title}</h1>
              <p className="mt-0.5 text-[13px] text-ink/65 dark:text-fog/65">
                {total === 0
                  ? nt.subEmpty
                  : <>{fill(nt.subTotal, { n: fmt(total) })}{unread > 0 ? fill(nt.subUnread, { n: fmt(unread) }) : ""}</>}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <div className="flex rounded-lg bg-ink/[0.04] p-0.5 dark:bg-fog/[0.06]">
                {(["all", "syncs", "reviews", "replies", "guard"] as const).map((c) => {
                  const unreadN = catCounts[c]?.unread ?? 0;
                  return (
                    <button
                      key={c}
                      onClick={() => setCategory(c)}
                      className={`relative rounded-[8px] px-3 py-1.5 text-[12px] font-semibold capitalize outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
                        category === c ? "bg-white text-ink shadow-sm dark:bg-ink dark:text-fog" : "text-ink/65 dark:text-fog/65"
                      }`}
                    >
                      {catLabel(c)}
                      {unreadN > 0 && (
                        <span className="ml-1.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[9px] font-bold tabular-nums text-white">
                          {unreadN > 99 ? "99+" : fmt(unreadN)}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
              <div className="flex rounded-lg bg-ink/[0.04] p-0.5 dark:bg-fog/[0.06]">
                {(["all", "unread"] as const).map((f) => (
                  <button
                    key={f}
                    onClick={() => setFilter(f)}
                    className={`rounded-[8px] px-3 py-1.5 text-[12px] font-semibold capitalize outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
                      filter === f ? "bg-white text-ink shadow-sm dark:bg-ink dark:text-fog" : "text-ink/65 dark:text-fog/65"
                    }`}
                  >
                    {filterLabel(f)}
                  </button>
                ))}
              </div>
              {unread > 0 && (
                <button
                  onClick={() => void markAllRead()}
                  className="rounded-lg px-2.5 py-1.5 text-[12px] font-semibold text-deep-violet outline-none transition hover:bg-deep-violet/[0.06] focus-visible:ring-2 focus-visible:ring-deep-violet/40"
                >
                  {nt.markAll}
                </button>
              )}
            </div>
          </div>
        </div>

        <NotificationPrefs />

        {listQuery.isError ? (
          <div className="rounded-[8px] border border-red-200 bg-white/80 p-10 text-center dark:bg-ink/40">
            <p className="text-[13px] font-semibold text-red-600">{nt.loadFailed}</p>
            <button
              onClick={() => void listQuery.refetch()}
              className="mt-3 rounded-[8px] bg-ink px-4 py-2 text-[12px] font-bold text-white dark:bg-fog dark:text-ink"
            >
              {nt.retry}
            </button>
          </div>
        ) : loading ? (
          <div className="flex items-center justify-center py-16">
            <LogoLoader size={28} />
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-[8px] border-2 border-white bg-white/80 p-10 text-center backdrop-blur-sm">
            <p className="text-[14px] font-semibold text-ink/70 dark:text-fog/70">
              {filter === "unread" ? nt.emptyUnreadTitle : nt.emptyTitle}
            </p>
            <p className="mt-1 text-[12px] text-ink/65 dark:text-fog/65">
              {filter === "unread" ? nt.emptyUnreadBody : nt.emptyBody}
            </p>
          </div>
        ) : (
          <div className="overflow-hidden rounded-[8px] border-2 border-white bg-white/80 backdrop-blur-sm">
            {items.map((n) => {
              const meta = TYPE_META[n.type];
              const label = meta ? typeLabel(n.type) : n.type;
              const tint = meta?.tint ?? "bg-ink/[0.05] text-ink/65";
              const icon = meta?.icon ?? "•";
              return (
                <div key={n.id}>
                  <button
                    onClick={() => void openItem(n)}
                    className={`flex w-full items-start gap-3 px-4 py-3.5 text-left outline-none transition hover:bg-deep-violet/[0.03] focus-visible:bg-deep-violet/[0.03] ${
                      n.read_at ? "" : "bg-deep-violet/[0.025]"
                    }`}
                  >
                    <span aria-hidden className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] text-[15px] font-bold ${tint}`}>
                      {icon}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                        <span className="text-[13px] font-bold text-ink dark:text-fog">{n.title}</span>
                        <span className="rounded-full bg-ink/[0.05] px-1.5 py-px text-[9px] font-bold uppercase tracking-wide text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65">
                          {label}
                        </span>
                        {!n.read_at && <span aria-label={nt.unreadAria} className="h-2 w-2 rounded-full bg-deep-violet" />}
                      </span>
                      {n.body && (
                        <span className="mt-1 block text-[12.5px] leading-relaxed text-ink/65 dark:text-fog/65">
                          {n.body}
                        </span>
                      )}
                      <DetailRows n={n} d={nt} fmt={fmt} />
                      <span className="mt-1.5 block text-[10.5px] text-ink/65 dark:text-fog/65">
                        {fullTime(n.created_at, dateLocale)}
                        {n.href ? nt.tapToOpen : ""}
                      </span>
                    </span>
                  </button>
                  <hr className="border-ink/[0.06] dark:border-fog/[0.06]" />
                </div>
              );
            })}
          </div>
        )}

        {!loading && items.length > 0 && items.length < total && (
          <div className="flex justify-center">
            <button
              onClick={() => void listQuery.fetchNextPage()}
              disabled={loadingMore || !listQuery.hasNextPage}
              className="rounded-[8px] bg-ink/[0.04] px-4 py-2 text-[12.5px] font-semibold text-ink/60 outline-none transition hover:bg-ink/[0.07] focus-visible:ring-2 focus-visible:ring-deep-violet/40 disabled:opacity-50 dark:bg-fog/[0.06] dark:text-fog/60"
            >
              {loadingMore ? nt.loading : fill(nt.loadMore, { n: fmt(total - items.length) })}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
