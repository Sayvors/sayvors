"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@/lib/query-keys";
import PlatformMark, { platformLabel } from "@/components/channels/PlatformMark";
import { fetchLeads, updateLead, type Lead, type LeadStage } from "@/lib/api-leads";
import { resolveMediaUrl } from "@/lib/media-url";
import { useAuth } from "@/lib/auth-context";
import {
  LEAD_CATEGORIES,
  leadCategoryLabelKnown,
  type LeadCategory,
} from "@/lib/lead-labels";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { Dict } from "@/lib/i18n/en";

type BoardDict = Dict["reviews"]["board"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

let rtfEn: Intl.RelativeTimeFormat | null = null;
let rtfAr: Intl.RelativeTimeFormat | null = null;
function rtf(locale: string): Intl.RelativeTimeFormat {
  if (locale.startsWith("ar")) {
    rtfAr ??= new Intl.RelativeTimeFormat("ar", { numeric: "auto" });
    return rtfAr;
  }
  rtfEn ??= new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  return rtfEn;
}

/*
 * The all-channels leads board: every conversation the messaging engine
 * turned into a lead — WhatsApp, Instagram, Messenger — in one grid.
 *
 * Reads the stored /api/v1/leads rows; capture and follow-up scheduling
 * happen in the pipeline, this board only renders, filters, and moves a
 * lead through new -> qualified -> follow_up -> converted/lost. Filters
 * are client-side (one fetch, <=200 rows): status chips, channel chips
 * (all-channels mode only), and an age select. With `platform` set the
 * fetch is server-filtered and the channel row hides (the IG hub tab).
 *
 * Cards, not rows: who the lead is (avatar, handle), what they want
 * (intent + running summary), their requirements as a checklist (the bot
 * asks for them comma-separated, so the stored request splits back
 * apart), and their contact facts with provenance. Every card deep-links
 * to its unified-inbox thread.
 */

const INK = "text-[var(--ui-text)]";
const INK2 = "text-[var(--ui-ink-2)]";
const FOCUS = "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

const STAGE_CHIP: Record<LeadStage, string> = {
  new: "bg-[var(--ui-ink)] text-[var(--ui-on-ink)]",
  qualified: "bg-[var(--ui-sunken)] text-[var(--ui-text)]",
  follow_up: "border border-[var(--ui-line)] text-[var(--ui-text)]",
  converted: "bg-[var(--ui-sunken)] text-[var(--ui-text)]",
  lost: "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]",
};

const STAGES: LeadStage[] = ["new", "qualified", "follow_up", "converted", "lost"];

const CHANNELS = ["whatsapp", "instagram", "facebook"] as const;

const AGES = [
  { key: "any", days: null },
  { key: "24h", days: 1 },
  { key: "7d", days: 7 },
  { key: "30d", days: 30 },
] as const;
type AgeKey = (typeof AGES)[number]["key"];

/*
 * The bot asks customers to list requirements comma-separated (the prompt
 * enforces it), so the stored request splits back into a clean checklist.
 * Latin + Arabic commas and semicolons; deduped; capped so one rambling
 * sentence can't stretch a card.
 */
function requirements(request: string | null): string[] {
  if (!request) return [];
  return [
    ...new Set(request.split(/[,،;]/).map((s) => s.trim()).filter(Boolean)),
  ].slice(0, 8);
}

function nudgeIn(iso: string, locale: string): string {
  const mins = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
  if (mins <= 0) return "";
  if (mins < 60) return rtf(locale).format(mins, "minute");
  const hours = Math.round(mins / 60);
  if (hours < 24) return rtf(locale).format(hours, "hour");
  return rtf(locale).format(Math.round(hours / 24), "day");
}

function timeAgo(iso: string, locale: string): string {
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 60) return rtf(locale).format(-(mins || 1), "minute");
  const hours = Math.round(mins / 60);
  if (hours < 24) return rtf(locale).format(-hours, "hour");
  return rtf(locale).format(-Math.round(hours / 24), "day");
}

