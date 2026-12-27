"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import ChannelHeader, { type ChannelTab } from "./ChannelHeader";
import { useI18n } from "@/lib/i18n/I18nProvider";
import AnalyticsTab from "./tabs/AnalyticsTab";
import ProfileTab from "./tabs/ProfileTab";
import AdsTab from "./tabs/AdsTab";
import LeadsBoard from "@/components/leads/LeadsBoard";
import CallsTab from "./tabs/CallsTab";
import LogsTab from "./tabs/LogsTab";
import InboxView from "@/app/dashboard/inbox/InboxView";
import { channels as channelCatalog } from "@/lib/channel-data";
import { apiFetch } from "@/lib/api-rag";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

/** URL slug -> the platform string the API stores on a channel. */
const PLATFORM_BY_SLUG: Record<string, string> = {
  whatsapp: "whatsapp",
  instagram: "instagram",
  facebook: "facebook",
  x: "x",
};

type ApiChannel = {
  id: string;
  platform: string;
  display_name: string | null;
  status: string;
};

interface ChannelWorkspaceProps {
  slug: string;
}

export default function ChannelWorkspace({ slug }: ChannelWorkspaceProps) {
  const { t } = useI18n();
  const ws = t.channelHub.workspace;
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<ChannelTab>("inbox");

  const channel = channelCatalog.find((c) => c.slug === slug);
  const platform = PLATFORM_BY_SLUG[slug] ?? slug;

  // Real connection state: a channel row for this platform, from the API.
  const channelsQuery = useQuery({
    queryKey: ["channels", "all"],
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return ((data?.channels ?? []) as ApiChannel[]).filter(
        (row) => row.platform === platform,
      );
    },
    staleTime: 60_000,
  });
  const connected = (channelsQuery.data ?? []).length > 0;

  if (!channel) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="text-[13px] text-ink/60">{ws.notFound}</p>
      </div>
    );
  }

  // State A: not connected (from the API, not a local toggle).
  if (channelsQuery.isSuccess && !connected) {
    return (
      <div className="flex h-full flex-col">
        <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-6">
          <div className="w-full max-w-md">
            <div className="rounded-[8px] border-2 border-white bg-white/80 p-6">
              <div className="flex flex-col items-center text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-[8px] bg-deep-violet text-[32px] text-white shadow-lg">
                  {channel.icon}
                </div>
                <h2 className="mt-4 text-[18px] font-bold text-ink">{fill(ws.connectTitle, { name: channel.name })}</h2>
                <p className="mt-2 text-[13px] text-ink/60">
                  {fill(ws.connectBody, { name: channel.name })}
                </p>
              </div>

              <div className="mt-6">
                <p className="text-[12px] font-semibold text-ink/60 mb-2">{ws.permsTitle}</p>
                <div className="flex flex-wrap gap-1.5">
                  {channel.scopes.map((scope) => (
                    <span
                      key={scope}
                      className="rounded-lg bg-deep-violet/[0.06] px-2.5 py-1 text-[10px] font-semibold text-deep-violet/70"
                    >
                      {scope}
                    </span>
                  ))}
                </div>
              </div>

              <button
                onClick={() => router.push("/dashboard/channels")}
                className="mt-6 flex w-full items-center justify-center gap-2 rounded-[8px] bg-deep-violet px-6 py-3 text-[13px] font-bold text-white shadow-lg shadow-deep-violet/25 transition hover:bg-deep-violet/90 active:scale-[0.98]"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4">
                  <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" />
                  <polyline points="10 17 15 12 10 7" />
                  <line x1="15" y1="12" x2="3" y2="12" />
                </svg>
                {fill(ws.connectBtn, { name: channel.name })}
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (channelsQuery.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="text-[13px] text-ink/65">{t.common.loading}</p>
      </div>
    );
  }

  // Connected: the inbox tab is the ONE inbox (same component as
  // /dashboard/channels/inbox), pre-filtered to this platform. The other tabs
  // are unchanged.
  return (
    <div className="flex h-full flex-col bg-fog dark:bg-ink">
      <ChannelHeader
        channelName={channel.name}
        channelSlug={slug}
        activeTab={activeTab}
        onTabChange={setActiveTab}
      />

      <div className="flex-1 overflow-hidden">
        {activeTab === "inbox" && <InboxView initialPlatform={platform} />}

        {activeTab === "analytics" && (
          <div className="h-full overflow-y-auto">
            <AnalyticsTab channelSlug={slug} channelName={channel.name} />
          </div>
        )}

        {activeTab === "profile" && (
          <div className="h-full overflow-y-auto">
            <ProfileTab channelSlug={slug} channelName={channel.name} />
          </div>
        )}

        {activeTab === "ads" && (
          <div className="h-full overflow-y-auto">
            <AdsTab channelSlug={slug} channelName={channel.name} />
          </div>
        )}

        {activeTab === "leads" && (
          <div className="h-full overflow-y-auto">
            {/* Real, API-backed board. */}
            <LeadsBoard />
          </div>
        )}

        {activeTab === "calls" && (
          <div className="h-full overflow-y-auto">
            <CallsTab channelSlug={slug} channelName={channel.name} />
          </div>
        )}

        {activeTab === "logs" && (
          <div className="h-full overflow-y-auto">
            <LogsTab channelSlug={slug} channelName={channel.name} />
          </div>
        )}
      </div>
    </div>
  );
}
