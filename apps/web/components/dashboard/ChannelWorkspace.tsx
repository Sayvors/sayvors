"use client";

import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import ChannelHeader, { type ChannelTab } from "./ChannelHeader";
import ChatList from "./ChatList";
import ChatView from "./ChatView";
import { useI18n } from "@/lib/i18n/I18nProvider";
import AnalyticsTab from "./tabs/AnalyticsTab";
import ProfileTab from "./tabs/ProfileTab";
import AdsTab from "./tabs/AdsTab";
import LeadsBoard from "@/components/leads/LeadsBoard";
import CallsTab from "./tabs/CallsTab";
import LogsTab from "./tabs/LogsTab";
import { channels as channelCatalog } from "@/lib/channel-data";
import { apiFetch } from "@/lib/api-rag";
import {
  fetchInboxThreads,
  fetchThreadMessages,
  sendInboxMessage,
  setInboxThreadMode,
  type InboxMessage,
  type InboxThread,
} from "@/lib/api-inbox";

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
};

type ApiChannel = {
  id: string;
  platform: string;
  display_name: string | null;
  status: string;
};

function initialOf(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (
    parts
      .slice(0, 2)
      .map((part) => part[0])
      .join("")
      .toUpperCase() || "?"
  );
}

/** Compact age: "now", "5m", "3h", "12 Mar". */
function shortWhen(iso: string): string {
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return "";
  const minutes = Math.max(0, Math.floor((Date.now() - then) / 60_000));
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function threadName(thread: InboxThread): string {
  return thread.display_name || thread.contact_phone || "Customer";
}

function toConversation(thread: InboxThread) {
  const name = threadName(thread);
  return {
    id: thread.key,
    name,
    avatar: initialOf(name),
    lastMsg: thread.last_message,
    time: shortWhen(thread.last_message_at),
    unread: (thread.unread ?? 0) > 0,
    agentMode: thread.mode !== "human",
  };
}

function toMessage(message: InboxMessage) {
  return {
    id: message.id,
    role: message.direction === "inbound" ? ("user" as const) : ("agent" as const),
    content: message.content || `[${message.content_type}]`,
    time: new Date(message.created_at).toLocaleTimeString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
    }),
  };
}

interface ChannelWorkspaceProps {
  slug: string;
}

export default function ChannelWorkspace({ slug }: ChannelWorkspaceProps) {
  const { t } = useI18n();
  const ws = t.channelHub.workspace;
  const router = useRouter();
  const queryClient = useQueryClient();
  const [selectedConvId, setSelectedConvId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<ChannelTab>("inbox");
  const [sendError, setSendError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [modeBusy, setModeBusy] = useState(false);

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
  const connectedChannels = channelsQuery.data ?? [];
  const connected = connectedChannels.length > 0;
  const channelIds = useMemo(
    () => new Set(connectedChannels.map((row) => row.id)),
    [connectedChannels],
  );

  const inboxEnabled = connected && activeTab === "inbox";
  const threadsQuery = useQuery({
    queryKey: ["inbox", "threads", slug],
    queryFn: () => fetchInboxThreads("", false, { limit: 200 }),
    enabled: inboxEnabled,
    refetchInterval: 30_000,
  });
  const threads = useMemo(
    () => (threadsQuery.data?.threads ?? []).filter((thread) => channelIds.has(thread.channel_id)),
    [threadsQuery.data, channelIds],
  );
  const conversations = useMemo(() => threads.map(toConversation), [threads]);
  const selectedThread = threads.find((thread) => thread.key === selectedConvId) ?? null;
  const selectedConversation =
    conversations.find((conv) => conv.id === selectedConvId) ?? null;

  const messagesQuery = useQuery({
    queryKey: ["inbox", "messages", selectedThread?.channel_id, selectedThread?.contact_phone],
    queryFn: () =>
      fetchThreadMessages(selectedThread!.channel_id, selectedThread!.contact_phone),
    enabled: inboxEnabled && !!selectedThread,
    refetchInterval: 15_000,
  });
  const messages = useMemo(
    () => (messagesQuery.data?.messages ?? []).map(toMessage),
    [messagesQuery.data],
  );

  const handleToggleAgent = async () => {
    if (!selectedThread || modeBusy) return;
    setModeBusy(true);
    try {
      const next = selectedThread.mode === "human" ? "ai" : "human";
      await setInboxThreadMode(selectedThread.channel_id, selectedThread.contact_phone, next);
      await queryClient.invalidateQueries({ queryKey: ["inbox", "threads", slug] });
    } finally {
      setModeBusy(false);
    }
  };

  const handleSend = async (text: string) => {
    if (!selectedThread?.contact_phone || sending) return;
    setSending(true);
    setSendError(null);
    try {
      await sendInboxMessage({
        channelId: selectedThread.channel_id,
        contactPhone: selectedThread.contact_phone,
        contactName: selectedThread.display_name,
        content: text,
      });
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["inbox", "messages", selectedThread.channel_id, selectedThread.contact_phone],
        }),
        queryClient.invalidateQueries({ queryKey: ["inbox", "threads", slug] }),
      ]);
    } catch (e) {
      setSendError(e instanceof Error ? e.message : "Could not send the message.");
    } finally {
      setSending(false);
    }
  };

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
        <div className="flex-1 overflow-y-auto p-6">
          <div className="mx-auto max-w-md">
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
        <p className="text-[13px] text-ink/40">{t.common.loading}</p>
      </div>
    );
  }

  // Connected: real inbox, the rest of the tabs unchanged.
  return (
    <div className="flex h-full flex-col bg-[#f3f0ff]">
      <ChannelHeader
        channelName={channel.name}
        channelSlug={slug}
        activeTab={activeTab}
        onTabChange={setActiveTab}
      />

      <div className="flex-1 overflow-hidden">
        {activeTab === "inbox" && (
          <div className="flex h-full">
            <div className={`${selectedConversation ? "hidden md:flex" : "flex"} w-full flex-col md:w-80 md:min-w-[320px]`}>
              <ChatList
                conversations={conversations}
                selectedId={selectedConvId}
                onSelect={setSelectedConvId}
              />
            </div>

            {selectedConversation ? (
              <div className="flex flex-1 flex-col">
                <ChatView
                  conversation={selectedConversation}
                  messages={messages}
                  onToggleAgent={() => void handleToggleAgent()}
                  onSend={handleSend}
                  sending={sending}
                  sendError={sendError}
                  canSend={!!selectedThread?.contact_phone}
                />
              </div>
            ) : (
              <div className="hidden flex-1 flex-col items-center justify-center bg-white/40 md:flex">
                <div className="flex h-16 w-16 items-center justify-center rounded-[8px] bg-deep-violet/[0.06]">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-8 w-8 text-deep-violet/30">
                    <path d="M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z" />
                  </svg>
                </div>
                <p className="mt-4 text-[13px] font-semibold text-ink/40">{ws.emptyTitle}</p>
                <p className="mt-1 text-[11px] text-ink/30">{ws.emptyBody}</p>
              </div>
            )}
          </div>
        )}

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
            {/* Real, API-backed board. This slot previously rendered a
                hardcoded mock with invented scores (92/85/78) and
                hot/warm/cold statuses, which implied a ranking system that
                never existed. */}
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
