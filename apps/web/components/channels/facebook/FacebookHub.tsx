"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { apiFetch } from "@/lib/api-rag";
import { fetchMetaAssets, type MetaAsset } from "@/lib/api-meta";
import PlatformMark from "@/components/channels/PlatformMark";
import CommentsTab from "./CommentsTab";
import MessagesTab from "./MessagesTab";
import PostsTab from "./PostsTab";
import ProfileTab from "./ProfileTab";
import FacebookSettings from "./FacebookSettings";
import { EmptyState, ErrorPanel, SkeletonRows } from "./ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * Facebook Page hub.
 *
 * The shell is app chrome, not a document: a sticky header carries the
 * connected Page, its live state and the four sections, so scrolling a long
 * feed never leaves the tenant unsure which Page they are on or where they
 * are. Content sits in one 1024px column — a full-width feed on a wide
 * monitor made every post a scan across the whole screen.
 *
 * Tabs are a segmented bar rather than an underline: the active section is a
 * white tile on a sunken track, so it reads without relying on colour alone,
 * and each tab carries a glyph so the bar can be scanned by shape.
 *
 * Everything here acts on the tenant's OWN Page — their posts, the comments
 * people leave on those posts, the messages people send it. Nothing
 * auto-posts; publishing is a button.
 */

type Tab = "profile" | "messages" | "posts" | "comments" | "settings";

const TAB_ORDER: Tab[] = ["profile", "messages", "posts", "comments", "settings"];

/* Stroke glyphs, one per section: profile, messages, posts, comments, settings. */
const TAB_ICON: Record<Tab, ReactNode> = {
  profile: (
    <>
      <path d="M12 11.5a3.75 3.75 0 100-7.5 3.75 3.75 0 000 7.5Z" />
      <path d="M4.75 19.5c0-3.1 3.25-5.5 7.25-5.5s7.25 2.4 7.25 5.5" />
    </>
  ),
  messages: <path d="M4.5 5.5h15v10H9l-4.5 3.5v-13.5Z" />,
  posts: (
    <>
      <path d="M5 7.5h14" />
      <path d="M5 12h14" />
      <path d="M5 16.5h9" />
    </>
  ),
  comments: (
    <path d="M20.5 11.75a7.25 7.25 0 01-10.6 6.45L4.5 19.75l1.55-4.4A7.25 7.25 0 1120.5 11.75Z" />
  ),
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2.75v2.5M12 18.75v2.5M21.25 12h-2.5M5.25 12h-2.5M18.54 5.46l-1.77 1.77M7.23 16.77l-1.77 1.77M18.54 18.54l-1.77-1.77M7.23 7.23L5.46 5.46" />
    </>
  ),
};

function TabGlyph({ tab }: { tab: Tab }) {
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {TAB_ICON[tab]}
    </svg>
  );
}

const HEADER_BTN =
  "ui-btn bg-[var(--ui-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--ui-text)]";