function Avatar({ lead }: { lead: Lead }) {
  // Provider CDN URLs expire; fall back to initials rather than a broken icon.
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [lead.avatar_url]);

  if (lead.avatar_url && !failed) {
    return (
      <Image
        src={resolveMediaUrl(lead.avatar_url) ?? ""}
        alt=""
        width={44}
        height={44}
        className="h-11 w-11 shrink-0 rounded-full border border-[var(--ui-line)] object-cover"
        unoptimized
        onError={() => setFailed(true)}
      />
    );
  }
  const initial = (lead.contact_name || "").trim().charAt(0).toUpperCase();
  if (initial) {
    return (
      <span
        aria-hidden
        className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)] text-[15px] font-bold ${INK}`}
      >
        {initial}
      </span>
    );
  }
  return (
    <span
      aria-hidden
      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
    >
      <PlatformMark platform={lead.platform} size={18} />
    </span>
  );
}

function LeadCard({
  lead,
  busy,
  onMove,
  onCategory,
}: {
  lead: Lead;
  busy: boolean;
  onMove: (lead: Lead, stage: LeadStage) => void;
  onCategory: (lead: Lead, category: LeadCategory) => void;
}) {
  const reqs = requirements(lead.request);
  const { t, locale } = useI18n();
  const c = t.reviews.board;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const categoryLabel = leadCategoryLabelKnown(lead.category, locale) ?? lead.category;
  return (
    <li
      className={`flex flex-col rounded-[8px] border p-4 ${
        lead.priority === "important"
          ? "border-red-500 bg-red-50"
          : "border-[var(--ui-line)] bg-[var(--ui-surface)]"
      }`}
    >
      <div className="flex items-start gap-3">
        <Avatar lead={lead} />
        <div className="min-w-0 flex-1">
          <p className={`truncate text-[14px] font-semibold ${INK}`}>
            {lead.contact_name ||
              (lead.contact_username ? `@${lead.contact_username}` : fill(c.userFallback, { platform: platformLabel(lead.platform) }))}
          </p>
          <p className={`mt-0.5 flex items-center gap-1.5 text-[11px] ${INK2}`}>
            <PlatformMark platform={lead.platform} size={11} />
            <time
              dateTime={lead.created_at}
              title={new Date(lead.created_at).toLocaleString(dateLocale)}
              className="tabular-nums"
            >
              {timeAgo(lead.created_at, locale)}
            </time>
            {lead.contact_username && <span>· @{lead.contact_username}</span>}
            {lead.assigned_to && (
              <span title={c.ownerTitle}>
                · {lead.assignee_name ?? c.assignedFallback}
              </span>
            )}
          </p>
          {lead.ticket_number && (
            <p className={`mt-0.5 text-[10px] font-semibold uppercase tracking-wide ${INK2}`}>
              {lead.ticket_number} · {lead.ticket_status.replace("_", " ")}
            </p>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          {lead.priority === "important" && (
            <span
              title={
                lead.priority_since
                  ? fill(c.importantDue, { when: timeAgo(lead.priority_since, locale) })
                  : c.importantNow
              }
              className="rounded-[8px] bg-red-50 px-2 py-0.5 text-[11px] font-bold text-red-600"
            >
              {c.importantChip}
            </span>
          )}
          <span
            className={`rounded-[8px] px-2 py-0.5 text-[11px] font-bold ${STAGE_CHIP[lead.stage]}`}
          >
            {c.stages[lead.stage]}
          </span>
          {lead.opt_out && (
            <span className="rounded-[8px] border border-[var(--ui-line)] px-2 py-0.5 text-[10px] font-semibold text-[var(--ui-ink-2)]">
              {c.optedOut}
            </span>
          )}
        </div>
      </div>

      <div className="mt-3 flex items-start gap-2">
        {categoryLabel && (
          <span className="shrink-0 rounded-[8px] border border-[var(--ui-line)] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-[var(--ui-text)]">
            {categoryLabel}
          </span>
        )}
        <p className={`min-w-0 flex-1 text-[13px] leading-snug ${INK}`}>
          {lead.summary || c.noSummary}
        </p>
      </div>

      {reqs.length > 0 && (
        <div className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] p-3">
          <p className={`text-[10px] font-bold uppercase tracking-wide ${INK2}`}>{c.requirements}</p>
          <ul className="mt-1.5 space-y-1">
            {reqs.map((r) => (
              <li key={r} className={`flex gap-1.5 text-[12px] leading-snug ${INK}`}>
                <span aria-hidden className={INK2}>
                  —
                </span>
                <span className="min-w-0">{r}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {(lead.phone_number || lead.next_action_at) && (
        <div className={`mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] ${INK2}`}>
          {lead.phone_number && (
            <span className="flex items-center gap-1.5">
              <span className={`font-semibold tabular-nums ${INK}`}>{lead.phone_number}</span>
              <span className="rounded-[8px] border border-[var(--ui-line)] px-1.5 py-px text-[10px] font-semibold">
                {lead.phone_status === "verified" ? c.verifiedWa : c.stated}
              </span>
            </span>
          )}
          {lead.stage === "follow_up" && lead.next_action_at && (
            <span
              title={new Date(lead.next_action_at).toLocaleString(dateLocale)}
              className="tabular-nums"
            >
              {nudgeIn(lead.next_action_at, locale) || c.nudgeDue}
            </span>
          )}
        </div>
      )}

      <div className="mt-auto flex flex-wrap items-center gap-2 pt-3">
        <select
          value={lead.category ?? ""}
          onChange={(e) => onCategory(lead, e.target.value as LeadCategory)}
          disabled={busy}
          aria-label={fill(c.typeAria, { name: lead.contact_name || lead.contact_id })}
          className={`h-8 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] font-semibold ${INK} ${FOCUS}`}
        >
          <option value="" disabled>
            {c.noType}
          </option>
          {LEAD_CATEGORIES.map((cat) => (
            <option key={cat} value={cat}>
              {leadCategoryLabelKnown(cat, locale) ?? cat}
            </option>
          ))}
        </select>
        <select
          value={lead.stage}
          onChange={(e) => onMove(lead, e.target.value as LeadStage)}
          disabled={busy}
          aria-label={fill(c.stageAria, { name: lead.contact_name || lead.contact_id })}
          className={`h-8 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] font-semibold ${INK} ${FOCUS}`}
        >
          {STAGES.map((s) => (
            <option key={s} value={s}>
              {c.stages[s]}
            </option>
          ))}
        </select>
        {lead.thread_key && (
          <Link
            href={`/dashboard/channels/inbox?channel=${encodeURIComponent(lead.channel_id)}&key=${encodeURIComponent(lead.thread_key)}`}
            className={`ui-btn rounded-lg bg-[var(--ui-ink)] px-3.5 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)] ${FOCUS}`}
          >
            {c.openChat}
          </Link>
        )}
        {lead.contact_username && (
          <a
            href={`https://instagram.com/${lead.contact_username}`}
            target="_blank"
            rel="noopener noreferrer"
            className={`rounded-[8px] border border-[var(--ui-line)] px-3 py-2 text-[12px] font-semibold ${INK} ${FOCUS}`}
          >
            {c.profile}
          </a>
        )}
      </div>
    </li>
  );
}

