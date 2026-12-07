"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { ChannelLogo } from "../ChannelLogos";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { fetchChannels, type ChannelRow } from "@/lib/api-channels";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

interface ProfileTabProps {
  channelSlug: string;
  channelName: string;
}

/**
 * The channel's real profile rows, from the API. Sayvors does not scrape
 * follower counts, so this shows what it actually owns: each connected
 * branch's name, platform and status, with edits going to the real settings
 * page instead of a form that saved nothing.
 */
export default function ProfileTab({ channelSlug, channelName }: ProfileTabProps) {
  const { t } = useI18n();
  const tb = t.channelHub.workspace.tab;
  const channelsQuery = useQuery({
    queryKey: ["channels", "all"] as const,
    queryFn: fetchChannels,
  });
  const rows: ChannelRow[] = (channelsQuery.data ?? []).filter(
    (channel) => channel.platform === channelSlug,
  );

  return (
    <div className="p-4 sm:p-6 space-y-6">
      <div>
        <h2 className="text-[16px] font-bold text-ink">{fill(tb.profileTitle, { name: channelName })}</h2>
        <p className="mt-0.5 text-[13px] text-ink/60">{tb.profileSub}</p>
      </div>

      <div className="rounded-[8px] border-2 border-white bg-white/80 p-5 sm:p-6">
        <div className="flex items-center gap-4">
          <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet text-white shadow-lg shadow-deep-violet/20 overflow-hidden">
            <ChannelLogo channel={channelSlug} className="h-10 w-10" />
          </div>
          <div className="min-w-0">
            <h3 className="text-[18px] font-bold text-ink">{channelName}</h3>
            <p className="mt-0.5 text-[12px] text-ink/50">
              {rows.length > 0
                ? `${rows.length} connected branch${rows.length === 1 ? "" : "es"}`
                : t.channelHub.chanSettings.notConnected}
            </p>
          </div>
        </div>

        {channelsQuery.isPending ? (
          <p className="mt-5 text-[12px] text-ink/40">{t.common.loading}</p>
        ) : channelsQuery.isError ? (
          <p role="alert" className="mt-5 text-[12px] font-medium text-red-600">
            {channelsQuery.error instanceof Error
              ? channelsQuery.error.message
              : "Could not load this channel."}
          </p>
        ) : rows.length === 0 ? (
          <p className="mt-5 rounded-[8px] bg-ink/[0.02] px-4 py-3 text-[12px] text-ink/50">
            Nothing is connected for {channelName} yet.{" "}
            <Link href="/dashboard/channels" className="font-semibold text-deep-violet hover:underline">
              Connect it
            </Link>
          </p>
        ) : (
          <ul className="mt-5 divide-y divide-ink/[0.05] border-t border-ink/[0.05]">
            {rows.map((row) => (
              <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                <div className="min-w-0">
                  <p className="truncate text-[13px] font-semibold text-ink">
                    {row.display_name || row.platform}
                  </p>
                  <p className="truncate font-mono text-[10px] text-ink/35">{row.id}</p>
                </div>
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
                    row.status === "active"
                      ? "bg-emerald-100 text-emerald-700"
                      : "bg-amber-100 text-amber-700"
                  }`}
                >
                  {row.status}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="rounded-[8px] border-2 border-white bg-white/80 p-5 sm:p-6">
        <h3 className="text-[14px] font-bold text-ink">{tb.editProfile}</h3>
        <p className="mt-1 text-[12px] text-ink/50">
          Business details, hours and categories are edited on the Locations page; channel
          behaviour (auto-reply, response style) lives in the channel settings.
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          <Link
            href="/dashboard/locations"
            className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition hover:bg-deep-violet/90"
          >
            Open locations
          </Link>
          <Link
            href={`/dashboard/channels/${channelSlug}/settings`}
            className="rounded-[8px] border-2 border-ink/10 px-4 py-2 text-[12px] font-semibold text-ink/60 transition hover:bg-ink/[0.03]"
          >
            Channel settings
          </Link>
        </div>
      </div>
    </div>
  );
}
