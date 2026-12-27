"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { useUpdateChannelConfig } from "@/lib/mutation-hooks";
import {
  fetchXPostAnalytics,
  fetchXStatus,
  xPostAnalyticsQueryKey,
  xStatusQueryKey,
  type XAccount,
  type XAutomation,
  type XUsageSummary,
} from "@/lib/x-status";
import PlatformMark from "../PlatformMark";
import MentionsTab from "./MentionsTab";

const TABS = ["Overview", "Mentions", "Settings"] as const;
type Tab = (typeof TABS)[number];

const AUTOREPLY_KEY = (channelId: string) => ["channels", "autoreply", channelId];
const AUTOMATION_KEY = (channelId: string) => ["x", "automation", channelId];

function ToggleRow({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  hint: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4 border-t border-ink/[0.06] py-3 first:border-0 first:pt-0 last:pb-0 dark:border-fog/[0.08]">
      <div className="min-w-0">
        <p className="text-[12px] font-bold text-ink dark:text-fog">{label}</p>
        <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">{hint}</p>
      </div>
      <button
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        disabled={disabled}
        className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
          checked ? "bg-deep-violet" : "bg-ink/15 dark:bg-fog/15"
        }`}
      >
        <span
          className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
            checked ? "left-[22px]" : "left-0.5"
          }`}
        />
      </button>
    </div>
  );
}

function Card({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink sm:p-5">
      {children}
    </div>
  );
}

