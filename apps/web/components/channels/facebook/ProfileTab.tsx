"use client";

import Image from "next/image";
import { useEffect, useState } from "react";
import {
  fetchFacebookProfile,
  type FacebookProfile,
  type MetaAsset,
} from "@/lib/api-meta";
import PlatformMark from "@/components/channels/PlatformMark";
import { INK, INK2 } from "../instagram/ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * The tenant's OWN Page - read-only, like Instagram's profile: Meta exposes
 * no profile-write API for Pages, so there is no save button and the honesty
 * line says where to edit instead.
 *
 * Layout: one identity hero (avatar, name, live link, refresh, the two
 * audience numbers) and one details card. The old three stacked full-width
 * cards wasted the row and split the Page link into a stray column.
 */

const PANEL = "ui-panel bg-[var(--ui-surface)] p-5 sm:p-6";
const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-2.5">
      <dt className="text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
        {label}
      </dt>
      <dd className="mt-0.5 text-[17px] font-bold tabular-nums leading-none text-[var(--ui-ink)]">
        {value}
      </dd>
    </div>
  );
}

export default function ProfileTab({ asset }: { asset: MetaAsset }) {
  const { t, locale } = useI18n();
  const f = t.channelHub.facebook;
  const fmtNum = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA" : "en-US").format(n);
  const [profile, setProfile] = useState<FacebookProfile | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // Bumping this re-runs the single fetch effect below; the button owns the
  // spinner so a manual refresh never blanks the page.
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    // Manual refreshes (refreshKey > 0) bypass the server's redis cache -
    // a Refresh button that serves a 5-minute-old copy would be a lie.
    fetchFacebookProfile(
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
          setError(e instanceof Error ? e.message : f.profileError);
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

  const name = profile?.name || (loading ? f.profileLoading : f.notAvailable);

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <section className={PANEL}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-4">
            {profile?.profile_picture_url ? (
              <Image
                src={profile.profile_picture_url}
                alt=""
                width={64}
                height={64}
                className="h-16 w-16 shrink-0 rounded-full border border-[var(--ui-line)] object-cover"
                unoptimized
              />
            ) : (
              <span
                aria-hidden
                className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
              >
                <PlatformMark platform="facebook" size={30} />
              </span>
            )}
            <div className="min-w-0">
              <h2 className="truncate text-[18px] font-bold leading-tight text-[var(--ui-ink)]">
                {name}
              </h2>
              <p className={`mt-0.5 text-[12px] ${INK2}`}>
                {profile?.link ? f.pageBadge : "\u2014"}
              </p>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {profile?.link && (
              <a
                href={profile.link}
                target="_blank"
                rel="noopener noreferrer"
                className={`rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-ink)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
              >
                {f.openOn} ↗
              </a>
            )}
            <button
              type="button"
              onClick={refresh}
              disabled={loading}
              className={`rounded-[8px] bg-[var(--ui-ink)] px-3.5 py-1.5 text-[11.5px] font-semibold text-[var(--ui-on-ink)] transition disabled:opacity-50 ${FOCUS}`}
            >
              {loading ? f.refreshing : f.refresh}
            </button>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-[8px] border border-red-200 bg-red-50 p-3.5 dark:border-red-500/30 dark:bg-red-500/10"
          >
            <p className="text-[12.5px] font-semibold text-red-700 dark:text-red-300">{error}</p>
            <button
              type="button"
              onClick={refresh}
              className={`mt-2 rounded-[8px] border border-red-300 px-3 py-1 text-[11.5px] font-semibold text-red-700 dark:border-red-500/40 dark:text-red-300 ${FOCUS}`}
            >
              {f.retry}
            </button>
          </div>
        )}

        {profile && (
          <dl className="mt-5 grid grid-cols-2 gap-2 sm:max-w-sm">
            <Stat label={f.followers} value={fmtNum(profile.followers_count)} />
            <Stat label={f.pageLikes} value={fmtNum(profile.fan_count)} />
          </dl>
        )}
      </section>

      <section className={PANEL}>
        <h3 className="text-[14px] font-semibold text-[var(--ui-ink)]">{f.details}</h3>
        <p className={`mt-1 max-w-2xl text-[12px] leading-relaxed ${INK2}`}>
          {f.detailsBody}
        </p>
        <dl className="mt-4 grid gap-x-6 gap-y-4 sm:grid-cols-2">
          <div>
            <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
              {f.pageRow}
            </dt>
            <dd className="mt-1 text-[13px] text-[var(--ui-ink)]">
              {profile?.name || "\u2014"}
            </dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
