"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import {
  fetchInstagramProfile,
  fetchMetaAssets,
  type InstagramProfile,
  type MetaAsset,
} from "@/lib/api-meta";
import { apiFetch } from "@/lib/api-rag";
import PlatformMark from "@/components/channels/PlatformMark";
import AudienceTab from "./AudienceTab";
import AutomationSettings from "./AutomationSettings";
import CommentsTab from "./CommentsTab";
import PostComposer from "./PostComposer";
import PostsGrid from "./PostsGrid";
import StoriesStrip from "./StoriesStrip";
import LeadsTab from "./LeadsTab";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * Instagram hub.
 *
 * Tabs are the shell the rest of Instagram slots into; only Profile is live
 * today. Nothing here is editable on purpose: Meta's IG User reference states
 * updating a profile is not supported, so a save button would only ever 400 and
 * lose the tenant's edits. Sayvors-side overrides are the honest alternative
 * and are a separate feature.
 *
 * Design: the locked three-colour system (#000 ink, #FFF surfaces, #F5F5F5
 * page), hairlines for depth, no gradients and no blur.
 */

const INK = "text-[var(--ui-text)]";
const INK2 = "text-[var(--ui-ink-2)]";

const PANEL = "ui-panel bg-[var(--ui-surface)] p-6";
const FIELD_LABEL = "text-[12px] font-semibold text-[var(--ui-ink-2)]";
const VALUE = "mt-1 text-[13px] text-[var(--ui-text)]";
const HAIRLINE = "border-b border-[var(--ui-line)] pb-4";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

type Tab = "profile" | "audience" | "leads" | "posts" | "comments" | "settings";

const TAB_ORDER: { key: Tab; live: boolean }[] = [
  { key: "profile", live: true },
  { key: "audience", live: true },
  { key: "leads", live: true },
  { key: "posts", live: true },
  { key: "comments", live: true },
  { key: "settings", live: true },
];

/* Stroke glyphs, one per section, so the bar reads by shape as well as text. */
function TabGlyph({ tab }: { tab: Tab }) {
  const paths: Record<Tab, ReactNode> = {
    profile: (
      <>
        <path d="M12 11.5a3.75 3.75 0 100-7.5 3.75 3.75 0 000 7.5Z" />
        <path d="M4.75 19.5c0-3.1 3.25-5.5 7.25-5.5s7.25 2.4 7.25 5.5" />
      </>
    ),
    audience: (
      <>
        <circle cx="9" cy="9" r="3" />
        <path d="M3.5 19c0-2.8 2.5-4.5 5.5-4.5s5.5 1.7 5.5 4.5" />
        <path d="M15.5 6.2a3 3 0 010 5.6M17 14.8c2 .6 3.5 2 3.5 4.2" />
      </>
    ),
    leads: (
      <>
        <circle cx="12" cy="12" r="7.5" />
        <circle cx="12" cy="12" r="3" />
      </>
    ),
    posts: (
      <>
        <rect x="4" y="4" width="16" height="16" rx="2.5" />
        <path d="M4 15l4.5-4.5 4 4L15.5 11l4.5 4.5" />
        <circle cx="9.5" cy="8.5" r="1.2" />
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
      {paths[tab]}
    </svg>
  );
}

function Row({ label, value, href }: { label: string; value: string; href?: string }) {
  return (
    <div className={HAIRLINE}>
      <p className={FIELD_LABEL}>{label}</p>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className={`mt-1 inline-block text-[13px] text-[var(--ui-text)] underline underline-offset-2`}
        >
          {value}
        </a>
      ) : (
        <p className={`${VALUE} break-words`}>{value}</p>
      )}
    </div>
  );
}

function Counter({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)] px-4 py-3">
      <p className="font-display text-[20px] font-bold tabular-nums text-[var(--ui-text)]">
        {value}
      </p>
      <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">{label}</p>
    </div>
  );
}