function FollowerTrend({ history }: { history: { date: string; followers: number }[] }) {
  const { locale } = useI18n();
  if (history.length < 2) return null;
  const values = history.map((p) => p.followers);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = Math.max(1, max - min);
  const W = 260;
  const H = 44;
  const PAD = 3;
  const points = history
    .map((p, i) => {
      const x = PAD + (i / (history.length - 1)) * (W - PAD * 2);
      const y = H - PAD - ((p.followers - min) / range) * (H - PAD * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const delta = values[values.length - 1] - values[0];
  return (
    <div className="mt-4 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
      <div className="flex items-baseline justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
          {locale === "ar" ? "المتابعون · آخر 30 يوم" : "Followers · last 30 days"}
        </p>
        <p
          className={`text-[11px] font-semibold tabular-nums ${
            delta >= 0 ? "text-emerald-600" : "text-red-600"
          }`}
        >
          {delta >= 0 ? "+" : ""}
          {delta.toLocaleString()}
        </p>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="mt-1 h-11 w-full"
        role="img"
        aria-label={locale === "ar" ? `اتجاه المتابعين: من ${values[0].toLocaleString()} إلى ${values[values.length - 1].toLocaleString()} متابع خلال ${history.length} يوم` : `Follower trend: ${values[0].toLocaleString()} to ${values[values.length - 1].toLocaleString()} followers over ${history.length} days`}
      >
        <polyline points={points} fill="none" stroke="#3D1D6E" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
      </svg>
    </div>
  );
}

function ProfileTab({ account }: { account: NonNullable<Awaited<ReturnType<typeof fetchXStatus>>["accounts"][number]> }) {
  const handle = account.username ? `@${account.username}` : account.platform_user_id;
  return (
    <Card>
      <div className="flex items-center gap-4">
        <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-deep-violet/[0.08] text-[18px] font-bold text-deep-violet">
          {(account.display_name || handle).slice(0, 1).toUpperCase()}
        </div>
        <div className="min-w-0">
          <p className="truncate text-[16px] font-bold text-ink dark:text-fog">
            {account.display_name || handle}
          </p>
          <p className="truncate text-[12px] text-ink/65 dark:text-fog/65">{handle}</p>
          {typeof account.followers === "number" && (
            <p className="text-[11px] text-ink/65 dark:text-fog/65">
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

      <div className="mt-4 flex flex-wrap gap-2">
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
      </div>

      <FollowerTrend history={account.follower_history ?? []} />

      <p className="mt-4 border-t border-ink/[0.06] pt-3 text-[11px] leading-relaxed text-ink/65 dark:border-fog/[0.08] dark:text-fog/65">
        Editing your X profile isn&apos;t available through X&apos;s API. Change it
        on x.com and this card updates automatically — profile changes arrive
        by webhook, with the hourly sync as backstop.
      </p>
    </Card>
  );
}

function fmtCompact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function AnalyticsCard() {
  const query = useQuery({
    queryKey: xPostAnalyticsQueryKey,
    queryFn: fetchXPostAnalytics,
    staleTime: 60_000,
  });
  const totals = query.data?.totals;
  const posts = query.data?.posts ?? [];
  return (
    <Card>
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-[13px] font-bold text-ink dark:text-fog">Posts performance</p>
        <Link
          href="/dashboard/channels/publish"
          className="text-[11px] font-semibold text-deep-violet underline underline-offset-2"
        >
          All posts
        </Link>
      </div>
      {query.isPending ? (
        <p className="mt-2 text-[12px] text-ink/65">Loading post metrics…</p>
      ) : !totals || totals.posts === 0 ? (
        <p className="mt-1 text-[12px] leading-relaxed text-ink/65 dark:text-fog/65">
          No Posts published through Sayvors yet. Metrics here refresh hourly —
          repeat reads on the same day cost nothing extra.
        </p>
      ) : (
        <>
          <dl className="mt-3 grid grid-cols-3 gap-2">
            {[
              { label: "Posts", value: totals.posts },
              { label: "Impressions", value: totals.impressions },
              { label: "Likes", value: totals.likes },
              { label: "Replies", value: totals.replies },
              { label: "Reposts", value: totals.reposts },
              { label: "Bookmarks", value: totals.bookmarks },
            ].map((s) => (
              <div key={s.label} className="rounded-[8px] bg-ink/[0.03] px-2 py-2 text-center dark:bg-fog/[0.05]">
                <dt className="text-[10px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
                  {s.label}
                </dt>
                <dd className="mt-0.5 text-[15px] font-bold tabular-nums text-ink dark:text-fog">
                  {fmtCompact(s.value)}
                </dd>
              </div>
            ))}
          </dl>
          <ul className="mt-3 divide-y divide-ink/[0.06] dark:divide-fog/[0.08]">
            {posts.map((post) => (
              <li key={post.post_id} className="py-2.5">
                <a
                  href={post.url}
                  target="_blank"
                  rel="noreferrer"
                  className="block text-[12px] leading-relaxed text-ink/75 transition hover:text-ink dark:text-fog/75 dark:hover:text-fog"
                >
                  <span className="line-clamp-2">{post.text || "(no caption)"}</span>
                </a>
                <p className="mt-1 text-[11px] tabular-nums text-ink/65 dark:text-fog/65">
                  {post.published_at
                    ? `${new Date(post.published_at).toLocaleDateString()} · `
                    : ""}
                  {fmtCompact(post.metrics.impression_count ?? 0)} impressions ·{" "}
                  {fmtCompact(post.metrics.like_count ?? 0)} likes ·{" "}
                  {fmtCompact(post.metrics.retweet_count ?? 0)} reposts ·{" "}
                  {fmtCompact(post.metrics.reply_count ?? 0)} replies
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}

function CostTrend({ daily }: { daily: XUsageSummary["daily"] }) {
  const points = (daily ?? []).filter((d) => d.cost_usd > 0);
  if (points.length < 2) return null;
  const max = Math.max(...points.map((d) => d.cost_usd));
  const W = 260;
  const H = 36;
  const PAD = 3;
  const line = points
    .map((d, i) => {
      const x = PAD + (i / (points.length - 1)) * (W - PAD * 2);
      const y = H - PAD - (d.cost_usd / Math.max(max, 0.000001)) * (H - PAD * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <div className="mt-3 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
        Est. X cost per day · 30 days
      </p>
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-1 h-9 w-full" role="img" aria-label="Daily estimated X cost trend">
        <polyline points={line} fill="none" stroke="#B0338A" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
      </svg>
    </div>
  );
}

function UsageCard({ usage }: { usage: XUsageSummary }) {
  const limited = usage.actions.filter((a) => a.limited);
  const received = usage.actions.filter((a) => !a.limited && a.used > 0);
  return (
    <Card>
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-[13px] font-bold text-ink dark:text-fog">X usage this month</p>
        <p className="text-[11px] tabular-nums text-ink/65 dark:text-fog/65">
          Est. X cost ${usage.total_cost_usd.toFixed(2)}
        </p>
      </div>
      <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
        X charges Sayvors for every action below, so each one has a monthly
        limit on your plan. Limits reset on the 1st.
      </p>
      <div className="mt-3 space-y-3">
        {limited.map((action) => {
          const pct =
            action.limit === null || action.limit === 0
              ? 0
              : Math.min(100, Math.round((action.used / action.limit) * 100));
          const exhausted =
            action.limit !== null && action.remaining === 0;
          const runningLow =
            !exhausted && action.limit !== null && action.limit > 0 && pct >= 80;
          return (
            <div key={action.key}>
              <div className="flex items-baseline justify-between gap-2 text-[12px]">
                <span className="font-semibold text-ink/70 dark:text-fog/70">
                  {action.label}
                  {action.bonus > 0 && (
                    <span className="ml-1 text-ink/65 dark:text-fog/65">(+{action.bonus} bonus)</span>
                  )}
                </span>
                <span className={`tabular-nums ${exhausted ? "font-bold text-red-600" : "text-ink/65 dark:text-fog/65"}`}>
                  {action.used.toLocaleString()} /{" "}
                  {action.limit === null ? "unlimited" : action.limit.toLocaleString()}
                </span>
              </div>
              {action.limit !== null && (
                <div
                  className="mt-1 h-1.5 overflow-hidden rounded-full bg-ink/[0.06] dark:bg-fog/[0.08]"
                  role="progressbar"
                  aria-valuenow={action.used}
                  aria-valuemax={action.limit}
                  aria-label={`${action.label} usage`}
                >
                  <div
                    className={`h-full rounded-full ${exhausted ? "bg-red-500" : runningLow ? "bg-amber-500" : "bg-deep-violet"}`}
                    style={{ width: `${Math.max(action.used > 0 ? 2 : 0, pct)}%` }}
                  />
                </div>
              )}
              <p className={`mt-0.5 text-[11px] ${runningLow ? "font-semibold text-amber-600" : "text-ink/65 dark:text-fog/65"}`}>
                {exhausted
                  ? "Limit reached — this pauses until next month."
                  : runningLow
                    ? `Running low — ${action.remaining?.toLocaleString()} left this month.`
                    : action.remaining === null
                      ? "No monthly cap on your plan."
                      : `${action.remaining.toLocaleString()} left this month · $${action.cost_usd.toFixed(2)} so far`}
              </p>
            </div>
          );
        })}
      </div>
      {received.length > 0 && (
        <p className="mt-3 border-t border-ink/[0.06] pt-3 text-[11px] leading-relaxed text-ink/65 dark:border-fog/[0.08] dark:text-fog/65">
          Received this month:{" "}
          {received.map((a) => `${a.used.toLocaleString()} ${a.label.toLowerCase()}`).join(" · ")}.
          Incoming X events are billed by X on delivery, so they are counted
          here but never blocked.
        </p>
      )}
      <CostTrend daily={usage.daily} />
    </Card>
  );
}

function SettingsTab({ account }: { account: XAccount }) {
  const channelId = account.id;
  const queryClient = useQueryClient();
  const updateConfig = useUpdateChannelConfig();
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [metrics, setMetrics] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [confirmingDisconnect, setConfirmingDisconnect] = useState(false);

  const disconnect = useMutation({
    mutationFn: () =>
      apiFetch(`/api/v1/channels/${encodeURIComponent(channelId)}`, { method: "DELETE" }),
    onSuccess: () => {
      setNotice({ kind: "ok", text: "X disconnected. Its subscriptions were removed and the token revoked." });
      void queryClient.invalidateQueries({ queryKey: xStatusQueryKey });
    },
    onError: (e) =>
      setNotice({
        kind: "err",
        text: e instanceof Error ? e.message : "Could not disconnect X",
      }),
  });

  const syncMetrics = async () => {
    setSyncing(true);
    setMetrics(null);
    try {
      const res = (await apiFetch(
        `/api/v1/channels/x/metrics/sync?channel_id=${encodeURIComponent(channelId)}`,
        { method: "POST" },
      )) as { followers: number | null; synced: number; note: string | null };
      const parts = [
        res.followers !== null ? `${res.followers.toLocaleString()} followers` : null,
        `${res.synced} post${res.synced === 1 ? "" : "s"} updated`,
      ].filter(Boolean);
      setMetrics(res.note ? `${res.note} (${parts.join(" · ")})` : parts.join(" · "));
      void queryClient.invalidateQueries({ queryKey: xStatusQueryKey });
    } catch (e) {
      setMetrics(e instanceof Error ? e.message : "Could not refresh metrics");
    } finally {
      setSyncing(false);
    }
  };

  const configQuery = useQuery({
    queryKey: AUTOREPLY_KEY(channelId),
    queryFn: () =>
      apiFetch(`/api/v1/channels/${channelId}/autoreply`) as Promise<{
        enabled: boolean;
      }>,
  });
  const enabled = configQuery.data?.enabled ?? true;

  const toggle = async (next: boolean) => {
    setNotice(null);
    try {
      await updateConfig.mutateAsync({ channelId, body: { enabled: next } });
      setNotice({ kind: "ok", text: next ? "AI replies are on." : "AI replies are off." });
    } catch (e) {
      setNotice({
        kind: "err",
        text: e instanceof Error ? e.message : "Could not save the setting",
      });
    }
  };

  const automationQuery = useQuery({
    queryKey: AUTOMATION_KEY(channelId),
    queryFn: () =>
      apiFetch(
        `/api/v1/channels/x/automation?channel_id=${encodeURIComponent(channelId)}`,
      ) as Promise<XAutomation>,
  });
  const saveAutomation = useMutation({
    mutationFn: (patch: Partial<XAutomation>) =>
      apiFetch(
        `/api/v1/channels/x/automation?channel_id=${encodeURIComponent(channelId)}`,
        { method: "PUT", body: JSON.stringify(patch) },
      ),
    onSuccess: () => {
      setNotice({ kind: "ok", text: "Autopilot updated." });
      void queryClient.invalidateQueries({ queryKey: AUTOMATION_KEY(channelId) });
    },
    onError: (e) =>
      setNotice({
        kind: "err",
        text: e instanceof Error ? e.message : "Could not save Autopilot",
      }),
  });
  const automation = automationQuery.data;
  const automationBusy = automationQuery.isPending || saveAutomation.isPending;

  return (
    <div className="space-y-3">
      <Card>
        <div className="flex items-center justify-between gap-4">
          <div>
            <p className="text-[13px] font-bold text-ink dark:text-fog">
              Let the AI answer DMs
            </p>
            <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
              When off, incoming X DMs are still stored in the inbox but never
              answered automatically. Public mentions are never answered
              automatically.
            </p>
          </div>
          <button
            role="switch"
            aria-checked={enabled}
            aria-label="AI replies"
            onClick={() => void toggle(!enabled)}
            disabled={configQuery.isPending || updateConfig.isPending}
            className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
              enabled ? "bg-deep-violet" : "bg-ink/15 dark:bg-fog/15"
            }`}
          >
            <span
              className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
                enabled ? "left-[22px]" : "left-0.5"
              }`}
            />
          </button>
        </div>
        {notice && (
          <p
            role="status"
            className={`mt-3 text-[11px] font-semibold ${
              notice.kind === "ok" ? "text-emerald-600" : "text-red-600"
            }`}
          >
            {notice.text}
          </p>
        )}
      </Card>

      <Card>
        <div className="flex items-baseline justify-between gap-3">
          <p className="text-[13px] font-bold text-ink dark:text-fog">Autopilot</p>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
              automation?.enabled
                ? "bg-emerald-500/10 text-emerald-600"
                : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
            }`}
          >
            {automation?.enabled ? "On" : "Off"}
          </span>
        </div>
        <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
          When on, the AI triages each new mention: it decides whether to like
          it, reply to it, or send it to you for a human answer. It never likes
          a complaint, never argues, and never quotes or reposts. DM replies
          follow the switch above. Also controlled by Auto Pilot in your
          profile menu.
        </p>
        {automationQuery.isError ? (
          <p role="alert" className="mt-2 text-[11px] font-semibold text-red-600">
            Could not load Autopilot settings.
          </p>
        ) : (
          <div className="mt-2">
            <ToggleRow
              label="Autopilot"
              hint="Let the AI act on new mentions automatically."
              checked={!!automation?.enabled}
              disabled={automationBusy}
              onChange={(next) => saveAutomation.mutate({ enabled: next })}
            />
            <ToggleRow
              label="Reply to mentions"
              hint="Post a public reply when the AI is confident it helps."
              checked={!!automation?.auto_reply}
              disabled={automationBusy || !automation?.enabled}
              onChange={(next) => saveAutomation.mutate({ auto_reply: next })}
            />
            <ToggleRow
              label="Like positive mentions"
              hint="Never on complaints or abuse. Costs one X action each."
              checked={!!automation?.auto_like}
              disabled={automationBusy || !automation?.enabled}
              onChange={(next) => saveAutomation.mutate({ auto_like: next })}
            />
            <ToggleRow
              label="Dry run"
              hint="Record what the AI would do without liking or replying."
              checked={!!automation?.dry_run}
              disabled={automationBusy || !automation?.enabled}
              onChange={(next) => saveAutomation.mutate({ dry_run: next })}
            />
          </div>
        )}
      </Card>

      <Card>
        <div className="flex items-center justify-between gap-4">
          <div>
            <p className="text-[13px] font-bold text-ink dark:text-fog">
              Refresh metrics
            </p>
            <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
              Re-reads your follower count and the public metrics of your
              published Posts, with fresh numbers every time — repeat reads
              on the same day cost nothing extra. Runs hourly on its own too.
            </p>
          </div>
          <button
            onClick={() => void syncMetrics()}
            disabled={syncing}
            className="shrink-0 rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] disabled:opacity-40 dark:border-fog/10 dark:text-fog/60"
          >
            {syncing ? "Refreshing…" : "Refresh"}
          </button>
        </div>
        {metrics && (
          <p role="status" className="mt-3 text-[11px] font-semibold text-ink/65 dark:text-fog/65">
            {metrics}
          </p>
        )}
      </Card>

      <Card>
        <p className="text-[13px] font-bold text-ink dark:text-fog">Connection</p>
        <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
          {account.created_at
            ? `Connected since ${new Date(account.created_at).toLocaleDateString()}. `
            : ""}
          Sign in again from the connect screen if the account shows expired or
          you need to switch accounts.
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Link
            href="/dashboard/channels/x/connect"
            className="inline-block rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
          >
            Connect or switch account
          </Link>
          {confirmingDisconnect ? (
            <>
              <button
                onClick={() => disconnect.mutate()}
                disabled={disconnect.isPending}
                className="rounded-[8px] bg-red-600 px-3 py-1.5 text-[11px] font-bold text-white disabled:opacity-40"
              >
                {disconnect.isPending ? "Disconnecting…" : "Confirm disconnect"}
              </button>
              <button
                onClick={() => setConfirmingDisconnect(false)}
                className="text-[11px] font-semibold text-ink/65 underline underline-offset-2"
              >
                Cancel
              </button>
            </>
          ) : (
            <button
              onClick={() => setConfirmingDisconnect(true)}
              className="rounded-[8px] border border-red-200 px-3 py-1.5 text-[11px] font-semibold text-red-600 transition hover:bg-red-50 dark:border-red-500/30 dark:hover:bg-red-500/10"
            >
              Disconnect X
            </button>
          )}
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
          Disconnecting removes this account&apos;s X subscriptions and revokes
          its token, so X stops sending (and billing) events for it.
        </p>
      </Card>
    </div>
  );
}

export default function XHub() {
  const [tab, setTab] = useState<Tab>("Overview");
  const [selectedAccountId, setSelectedAccountId] = useState<string | null>(null);
  const [oauthError] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    const code = new URLSearchParams(window.location.search).get("x_error");
    if (!code) return null;
    const messages: Record<string, string> = {
      account_in_use:
        "That X account is already connected to another Sayvors workspace. Disconnect it there first, or connect a different X account.",
      invalid_state: "This connect link expired. Please start again.",
      access_denied: "X access was declined. Nothing was connected.",
      missing_code: "X did not return an authorization code. Please try again.",
      payment_required:
        "X refused the connection because the app has no API credits. Sayvors support needs to top up the X app first.",
      rate_limited: "X rate-limited the connection. Wait a few minutes and try again.",
      forbidden: "X refused this connection. Please try again.",
      token_exchange_failed: "Could not finish connecting to X. Please try again.",
    };
    return messages[code] ?? "Could not finish connecting to X. Please try again.";
  });
  const query = useQuery({
    queryKey: xStatusQueryKey,
    queryFn: fetchXStatus,
    staleTime: 60_000,
  });

  if (query.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="text-[13px] text-ink/65">Loading X…</p>
      </div>
    );
  }

  const accounts = query.data?.accounts ?? [];
  const account =
    accounts.find((a) => a.id === selectedAccountId) ??
    accounts.find((a) => a.status === "active") ??
    accounts[0];
  if (!account) {
    return (
      <div className="w-full max-w-md space-y-3 px-4 py-4 sm:px-6 sm:py-6">
        {oauthError && (
          <p
            role="alert"
            className="rounded-[8px] border border-red-200 bg-red-50 p-3 text-center text-[12px] font-semibold text-red-700"
          >
            {oauthError}
          </p>
        )}
        <div className="rounded-[8px] border border-ink/[0.06] bg-white p-6 text-center dark:border-fog/[0.06] dark:bg-ink">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.08] dark:bg-ink">
          <PlatformMark platform="x" size={26} />
        </div>
        <p className="mt-3 text-[16px] font-bold text-ink dark:text-fog">Connect X</p>
        <p className="mt-1 text-[12px] text-ink/65 dark:text-fog/65">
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
          <p className="truncate text-[11px] text-ink/65 dark:text-fog/65">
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
        {accounts.length > 1 && (
          <label className="sr-only" htmlFor="x-account-switcher">
            Connected X account
          </label>
        )}
        {accounts.length > 1 && (
          <select
            id="x-account-switcher"
            value={account.id}
            onChange={(e) => setSelectedAccountId(e.target.value)}
            className="shrink-0 rounded-[8px] border border-ink/10 bg-white px-2 py-1.5 text-[11px] font-semibold text-ink/70 outline-none focus:border-deep-violet dark:border-fog/10 dark:bg-ink dark:text-fog/70"
          >
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.username ? `@${a.username}` : a.display_name || a.platform_user_id}
              </option>
            ))}
          </select>
        )}
        <Link
          href="/dashboard/channels/inbox"
          className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
        >
          Open inbox
        </Link>
      </header>

      <nav className="flex gap-1 border-b border-ink/[0.06] bg-white px-4 dark:border-fog/[0.06] dark:bg-ink sm:px-6">
        {TABS.map((item) => (
          <button
            key={item}
            onClick={() => setTab(item)}
            className={`border-b-2 px-3 py-2.5 text-[12px] font-semibold transition ${
              tab === item
                ? "border-deep-violet text-deep-violet"
                : "border-transparent text-ink/65 hover:text-ink/70 dark:text-fog/65"
            }`}
          >
            {item}
          </button>
        ))}
      </nav>

      <div className="flex-1 overflow-hidden bg-[#f7f5fb] dark:bg-[#0f0c16]">
        {tab === "Overview" && (
          <div className="h-full overflow-y-auto p-4 sm:p-6">
            <div className="w-full space-y-3">
              {oauthError && (
                <p
                  role="alert"
                  className="rounded-[8px] border border-red-200 bg-red-50 p-3 text-[12px] font-semibold text-red-700"
                >
                  {oauthError}
                </p>
              )}
              {account.status !== "active" && (
                <div
                  role="alert"
                  className="rounded-[8px] border border-amber-200 bg-amber-50 p-4 dark:border-amber-500/30 dark:bg-amber-500/10"
                >
                  <p className="text-[13px] font-bold text-amber-800 dark:text-amber-300">
                    This X connection needs attention
                  </p>
                  <p className="mt-1 text-[12px] leading-relaxed text-amber-700 dark:text-amber-200">
                    The X token expired, so DMs and automation are paused for
                    this account. Reconnect to resume — your history stays put.
                  </p>
                  <Link
                    href="/dashboard/channels/x/connect"
                    className="mt-3 inline-block rounded-[8px] bg-amber-600 px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-amber-500"
                  >
                    Reconnect X
                  </Link>
                </div>
              )}
              <ProfileTab account={account} />
              {query.data?.usage && <UsageCard usage={query.data.usage} />}
              <AnalyticsCard />
              <Card>
                <p className="text-[13px] font-bold text-ink dark:text-fog">
                  Where X lives in Sayvors
                </p>
                <p className="mt-1 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
                  This page manages the X account. Customer DMs are answered in
                  the shared inbox, and Posts are composed from the publish
                  screen like every other channel.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Link
                    href="/dashboard/channels/inbox"
                    className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
                  >
                    Inbox (DMs)
                  </Link>
                  <Link
                    href="/dashboard/channels/publish"
                    className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
                  >
                    Publish a Post
                  </Link>
                </div>
              </Card>
            </div>
          </div>
        )}

        {tab === "Mentions" && <MentionsTab channelId={account.id} />}

        {tab === "Settings" && (
          <div className="h-full overflow-y-auto p-4 sm:p-6">
            <div className="w-full max-w-2xl">
              <SettingsTab account={account} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