export default function FacebookHub() {
  const { t } = useI18n();
  const h = t.channelHub;
  const [tab, setTab] = useState<Tab>("profile");
  const [assets, setAssets] = useState<MetaAsset[] | null>(null);
  const [channels, setChannels] = useState<{ id: string; platform_user_id: string }[]>([]);
  const [selected, setSelected] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  // The retry button owns the synchronous reset; the effect's async block
  // owns everything after the await.
  const retry = useCallback(() => {
    setAssets(null);
    setError(null);
    setReload((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [data, channelData] = await Promise.all([
          fetchMetaAssets("facebook"),
          apiFetch("/api/v1/channels?limit=100").catch(() => ({ channels: [] })),
        ]);
        if (!cancelled) {
          const fbChannels = (
            (channelData.channels ?? []) as {
              id: string;
              platform: string;
              platform_user_id: string;
            }[]
          ).filter((c) => c.platform === "facebook");
          setChannels(fbChannels);
          const active = (data.assets ?? []).filter(
            (a) => a.active && a.asset_type === "page"
          );
          // What is CONNECTED is the truth: a working Page channel can exist
          // while asset discovery returns nothing.
          const list: MetaAsset[] =
            active.length > 0
              ? active
              : fbChannels.map((c) => ({
                  id: c.id,
                  external_asset_id: c.platform_user_id,
                  name: c.platform_user_id,
                  username: null,
                  active: true,
                  asset_type: "page",
                }) as unknown as MetaAsset);
          setAssets(list);
          setError(null);
          setSelected((i) => Math.min(i, Math.max(0, list.length - 1)));
        }
      } catch {
        if (!cancelled) setError(h.facebook.loadError);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [h, reload]);

  const page =
    assets && assets.length > 0 ? assets[Math.min(selected, assets.length - 1)] : null;
  const channelId =
    page
      ? channels.find((c) => c.platform_user_id === page.external_asset_id)?.id ?? null
      : null;

  return (
    <div className="team-ui h-full overflow-y-auto">
      <header className="sticky top-0 z-20 border-b border-[var(--ui-line)] bg-[var(--ui-surface)]">
        <div className="mx-auto w-full max-w-5xl px-4 pt-4 sm:px-6">
          <div className="flex flex-wrap items-center gap-3">
            <span
              aria-hidden
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
            >
              <PlatformMark platform="facebook" size={24} />
            </span>

            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                <h1 className="truncate text-[17px] font-bold leading-tight text-[var(--ui-text)]">
                  {page?.name || "Facebook"}
                </h1>
                {page && (
                  <span className="ui-chip gap-1.5 px-2 py-0.5 text-[11px] font-semibold text-[var(--ui-text)]">
                    <span
                      aria-hidden
                      className="h-1.5 w-1.5 rounded-full bg-emerald-500"
                    />
                    {h.chanSettings.connected}
                  </span>
                )}
              </div>
              <p className="mt-0.5 truncate text-[12.5px] leading-snug text-[var(--ui-ink-2)]">
                {page ? h.facebook.subtitle : h.facebook.loading}
              </p>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Link
                href="/dashboard/channels/inbox"
                className={`${HEADER_BTN} rounded-[8px]`}
              >
                {h.facebook.openInbox}
              </Link>
              {page?.external_asset_id && (
                <a
                  href={`https://facebook.com/${page.external_asset_id}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={HEADER_BTN}
                >
                  facebook.com ↗
                </a>
              )}
            </div>
          </div>

          {assets && assets.length > 1 && (
            <div
              className="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:px-0"
              role="tablist"
              aria-label={h.facebook.pagesAria}
            >
              {assets.map((a, i) => (
                <button
                  key={a.id}
                  type="button"
                  role="tab"
                  aria-selected={i === selected}
                  onClick={() => setSelected(i)}
                  className={`ui-chip shrink-0 px-3 py-1.5 text-[12px] font-semibold transition ${
                    i === selected
                      ? "border-[var(--ui-ink)] bg-[var(--ui-ink)] text-[var(--ui-on-ink)]"
                      : "bg-[var(--ui-surface)] text-[var(--ui-text)] hover:bg-[var(--ui-sunken)]"
                  }`}
                >
                  {a.name || a.external_asset_id}
                </button>
              ))}
            </div>
          )}

          {page && (
            <nav
              aria-label={h.facebook.sectionsAria}
              className="-mx-4 mt-3 overflow-x-auto px-4 pb-3 sm:mx-0 sm:px-0"
            >
              <ul className="flex min-w-max gap-1 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)] p-1">
                {TAB_ORDER.map((tabKey) => (
                  <li key={tabKey}>
                    <button
                      type="button"
                      onClick={() => setTab(tabKey)}
                      aria-current={tab === tabKey ? "page" : undefined}
                      className={`flex items-center gap-1.5 rounded-[6px] px-3 py-2 text-[13px] font-semibold transition ${
                        tab === tabKey
                          ? "bg-[var(--ui-surface)] text-[var(--ui-text)] shadow-[0_1px_2px_rgba(61,29,110,0.16)]"
                          : "text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
                      }`}
                    >
                      <TabGlyph tab={tabKey} />
                      {h.tabs[tabKey]}
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
          )}
        </div>
      </header>

      <main className="mx-auto w-full max-w-5xl px-4 pb-24 pt-5 sm:px-6">
        {error && (
          <ErrorPanel message={error} onRetry={retry} retryLabel={h.facebook.retry} />
        )}

        {!error && assets === null && (
          <SkeletonRows count={3} height="h-24" label={h.facebook.loading} />
        )}

        {!error && assets !== null && assets.length === 0 && (
          <EmptyState
            icon={<PlatformMark platform="facebook" size={26} />}
            title={h.facebook.emptyTitle}
            body={h.facebook.emptyBody}
            action={
              <Link
                href="/dashboard/channels/facebook/connect"
                className="inline-block rounded-[8px] bg-[var(--ui-ink)] px-4 py-2.5 text-[12px] font-bold text-[var(--ui-on-ink)] transition hover:opacity-90 active:translate-y-[1px]"
              >
                Facebook ↗
              </Link>
            }
          />
        )}

        {!error && page && tab === "profile" && <ProfileTab asset={page} />}
        {!error && page && tab === "messages" && <MessagesTab />}
        {!error && page && tab === "posts" && (
          <PostsTab pageId={page.external_asset_id} pageName={page.name} />
        )}
        {!error && page && tab === "comments" && (
          <CommentsTab pageId={page.external_asset_id} pageName={page.name} />
        )}
        {!error && page && tab === "settings" && (
          <FacebookSettings
            pageId={page.external_asset_id}
            pageName={page.name}
            channelId={channelId}
            onOpenComments={() => setTab("comments")}
          />
        )}
      </main>
    </div>
  );
}