function ProfileTab({ asset }: { asset: MetaAsset }) {
  const { t, locale } = useI18n();
  const g = t.channelHub.instagram;
  const fmtNum = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const when = (value: string) =>
    new Date(value).toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US");
  const [profile, setProfile] = useState<InstagramProfile | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // Bumping this re-runs the single fetch effect below; the button owns the
  // spinner so a manual refresh never blanks the page.
  const [refreshKey, setRefreshKey] = useState(0);

  // One fetch, owned by the effect with a cancel flag — the same shape the
  // dashboard sidebar uses. No state changes synchronously during mount.
  useEffect(() => {
    let cancelled = false;
    // Manual refreshes (refreshKey > 0) bypass the server's redis cache —
    // a Refresh button that serves a 5-minute-old copy would be a lie.
    fetchInstagramProfile(
      asset.external_asset_id,
      refreshKey > 0 ? { refresh: true } : undefined
    ).then(
      (data) => {
        if (!cancelled) {
          setProfile(data);
          setError(null);
          setLoading(false);
        }
      },
      (e: unknown) => {
        if (!cancelled) {
          setProfile(null);
          setError(e instanceof Error ? e.message : g.profileError);
          setLoading(false);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [asset.external_asset_id, refreshKey]);

  const refresh = () => {
    setProfile(null);
    setError(null);
    setLoading(true);
    setRefreshKey((k) => k + 1);
  };

  const handle = profile?.username ? `https://instagram.com/${profile.username}` : undefined;

  return (
    <div className="space-y-6">
      <section className={PANEL}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h3 className="text-[15px] font-semibold text-[var(--ui-text)]">{g.account}</h3>
          <div className="flex items-center gap-2">
            {profile?.stale && (
              <span className="rounded-[8px] bg-[var(--ui-ink)] px-3 py-1 text-[12px] font-bold text-[var(--ui-on-ink)]">
                {g.cached}
              </span>
            )}
            <button
              type="button"
              onClick={refresh}
              disabled={loading}
              className="ui-btn rounded-lg bg-[var(--ui-surface)] px-4 py-2.5 text-[12px] font-semibold text-[var(--ui-text)]"
            >
              {loading ? g.refreshing : g.refresh}
            </button>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-[8px] border border-[var(--ui-ink)] bg-[var(--ui-sunken)] p-4"
          >
            <p className="text-[13px] font-bold text-[var(--ui-text)]">{error}</p>
            <button
              type="button"
              onClick={refresh}
              className="ui-btn mt-3 rounded-lg bg-[var(--ui-surface)] px-4 py-2.5 text-[12px] font-semibold text-[var(--ui-text)]"
            >
              {g.retry}
            </button>
          </div>
        )}

        {profile?.stale && !error && (
          <p className="mt-4 rounded-[8px] bg-[var(--ui-sunken)] p-3 text-[12px] text-[var(--ui-ink-2)]">
            {g.staleNote}
            {profile.synced_at ? ` ${fill(g.savedAt, { when: when(profile.synced_at) })}` : ""}
          </p>
        )}

        <div className="mt-5 flex items-start gap-4">
          {profile?.profile_picture_url ? (
            <Image
              src={profile.profile_picture_url}
              alt=""
              width={72}
              height={72}
              className="h-[72px] w-[72px] shrink-0 rounded-full border border-[var(--ui-line)] object-cover"
              unoptimized
            />
          ) : (
            <span
              aria-hidden
              className="flex h-[72px] w-[72px] shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
            >
              <PlatformMark platform="instagram" size={32} />
            </span>
          )}
          <div className="min-w-0">
            <p className="text-[17px] font-bold text-[var(--ui-text)]">
              {profile?.name || (loading ? g.profileLoading : g.notAvailable)}
            </p>
            <p className="mt-0.5 text-[13px] text-[var(--ui-ink-2)]">
              {profile?.username ? `@${profile.username}` : "—"}
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              {profile?.status && (
                <span className="rounded-[8px] bg-[var(--ui-sunken)] px-3 py-1 text-[12px] font-semibold text-[var(--ui-text)]">
                  {profile.status === "connected" ? g.connected : profile.status}
                </span>
              )}
              {profile?.eligibility && (
                <span className="rounded-[8px] border border-[var(--ui-line)] px-3 py-1 text-[12px] text-[var(--ui-ink-2)]">
                  {profile.eligibility}
                </span>
              )}
              {profile?.parent_page_name && (
                <span className="rounded-[8px] border border-[var(--ui-line)] px-3 py-1 text-[12px] text-[var(--ui-ink-2)]">
                  {fill(g.via, { name: profile.parent_page_name })}
                </span>
              )}
            </div>
          </div>
        </div>
      </section>

      <section className={PANEL}>
        <h3 className="text-[15px] font-semibold text-[var(--ui-text)]">{g.details}</h3>
        <p className="mt-1 text-[12px] text-[var(--ui-ink-2)]">
          {g.detailsBody}
        </p>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <Row label={g.username} value={profile?.username ? `@${profile.username}` : "—"} />
          <Row
            label={g.website}
            value={profile?.website || "—"}
            {...(profile?.website ? { href: profile.website } : {})}
          />
          <div className="sm:col-span-2">
            <Row label={g.bio} value={profile?.biography || "—"} />
          </div>
          <Row
            label={g.openIn}
            value={handle ? g.viewProfile : "—"}
            {...(handle ? { href: handle } : {})}
          />
        </div>
      </section>

      {profile && (
        <section className={PANEL}>
          <h3 className="text-[15px] font-semibold text-[var(--ui-text)]">{g.audience}</h3>
          <div className="mt-4 grid gap-3 sm:grid-cols-3">
            <Counter label={g.followers} value={fmtNum(profile.followers_count)} />
            <Counter label={g.following} value={fmtNum(profile.follows_count)} />
            <Counter label={g.posts} value={fmtNum(profile.media_count)} />
          </div>
        </section>
      )}

      <section className={PANEL}>
        <h3 className="text-[15px] font-semibold text-[var(--ui-text)]">{g.posts}</h3>
        <p className="mt-1 text-[12px] text-[var(--ui-ink-2)]">
          {g.postsBody}
        </p>
        <div className="mt-4 space-y-5">
          <StoriesStrip igId={asset.external_asset_id} />
          <PostsGrid
            igId={asset.external_asset_id}
            accountUsername={profile?.username ?? asset.username}
          />
        </div>
      </section>
    </div>
  );
}

/*
 * The posts tab: the composer on top, the feed below. Publishing bumps a
 * version counter that remounts the grid — its fetch is mount-owned, so a
 * fresh post shows up without the tenant hunting for a refresh button.
 */
function PostsTab({ igId, accountUsername }: { igId: string; accountUsername?: string | null }) {
  const { t } = useI18n();
  const g = t.channelHub.instagram;
  const [version, setVersion] = useState(0);
  return (
    <section className={PANEL}>
      <h3 className={`text-[15px] font-semibold ${INK}`}>{g.posts}</h3>
      <p className="mt-1 text-[12px] text-[var(--ui-ink-2)]">
        {g.postsTabBody}
      </p>
      <div className="mt-4 space-y-5">
        <PostComposer
          igId={igId}
          accountUsername={accountUsername}
          onPublished={() => setVersion((v) => v + 1)}
        />
        <PostsGrid
          key={version}
          igId={igId}
          accountUsername={accountUsername}
        />
      </div>
    </section>
  );
}

const HEADER_BTN =
  "ui-btn bg-[var(--ui-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--ui-text)]";

export default function InstagramHub() {
  const { t } = useI18n();
  const h = t.channelHub;
  const [tab, setTab] = useState<Tab>("profile");
  const [assets, setAssets] = useState<MetaAsset[] | null>(null);
  const [channels, setChannels] = useState<{ id: string; platform_user_id: string }[]>([]);
  const [selected, setSelected] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  // The retry button owns the synchronous reset; the effect owns the rest.
  const retry = () => {
    setAssets(null);
    setError(null);
    setReload((n) => n + 1);
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [data, channelData] = await Promise.all([
          fetchMetaAssets("instagram"),
          apiFetch("/api/v1/channels?limit=100").catch(() => ({ channels: [] })),
        ]);
        if (cancelled) return;
        const igChannels = (
          (channelData.channels ?? []) as {
            id: string;
            platform: string;
            platform_user_id: string;
            display_name: string | null;
          }[]
        ).filter((c) => c.platform === "instagram");
        setChannels(igChannels);
        const active = (data.assets ?? []).filter((a) => a.active);
        // What is CONNECTED is the source of truth: a working IG channel can
        // exist while asset discovery returns nothing (Page-linked accounts),
        // and the hub used to say "no account" in exactly that case.
        const list: MetaAsset[] =
          active.length > 0
            ? active
            : igChannels.map((c) => ({
                id: c.id,
                external_asset_id: c.platform_user_id,
                username: c.display_name,
                name: c.display_name,
                active: true,
              }) as unknown as MetaAsset);
        setAssets(list);
        setSelected((i) => Math.min(i, Math.max(0, list.length - 1)));
      } catch {
        if (!cancelled) setError(h.instagram.loadError);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [h, reload]);
  const account = assets && assets.length > 0 ? assets[Math.min(selected, assets.length - 1)] : null;
  const channelId =
    account
      ? channels.find((c) => c.platform_user_id === account.external_asset_id)?.id ?? null
      : null;

  return (
    <div className="team-ui h-full overflow-y-auto">
      <header className="sticky top-0 z-20 border-b border-[var(--ui-line)] bg-[var(--ui-surface)]">
        <div className="mx-auto w-full max-w-5xl px-4 pt-4 sm:px-6">
          <div className="flex flex-wrap items-center gap-3">
            <span
              aria-hidden
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
            >
              <PlatformMark platform="instagram" size={24} />
            </span>

            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                <h1 className="truncate text-[17px] font-bold leading-tight text-[var(--ui-text)]">
                  {account ? `@${account.username || account.external_asset_id}` : "Instagram"}
                </h1>
                {account && (
                  <span className="ui-chip gap-1.5 px-2 py-0.5 text-[11px] font-semibold text-[var(--ui-text)]">
                    <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                    {h.chanSettings.connected}
                  </span>
                )}
              </div>
              <p className="mt-0.5 truncate text-[12.5px] leading-snug text-[var(--ui-ink-2)]">
                {account ? h.instagram.subtitle : h.instagram.loading}
              </p>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Link href="/dashboard/channels/inbox" className={HEADER_BTN}>
                {t.nav.inbox}
              </Link>
              {account?.username && (
                <a
                  href={`https://instagram.com/${account.username}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={HEADER_BTN}
                >
                  instagram.com ↗
                </a>
              )}
            </div>
          </div>

          {assets && assets.length > 1 && (
            <div
              className="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:px-0"
              role="tablist"
              aria-label={h.instagram.accountsAria}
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
                  @{a.username || a.name || a.external_asset_id}
                </button>
              ))}
            </div>
          )}

          {account && (
            <nav
              aria-label={h.instagram.sectionsAria}
              className="-mx-4 mt-3 overflow-x-auto px-4 pb-3 sm:mx-0 sm:px-0"
            >
              <ul className="flex min-w-max gap-1 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)] p-1">
                {TAB_ORDER.map((tabDef) => (
                  <li key={tabDef.key}>
                    <button
                      type="button"
                      onClick={() => setTab(tabDef.key)}
                      aria-current={tab === tabDef.key ? "page" : undefined}
                      className={`flex items-center gap-1.5 rounded-[6px] px-3 py-2 text-[13px] font-semibold transition ${
                        tab === tabDef.key
                          ? "bg-[var(--ui-surface)] text-[var(--ui-text)] shadow-[0_1px_2px_rgba(61,29,110,0.16)]"
                          : "text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
                      }`}
                    >
                      <TabGlyph tab={tabDef.key} />
                      {h.tabs[tabDef.key]}
                      {!tabDef.live && (
                        <span className="text-[10px] font-normal">{h.soon}</span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
          )}
        </div>
      </header>

      <div className="mx-auto w-full max-w-5xl px-4 pb-24 pt-5 sm:px-6">
        {error && (
          <div role="alert" className="rounded-[8px] border border-red-200 bg-red-50 p-4">
            <p className="text-[13px] font-bold text-red-700">{error}</p>
            <button
              type="button"
              onClick={retry}
              className="mt-3 rounded-[8px] bg-[var(--ui-ink)] px-4 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)]"
            >
              {h.instagram.comments.retry}
            </button>
          </div>
        )}

        {!error && assets === null && (
          <div className="space-y-2" aria-hidden>
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-24 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
            ))}
          </div>
        )}

        {!error && assets !== null && assets.length === 0 && (
          <div className={`${PANEL} text-center`}>
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[var(--ui-sunken)]">
              <PlatformMark platform="instagram" size={26} />
            </div>
            <h3 className={`mt-3 text-[15px] font-semibold ${INK}`}>{h.instagram.emptyTitle}</h3>
            <p className={`mx-auto mt-1 max-w-sm text-[13px] ${INK2}`}>
              {h.instagram.emptyBody}
            </p>
            <Link
              href="/dashboard/channels/instagram/connect"
              className="mt-4 inline-block rounded-[8px] bg-[var(--ui-ink)] px-4 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)]"
            >
              Instagram ↗
            </Link>
          </div>
        )}

        {!error && account && (
          tab === "profile" ? (
            <div className="mt-6">
              <ProfileTab asset={account} />
            </div>
          ) : tab === "audience" ? (
            <div className="mt-6">
              <AudienceTab igId={account.external_asset_id} />
            </div>
          ) : tab === "posts" ? (
            <PostsTab igId={account.external_asset_id} accountUsername={account.username} />
          ) : tab === "comments" ? (
            <div className="mt-6">
              <CommentsTab
                igId={account.external_asset_id}
                accountUsername={account.username}
              />
            </div>
          ) : tab === "settings" ? (
            <AutomationSettings
              channelId={channelId}
              igId={account.external_asset_id}
            />
          ) : (
            <div className="mt-6">
              <LeadsTab />
            </div>
          )
        )}
      </div>
    </div>
  );
}