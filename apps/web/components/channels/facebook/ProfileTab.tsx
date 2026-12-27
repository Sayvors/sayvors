"use client";

import Image from "next/image";
import { useEffect, useState } from "react";
import {
  fetchFacebookProfile,
  type FacebookProfile,
  type MetaAsset,
} from "@/lib/api-meta";
import PlatformMark from "@/components/channels/PlatformMark";
import { Chip, ErrorPanel, INK2, Section, StatTile } from "./ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * The tenant's OWN Page - read-only, like Instagram's profile: Meta exposes
 * no profile-write API for Pages, so there is no save button and the honesty
 * line says where to edit instead.
 *
 * Layout: one identity card (avatar, name, live link, refresh) with the two
 * audience numbers as label-above-value tiles under a hairline, then one
 * details card. Numbers are the large part of a tile because that is what
 * people scan for.
 */

function Detail({
  label,
  value,
  href,
}: {
  label: string;
  value: string;
  href?: string;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
        {label}
      </dt>
      <dd className="mt-1 break-words text-[13.5px] leading-relaxed text-[var(--ui-text)]">
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-2 hover:opacity-80"
          >
            {value}
          </a>
        ) : (
          value
        )}
      </dd>
    </div>
  );
}

export default function ProfileTab({ asset }: { asset: MetaAsset }) {
  const { t, locale } = useI18n();
  const f = t.channelHub.facebook;
  const fmtNum = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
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
  }, [asset.external_asset_id, refreshKey, f.profileError]);

  const refresh = () => {
    setProfile(null);
    setError(null);
    setLoading(true);
    setRefreshKey((k) => k + 1);
  };

  const name = profile?.name || (loading ? f.profileLoading : f.notAvailable);

  return (
    <div className="space-y-4">
      <Section
        title={f.pageBadge}
        description={f.profileBody}
        action={
          <button
            type="button"
            onClick={refresh}
            disabled={loading}
            className="ui-btn bg-[var(--ui-surface)] px-3.5 py-2 text-[12px] font-semibold text-[var(--ui-text)] disabled:opacity-50"
          >
            {loading ? f.refreshing : f.refresh}
          </button>
        }
      >
        <div className="flex flex-wrap items-start gap-4">
          {profile?.profile_picture_url ? (
            <Image
              src={profile.profile_picture_url}
              alt=""
              width={72}
              height={72}
              className="h-16 w-16 shrink-0 rounded-full border border-[var(--ui-line)] object-cover sm:h-[72px] sm:w-[72px]"
              unoptimized
            />
          ) : (
            <span
              aria-hidden
              className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)] sm:h-[72px] sm:w-[72px]"
            >
              <PlatformMark platform="facebook" size={30} />
            </span>
          )}

          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="break-words text-[18px] font-bold leading-tight text-[var(--ui-text)]">
                {name}
              </h3>
              <Chip>{f.pageBadge}</Chip>
            </div>
            <p className={`mt-1 text-[12.5px] leading-relaxed ${INK2}`}>
              {profile?.link ? f.viewPage : "\u2014"}
            </p>
            {profile?.link && (
              <a
                href={profile.link}
                target="_blank"
                rel="noopener noreferrer"
                className="ui-btn mt-3 inline-block bg-[var(--ui-surface)] px-3.5 py-2 text-[12px] font-semibold text-[var(--ui-text)]"
              >
                {f.openOn} ↗
              </a>
            )}
          </div>
        </div>

        {error && (
          <div className="mt-4">
            <ErrorPanel message={error} onRetry={refresh} retryLabel={f.retry} />
          </div>
        )}

        {profile && (
          <dl className="mt-5 grid grid-cols-2 gap-3 border-t border-[var(--ui-line)] pt-4 sm:max-w-md">
            <StatTile label={f.followers} value={fmtNum(profile.followers_count)} />
            <StatTile label={f.pageLikes} value={fmtNum(profile.fan_count)} />
          </dl>
        )}
      </Section>

      <Section title={f.details} description={f.detailsBody}>
        <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2">
          <Detail label={f.pageRow} value={profile?.name || "\u2014"} />
          <Detail label={f.pageId} value={asset.external_asset_id} />
          <Detail
            label={f.pageLink}
            value={profile?.link || "\u2014"}
            {...(profile?.link ? { href: profile.link } : {})}
          />
        </dl>
      </Section>
    </div>
  );
}
