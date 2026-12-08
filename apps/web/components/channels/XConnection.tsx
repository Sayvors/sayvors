"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import PlatformMark from "./PlatformMark";

interface XAccount {
  id: string;
  display_name: string | null;
  avatar_url: string | null;
  status: string;
  platform_user_id: string;
}

interface XStatus {
  enabled: boolean;
  accounts: XAccount[];
}

export const xStatusQueryKey = ["x", "status"] as const;

/** The X card is only built into the app when its public flag is on. */
export default function XConnection() {
  const enabled = process.env.NEXT_PUBLIC_X_CONNECT_ENABLED === "true";
  const query = useQuery({
    queryKey: xStatusQueryKey,
    queryFn: () => apiFetch("/api/v1/channels/x/status") as Promise<XStatus>,
    enabled,
    staleTime: 60_000,
  });
  if (!enabled) return null;

  const accounts = query.data?.accounts ?? [];
  const connected = accounts.length > 0;

  return (
    <div className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink">
      <div className="flex flex-wrap items-center gap-4">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.08] dark:bg-ink">
          <PlatformMark platform="x" size={22} />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[14px] font-semibold text-ink dark:text-fog">
            X (Twitter)
          </p>
          <p className="text-[12px] text-ink/40 dark:text-fog/40">
            {query.isPending
              ? "Checking…"
              : connected
                ? `${accounts.length} connected`
                : "Not connected yet"}
          </p>
        </div>
        <Link
          href={
            connected ? "/dashboard/channels/x" : "/dashboard/channels/x/connect"
          }
          className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white shadow-md shadow-deep-violet/25 transition hover:bg-deep-violet/90 active:scale-[0.98]"
        >
          {connected ? "Open" : "Connect"}
        </Link>
      </div>

      {accounts.length > 0 && (
        <ul className="mt-3 space-y-1 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
          {accounts.map((account) => (
            <li
              key={account.id}
              className="flex items-center justify-between gap-3 text-[12px]"
            >
              <span className="truncate font-semibold text-ink dark:text-fog">
                {account.display_name || `@${account.platform_user_id}`}
              </span>
              <span
                className={
                  account.status === "active"
                    ? "shrink-0 font-semibold text-emerald-600"
                    : "shrink-0 font-semibold text-amber-600"
                }
              >
                {account.status}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