export default function LeadsBoard({ platform }: { platform?: string }) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const { t, locale } = useI18n();
  const c = t.reviews.board;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const ageName = (key: AgeKey) =>
    key === "any" ? c.ages.any : key === "24h" ? c.ages.d24 : key === "7d" ? c.ages.d7 : c.ages.d30;
  const [priorityFirst, setPriorityFirst] = useState(true);
  const [stageFilter, setStageFilter] = useState<"all" | LeadStage>("all");
  const [categoryFilter, setCategoryFilter] = useState<"all" | LeadCategory>("all");
  const [assigneeFilter, setAssigneeFilter] = useState<"all" | "mine">("all");
  const [priorityFilter, setPriorityFilter] = useState<"all" | "important">("all");
  const [channelFilter, setChannelFilter] = useState<string>("all");
  const [age, setAge] = useState<AgeKey>("any");
  const [busyId, setBusyId] = useState<string | null>(null);
  // Captured per fetch (Date.now is impure — hooks must not call it during
  // render), so age filters and countdowns share one consistent clock read.

  const leadsQuery = useQuery({
    queryKey: queryKeys.leads.list(platform, priorityFirst),
    queryFn: async () => {
      const data = await fetchLeads({ platform, limit: 200, priorityFirst });
      return { leads: data.leads ?? [], now: Date.now() };
    },
    staleTime: 30 * 1000,
  });
  const leads = leadsQuery.data?.leads ?? null;
  const now = leadsQuery.data?.now ?? 0;
  const error = leadsQuery.isError
    ? leadsQuery.error instanceof Error
      ? leadsQuery.error.message
      : c.loadFailed
    : null;

  const move = async (lead: Lead, stage: LeadStage) => {
    if (stage === lead.stage || busyId) return;
    setBusyId(lead.id);
    try {
      const updated = await updateLead(lead.id, { stage });
      queryClient.setQueryData(queryKeys.leads.list(platform, priorityFirst), (old: { leads: Lead[]; now: number } | undefined) =>
        old ? { ...old, leads: (old.leads ?? []).map((r) => (r.id === updated.id ? updated : r)) } : old,
      );
    } catch {
      void queryClient.invalidateQueries({ queryKey: queryKeys.leads.all() });
    } finally {
      setBusyId(null);
    }
  };
  const changeCategory = async (lead: Lead, category: LeadCategory) => {
    if (category === lead.category || busyId) return;
    setBusyId(lead.id);
    try {
      const updated = await updateLead(lead.id, { category });
      queryClient.setQueryData(queryKeys.leads.list(platform, priorityFirst), (old: { leads: Lead[]; now: number } | undefined) =>
        old ? { ...old, leads: (old.leads ?? []).map((r) => (r.id === updated.id ? updated : r)) } : old,
      );
    } catch {
      void queryClient.invalidateQueries({ queryKey: queryKeys.leads.all() });
    } finally {
      setBusyId(null);
    }
  };
  const base = useMemo(() => {
    let rows = leads ?? [];
    if (!platform && channelFilter !== "all") {
      rows = rows.filter((l) => l.platform === channelFilter);
    }
    const ageDef = AGES.find((a) => a.key === age);
    if (ageDef?.days != null && now > 0) {
      const cutoff = now - ageDef.days * 86_400_000;
      rows = rows.filter((l) => new Date(l.created_at).getTime() >= cutoff);
    }
    return rows;
  }, [leads, platform, channelFilter, age, now]);

  const counts = useMemo(() => {
    const c: Record<LeadStage, number> = { new: 0, qualified: 0, follow_up: 0, converted: 0, lost: 0 };
    for (const lead of base) c[lead.stage] += 1;
    return c;
  }, [base]);

  // Counted against the same narrowed set as the stage chips, so the number
  // always describes what the other filters can actually show.
  const importantCount = useMemo(
    () => base.filter((l) => l.priority === "important").length,
    [base],
  );

  const channelCounts = useMemo(() => {
    const ageDef = AGES.find((a) => a.key === age);
    const c: Record<string, number> = {};
    for (const lead of leads ?? []) {
      if (ageDef?.days != null && now > 0 && new Date(lead.created_at).getTime() < now - ageDef.days * 86_400_000) {
        continue;
      }
      c[lead.platform] = (c[lead.platform] ?? 0) + 1;
    }
    return c;
  }, [leads, age, now]);

  // Virtualization hooks must run unconditionally (before any early return).
  const gridRef = useRef<HTMLDivElement>(null);
  const [cols, setCols] = useState(3);
  useEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const update = () => {
      const w = el.clientWidth;
      setCols(w >= 1024 ? 3 : w >= 640 ? 2 : 1);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const rowCount = Math.ceil(base.length / cols);
  const rowVirtualizer = useVirtualizer({
    count: rowCount,
    getScrollElement: () => gridRef.current,
    estimateSize: () => 260,
    overscan: 2,
  });

  if (error) {
    return (
      <div role="alert" className={`mt-4 rounded-[8px] border border-[var(--ui-ink)] bg-[var(--ui-sunken)] p-4 text-[13px] font-bold ${INK}`}>
        {error}
        <button
          type="button"
          onClick={() => {
            void queryClient.invalidateQueries({ queryKey: queryKeys.leads.all() });
          }}
          className={`ui-btn mt-3 block rounded-lg bg-[var(--ui-surface)] px-4 py-2 text-[12px] font-semibold text-[var(--ui-text)] ${FOCUS}`}
        >
          {c.retry}
        </button>
      </div>
    );
  }

  if (leads === null) {
    return <p className={`mt-4 text-[13px] ${INK2}`}>{c.loading}</p>;
  }

  // Plain computation, not useMemo: this sits after the error/loading early
  // returns, and a hook there would violate the Rules of Hooks. n is capped at
  // 200 by the fetch, so the sort is free.
  let rows = stageFilter === "all" ? base : base.filter((l) => l.stage === stageFilter);
  if (categoryFilter !== "all") {
    rows = rows.filter((l) => l.category === categoryFilter);
  }
  if (assigneeFilter === "mine") {
    rows = rows.filter((l) => !!user && l.assigned_to === user.id);
  }
  if (priorityFilter === "important") {
    rows = rows.filter((l) => l.priority === "important");
  }
  // Always surface escalated (important) leads first, then recency.
  rows = [...rows].sort((a, b) => {
    const rank = (l: Lead) => (l.priority === "important" ? 0 : 1);
    return rank(a) - rank(b) || +new Date(b.updated_at) - +new Date(a.updated_at);
  });
  const visible = rows;


  return (
    <>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <div
          className="flex gap-1 rounded-[8px] bg-[var(--ui-sunken)] p-0.5"
          role="group"
          aria-label={c.priorityAria}
        >
          {(["all", "important"] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setPriorityFilter(key)}
              aria-pressed={priorityFilter === key}
              className={`rounded-[8px] border px-3 py-1 text-[12px] font-semibold ${FOCUS} ${
                priorityFilter === key
                  ? `border-[var(--ui-line)] bg-[var(--ui-surface)] ${INK}`
                  : `border-transparent ${INK2} hover:text-[var(--ui-text)]`
              }`}
            >
              {key === "all" ? c.allPriority : c.important}
              {key === "important" && importantCount > 0 && (
                <span className="ms-1 tabular-nums">{fmt(importantCount)}</span>
              )}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={() => setAssigneeFilter((v) => (v === "mine" ? "all" : "mine"))}
          aria-pressed={assigneeFilter === "mine"}
          className={`rounded-[8px] border px-3 py-1 text-[12px] font-semibold ${FOCUS} ${
            assigneeFilter === "mine"
              ? "border-[var(--ui-line)] bg-[var(--ui-surface)] text-[var(--ui-text)]"
              : "border-transparent text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
          }`}
        >
          {c.mine}
        </button>

        <label className="flex cursor-pointer items-center gap-2 text-[12px] font-semibold text-ink/60">
          <input
            type="checkbox"
            checked={priorityFirst}
            onChange={(e) => setPriorityFirst(e.target.checked)}
            className={`h-3.5 w-3.5 rounded accent-[var(--ui-ink)] ${FOCUS}`}
          />
          {c.escalatedFirst}
        </label>

        <div
          className="flex gap-1 rounded-[8px] bg-[var(--ui-sunken)] p-0.5"
          role="group"
          aria-label={c.statusAria}
        >
          {(["all", ...STAGES] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setStageFilter(key)}
              aria-pressed={stageFilter === key}
              className={`rounded-[8px] border px-3 py-1 text-[12px] font-semibold ${FOCUS} ${
                stageFilter === key
                  ? `border-[var(--ui-line)] bg-[var(--ui-surface)] ${INK}`
                  : `border-transparent ${INK2} hover:text-[var(--ui-text)]`
              }`}
            >
              {key === "all" ? c.all : c.stages[key]}
              {key !== "all" && counts[key] > 0 && (
                <span className="ms-1 tabular-nums">{fmt(counts[key])}</span>
              )}
            </button>
          ))}
        </div>

        <select
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value as "all" | LeadCategory)}
          aria-label={c.typeFilterAria}
          className={`h-8 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] font-semibold ${INK} ${FOCUS}`}
        >
          <option value="all">{c.allTypes}</option>
          {LEAD_CATEGORIES.map((cat) => (
            <option key={cat} value={cat}>
              {leadCategoryLabelKnown(cat, locale) ?? cat}
            </option>
          ))}
        </select>

        {!platform && (
          <div
            className="flex gap-1 rounded-[8px] bg-[var(--ui-sunken)] p-0.5"
            role="group"
            aria-label={c.channelAria}
          >
            <button
              type="button"
              onClick={() => setChannelFilter("all")}
              aria-pressed={channelFilter === "all"}
              className={`rounded-[8px] border px-3 py-1 text-[12px] font-semibold ${FOCUS} ${
                channelFilter === "all"
                  ? `border-[var(--ui-line)] bg-[var(--ui-surface)] ${INK}`
                  : `border-transparent ${INK2} hover:text-[var(--ui-text)]`
              }`}
            >
              {c.allChannels}
            </button>
            {CHANNELS.map((ch) => (
              <button
                key={ch}
                type="button"
                onClick={() => setChannelFilter(ch)}
                aria-pressed={channelFilter === ch}
                className={`flex items-center gap-1.5 rounded-[8px] border px-3 py-1 text-[12px] font-semibold ${FOCUS} ${
                  channelFilter === ch
                    ? `border-[var(--ui-line)] bg-[var(--ui-surface)] ${INK}`
                    : `border-transparent ${INK2} hover:text-[var(--ui-text)]`
                }`}
              >
                <PlatformMark platform={ch} size={12} />
                {platformLabel(ch)}
                {(channelCounts[ch] ?? 0) > 0 && (
                  <span className="tabular-nums">{fmt(channelCounts[ch])}</span>
                )}
              </button>
            ))}
          </div>
        )}

        <select
          value={age}
          onChange={(e) => setAge(e.target.value as AgeKey)}
          aria-label={c.ageAria}
          className={`me-auto h-8 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] font-semibold ${INK} ${FOCUS}`}
        >
          {AGES.map((a) => (
            <option key={a.key} value={a.key}>
              {ageName(a.key)}
            </option>
          ))}
        </select>
        <span className={`text-[12px] tabular-nums ${INK2}`}>{fmt(base.length)}</span>
      </div>

      {visible.length === 0 ? (
        <p className={`mt-6 text-[13px] ${INK2}`}>
          {priorityFilter === "important" ? c.emptyImportant : c.emptyView}
        </p>
      ) : (
        <div
          ref={gridRef}
          className="mt-3 max-h-[70vh] overflow-y-auto"
        >
          <div style={{ height: rowVirtualizer.getTotalSize(), position: "relative", width: "100%" }}>
            {rowVirtualizer.getVirtualItems().map((vi) => {
              const start = vi.index * cols;
              const rowItems = visible.slice(start, start + cols);
              return (
                <div
                  key={vi.index}
                  data-index={vi.index}
                  ref={rowVirtualizer.measureElement}
                  style={{ position: "absolute", top: 0, left: 0, width: "100%", transform: `translateY(${vi.start}px)` }}
                  className={`grid gap-3 ${cols === 3 ? "lg:grid-cols-3" : cols === 2 ? "lg:grid-cols-2" : "grid-cols-1"}`}
                >
                  {rowItems.map((lead) => (
                    <LeadCard
                      key={lead.id}
                      lead={lead}
                      busy={busyId === lead.id}
                      onMove={move}
                      onCategory={changeCategory}
                    />
                  ))}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}
