"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import InboxView from "@/app/dashboard/inbox/InboxView";
import { fetchXStatus, xStatusQueryKey } from "@/lib/x-status";
import PlatformMark from "../PlatformMark";

const TABS = ["DMs", "Mentions", "Posts", "Profile"] as const;
type Tab = (typeof TABS)[number];

function EmptyState({ title, body }: { title: string; body: string }) {
  return (
    <div className="mx-auto mt-10 max-w-md rounded-[8px] border border-ink/[0.06] bg-white p-6 text-center dark:border-fog/[0.06] dark:bg-ink">
      <p className="text-[14px] font-bold text-ink dark:text-fog">{title}</p>
      <p className="mt-2 text-[12px] leading-relaxed text-ink/50 dark:text-fog/50">
        {body}
      </p>
    </div>
  );
}

export default function XHub() {
  const [tab, setTab] = useState<Tab>("DMs");
  const query = useQuery({
    queryKey: xStatusQueryKey,
    queryFn: fetchXStatus,
    staleTime: 60_000,
  });

  if (query.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="text-[13px] text-ink/40">Loading X…</p>
      </div>
    );
  }

  const account = query.data?.accounts?.[0];
  if (!account) {
    return (
      <div className="mx-auto mt-10 max-w-md rounded-[8px] border border-ink/[0.06] bg-white p-6 text-center dark:border-fog/[0.06] dark:bg-ink">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.08] dark:bg-ink">
          <PlatformMark platform="x" size={26} />
        </div>
        <p className="mt-3 text-[16px] font-bold text-ink dark:text-fog">
          Connect X
        </p>
        <p className="mt-1 text-[12px] text-ink/50 dark:text-fog/50">
          Link the X account this business uses to read and answer its DMs and
          mentions.
        </p>
        <Link
          href="/dashboard/channels/x/connect"
          className="mt-4 inline-block rounded-[8px] bg-deep-violet px-5 py-2.5 text-[12px] font-bold text-white shadow-md shadow-deep-violet/25 transition hover:bg-deep-violet/90 active:scale-[0.98]"
        >
          Connect X
        </Link>
      </div>
    );
  }

  const handle = account.username ? `@${account.username}` : account.platform_user_id;

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-3 border-b border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-ink sm:px-6">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.08] dark:bg-ink">
          <PlatformMark platform="x" size={20} />
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[14px] font-bold text-ink dark:text-fog">
            {account.display_name || handle}
          </p>
          <p className="truncate text-[11px] text-ink/40 dark:text-fog/40">
            {handle} ·{" "}
            <span
              className={
                account.status === "active" ? "text-emerald-600" : "text-amber-600"
              }
            >
              {account.status}
            </span>
          </p>
        </div>
        <Link
          href="/dashboard/channels/x/settings"
          className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
        >
          Settings
        </Link>
      </header>

      <nav className="flex gap-1 border-b border-ink/[0.06] bg-white px-2 dark:border-fog/[0.06] dark:bg-ink sm:px-4">
        {TABS.map((item) => (
          <button
            key={item}
            onClick={() => setTab(item)}
            className={`border-b-2 px-3 py-2.5 text-[12px] font-semibold transition ${
              tab === item
                ? "border-deep-violet text-deep-violet"
                : "border-transparent text-ink/45 hover:text-ink/70 dark:text-fog/45"
            }`}
          >
            {item}
          </button>
        ))}
      </nav>

      <div className="flex-1 overflow-hidden bg-[#f7f5fb] dark:bg-[#0f0c16]">
        {tab === "DMs" && <InboxView initialPlatform="x" />}

        {tab === "Mentions" && (
          <div className="h-full overflow-y-auto px-4">
            <EmptyState
              title="No mentions yet"
              body="Mentions and replies are collected by the X activity worker. Once the next phase lands they will be listed here to answer."
            />
          </div>
        )}

        {tab === "Posts" && (
          <div className="h-full overflow-y-auto px-4">
            <EmptyState
              title="Nothing published"
              body="Composing and scheduling X Posts is a later phase. For now, publish from x.com and the account profile here stays in sync."
            />
          </div>
        )}

        {tab === "Profile" && (
          <div className="h-full overflow-y-auto p-4 sm:p-6">
            <div className="mx-auto max-w-xl rounded-[8px] border border-ink/[0.06] bg-white p-5 dark:border-fog/[0.06] dark:bg-ink">
              <div className="flex items-center gap-4">
                <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-deep-violet/[0.08] text-[18px] font-bold text-deep-violet">
                  {(account.display_name || handle).slice(0, 1).toUpperCase()}
                </div>
                <div className="min-w-0">
                  <p className="truncate text-[16px] font-bold text-ink dark:text-fog">
                    {account.display_name || handle}
                  </p>
                  <p className="truncate text-[12px] text-ink/45 dark:text-fog/45">
                    {handle}
                  </p>
                  {typeof account.followers === "number" && (
                    <p className="text-[11px] text-ink/40 dark:text-fog/40">
                      {account.followers.toLocaleString()} followers
                    </p>
                  )}
                </div>
              </div>

              {account.description && (
                <p className="mt-4 whitespace-pre-wrap text-[13px] leading-relaxed text-ink/65 dark:text-fog/65">
                  {account.description}
                </p>
              )}

              <div className="mt-5 flex flex-wrap gap-2">
                {account.username && (
                  <a
                    href={`https://x.com/${account.username}`}
                    target="_blank"
                    rel="noreferrer"
                    className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
                  >
                    Open on X
                  </a>
                )}
                <Link
                  href="/dashboard/channels/x/settings"
                  className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
                >
                  Sayvors settings
                </Link>
              </div>

              <p className="mt-4 border-t border-ink/[0.06] pt-3 text-[11px] leading-relaxed text-ink/35 dark:border-fog/[0.08] dark:text-fog/35">
                Editing your X profile isn&apos;t available through X&apos;s API.
                Change it on x.com and this card updates on the next sync.
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
