"use client";

import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as Sentry from "@sentry/nextjs";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-rag";
import LogoLoader from "@/components/LogoLoader";
import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  HOURS_TEMPLATES,
  MORE_HOURS_TEMPLATES,
  SPECIAL_HOURS_TEMPLATES,
  applyHoursTemplate,
  applyMoreHoursTemplate,
  applySpecialHoursTemplate,
} from "@/lib/hours-templates";
import BulkEditSheet from "@/components/locations/BulkEditSheet";
import CategoryPicker from "@/components/locations/CategoryPicker";
import HQNetworkMap from "@/components/locations/HQNetworkMap";
import VerificationGuide from "@/components/locations/VerificationGuide";
import ServicesPanel from "@/app/dashboard/services/page";
import { preferredLocationId } from "@/lib/location-selection";

/* ---------------------------------------------------------------------------------------*/

interface Location {
  id: string;
  name: string;
  address: string;
  phone: string;
  website: string;
  status: string;
  categories: string[];
  primary_category: string;
  description: string;
  regular_hours: Record<string, string>;
  special_hours: Record<string, string>;
  service_area: string[];
  attributes: Record<string, string>;
  permanently_closed: boolean;
}

interface LocationOption {
  id: string;
  name: string;
  address: string;
  status: string;
  is_verified?: boolean | null;
}

interface LocationGroup {
  id: string;
  name: string;
  listing_ids: string[];
  position: number;
}

interface LocationSnapshot {
  listing_id: string;
  name: string;
  address?: string | null;
  phone?: string | null;
  website?: string | null;
  maps_url?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  status: string;
  is_verified?: boolean | null;
  rating?: number | null;
  reviews?: number | null;
  logo_url?: string | null;
}

/* -- Bulk edit: "All branches" scope. Tabs stay untouched in shape �
   they receive an optional `bulk` prop (branch count + per-field
   "varies" set) and blank initials; saving fans out per branch. -- */

const ALL = "__all__";
/* Groups ride in the same <select> as single locations and "All branches".
   A group value is prefixed so it can never collide with a listing ID. */
const GROUP_PREFIX = "__group__:";
const groupValue = (id: string) => `${GROUP_PREFIX}${id}`;
const parseGroupValue = (v: string) => (v.startsWith(GROUP_PREFIX) ? v.slice(GROUP_PREFIX.length) : null);

interface BulkScope {
  branches: { id: string; name: string }[];
  varies: Set<string>;
  /**
   * Per-branch current value for the fields that live on the Google-synced
   * connection row (phone / website). In "All branches" mode there is no single
   * profile to prefill from, so the inputs start blank � without this the
   * merchant sees empty fields next to a filled-in "varies" badge and cannot
   * tell what each branch actually holds.
   */
  fieldValues?: Record<string, Record<string, string>>;
}

interface BulkFailed {
  id: string;
  name: string;
  error: string;
}

interface FullProfile {
  listing_id: string;
  name: string;
  address?: string | null;
  country?: string | null;
  phone?: string | null;
  website?: string | null;
  maps_url?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  status: string;
  is_verified?: boolean | null;
  description?: string | null;
  categories: { primary?: string; additional?: string[] };
  hours: { regular?: Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>; special?: { date: string; hours: string; reason: string }[]; more?: { type: string; open: string; close: string }[] };
  service_area: string[];
  attributes: Record<string, string>;
  opening_date?: string | null;
  google_synced: string[];
  google_pushed?: string[];
  google_skipped?: Record<string, string> | null;
  google_status?: Record<string, { stage: string; rejection_reason?: string | null; update_time?: string | null; source?: string | null }>;
  google_current?: GoogleCurrent;
  google_checked_at?: string | null;
  updated_at?: string | null;
}

/** `GET /locations/{id}/google-status` — the polled edit-status contract. */
type GoogleStatusResponse = {
  /** Echoed back by the client so a late poll cannot write into another
   *  branch's profile while the user is switching locations. */
  listingId?: string | null;
  sections: Record<string, { stage: string; rejection_reason?: string | null; update_time?: string | null; source?: string | null }>;
  current: GoogleCurrent;
  checked_at: string | null;
  age_seconds: number | null;
  alpha_available: boolean;
  reason?: string | null;
  source: "live" | "cache" | "stale" | "unavailable";
  next_poll_after: number;
};

/** What Google shows today, per section. */
type GoogleCurrent = {
  name?: string;
  phone?: string;
  website?: string;
  description?: string;
  address?: Record<string, unknown>;
  categories?: { primary?: string; additional?: string[] };
  "hours.regular"?: Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>;
  "hours.special"?: { date: string; hours: string; reason?: string }[];
  "hours.more"?: { type?: string; open?: string; close?: string }[];
  service_area?: Record<string, unknown>;
  opening_date?: Record<string, unknown>;
  attributes?: Record<string, string>;
  services?: { name: string; offered?: boolean }[];
};

type AttributeMetadataValue = { value: string; label: string };

type AttributeMetadataItem = {
  id: string;
  resource_name: string;
  display_name: string;
  group?: string | null;
  value_type: "BOOL" | "ENUM" | "URL" | "REPEATED_ENUM" | string;
  repeatable?: boolean;
  deprecated?: boolean;
  values?: AttributeMetadataValue[];
  aliases?: string[];
};

type BadgeStatus =
  | "accepted"
  | "pending"
  | "rejected"
  | "google_updated"
  | "draft"
  | "pushed"
  | "unspecified";

const BADGE_STYLES: Record<BadgeStatus, string> = {
  accepted: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300",
  pending: "bg-amber-100 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300",
  rejected: "bg-red-100 text-red-700 dark:bg-red-500/10 dark:text-red-300",
  google_updated: "bg-sky-100 text-sky-700 dark:bg-sky-500/10 dark:text-sky-300",
  draft: "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65",
  pushed: "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65",
  unspecified: "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65",
};

function resolveSectionStatus(
  statuses: (string | null | undefined)[],
): string | null {
  const rank: Record<string, number> = {
    rejected: 0,
    pending: 1,
    google_updated: 2,
    draft: 3,
    accepted: 4,
    unspecified: 5,
  };
  let best: string | null = null;
  for (const s of statuses) {
    if (!s) continue;
    if (best === null || (rank[s] ?? 9) < (rank[best] ?? 9)) best = s;
  }
  return best;
}

/** A dropdown of ready-made hours presets.
 *
 * Applying a template only fills the form â€” the merchant still presses Save,
 * so a template can never change Google on its own.
 */
function TemplatePicker({
  templates,
  copy,
  onApply,
  range,
}: {
  templates: { id: string; nameKey: string }[];
  copy: LocationsCopy;
  onApply: (id: string) => void;
  range?: {
    startDate: string;
    days: number;
    onStartDate: (value: string) => void;
    onDays: (value: number) => void;
  };
}) {
  const [selected, setSelected] = useState("");
  const nameOf = (key: string) =>
    (copy as unknown as Record<string, string>)[key] ?? key;
  return (
    <div className="flex flex-wrap items-end gap-2 rounded-[10px] border border-ink/[0.06] bg-ink/[0.02] p-3 dark:border-fog/[0.06] dark:bg-fog/[0.03]">
      <label className="min-w-[200px] flex-1">
        <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">
          {copy.templatesLabel}
        </span>
        <select
          value={selected}
          onChange={(event) => {
            const value = event.target.value;
            setSelected("");
            if (value) onApply(value);
          }}
          className="input-field"
        >
          <option value="">{copy.templatesLabel}</option>
          {templates.map((template) => (
            <option key={template.id} value={template.id}>
              {nameOf(template.nameKey)}
            </option>
          ))}
        </select>
      </label>
      {range ? (
        <>
          <label>
            <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">
              {copy.templateStartDate}
            </span>
            <input
              type="date"
              value={range.startDate}
              onChange={(event) => range.onStartDate(event.target.value)}
              className="input-field"
            />
          </label>
          <label>
            <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">
              {copy.templateDays}
            </span>
            <input
              type="number"
              min={1}
              max={60}
              value={range.days}
              onChange={(event) => range.onDays(Number(event.target.value))}
              className="input-field w-24"
            />
          </label>
        </>
      ) : null}
    </div>
  );
}

/** The values Google shows today, so the merchant can see the live listing
 *  before changing it. */
function GoogleCurrentPanel({
  section,
  current,
  copy,
}: {
  section: string;
  current?: GoogleCurrent;
  copy: LocationsCopy;
}) {
  const value = current ? (current as Record<string, unknown>)[section] : undefined;
  if (value === undefined || value === null) return null;
  const lines = googleCurrentLines(section, value, copy);
  if (!lines.length) return null;
  return (
    <div className="rounded-[10px] border border-ink/[0.06] border-s-[3px] border-s-sky-400/70 bg-ink/[0.015] p-3 dark:border-fog/[0.06] dark:border-s-sky-400/50 dark:bg-fog/[0.03]">
      <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-sky-700 dark:text-sky-300">
        {copy.currentOnGoogle}
      </p>
      <ul className="mt-1.5 space-y-0.5 text-[12px] text-ink/70 dark:text-fog/70">
        {lines.map((line, i) => (
          <li key={i} className="whitespace-pre-wrap break-words">{line}</li>
        ))}
      </ul>
    </div>
  );
}

/** Picks the single-branch or the bulk panel for one section. */
function CurrentPanel({
  section,
  current,
  bulkRows,
  copy,
}: {
  section: string;
  current?: GoogleCurrent;
  bulkRows?: Record<string, { id: string; name: string; lines: string[] }[]>;
  copy: LocationsCopy;
}) {
  // An empty map means "not a bulk scope" — it must not win over the
  // single-branch panel.
  if (bulkRows && Object.keys(bulkRows).length > 0) {
    return <BulkGoogleCurrentPanel section={section} rows={bulkRows[section]} copy={copy} />;
  }
  return <GoogleCurrentPanel section={section} current={current} copy={copy} />;
}

/** The same panel for a bulk scope: every branch's live value, in one box. */
function BulkGoogleCurrentPanel({
  section,
  rows,
  copy,
}: {
  section: string;
  rows?: { id: string; name: string; lines: string[] }[];
  copy: LocationsCopy;
}) {
  if (!rows || rows.length === 0) return null;
  return (
    <div className="rounded-[10px] border border-ink/[0.06] border-s-[3px] border-s-sky-400/70 bg-ink/[0.015] p-3 dark:border-fog/[0.06] dark:border-s-sky-400/50 dark:bg-fog/[0.03]">
      <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-sky-700 dark:text-sky-300">
        {copy.currentOnGoogle}
      </p>
      <ul className="mt-1.5 space-y-1 text-[12px] text-ink/70 dark:text-fog/70">
        {rows.map((row) => (
          <li key={row.id}>
            <span className="font-semibold text-ink dark:text-fog">{row.name}</span>
            <span className="text-ink/65 dark:text-fog/65">: {row.lines.join(", ")}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function googleCurrentLines(
  section: string,
  value: unknown,
  copy: LocationsCopy,
): string[] {
  if (typeof value === "string") {
    return value.trim() ? [value] : [];
  }
  if (section === "categories") {
    const cats = value as { primary?: string; additional?: string[] };
    return [
      ...(cats.primary ? [cats.primary] : []),
      ...(cats.additional ?? []).filter(Boolean),
    ];
  }
  if (section === "hours.regular") {
    const hours = value as Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>;
    return HOURS_DAYS.map((day) => {
      const entry = hours[day];
      if (!entry) return "";
      const span = entry.closed
        ? copy.closedOnGoogle
        : entry.all_day
          ? copy.open24h
          : `${entry.open}-${entry.close}`;
      return `${dayLabel(day, copy)}: ${span}`;
    }).filter(Boolean);
  }
  if (section === "hours.special" || section === "hours.more") {
    const rows = value as { date?: string; hours?: string; type?: string; open?: string; close?: string }[];
    if (!Array.isArray(rows)) return [];
    return rows.map((row) => {
      const parts = [
        row.date ? row.date : "",
        row.type ? row.type : "",
        row.hours ?? (row.open ? `${row.open}-${row.close}` : ""),
      ].filter(Boolean);
      return parts.join(" \u00b7 ");
    }).filter(Boolean);
  }
  if (section === "service_area") {
    const area = value as { places?: { placeInfos?: { name?: string }[] }; regions?: { regionCode?: string }[] };
    return [
      ...(area.places?.placeInfos ?? []).map((p) => p.name ?? ""),
      ...(area.regions ?? []).map((r) => r.regionCode ?? ""),
    ].filter(Boolean);
  }
  if (section === "attributes") {
    const attrs = value as Record<string, string>;
    return Object.entries(attrs ?? {}).map(([k, v]) => `${k}: ${v}`);
  }
  if (section === "services") {
    const items = value as { name: string }[];
    if (!Array.isArray(items)) return [];
    return items.map((item) => item.name).filter(Boolean);
  }
  if (section === "address") {
    const addr = value as { addressLines?: string[]; locality?: string; regionCode?: string };
    return [[...(addr.addressLines ?? []), addr.locality, addr.regionCode].filter(Boolean).join(", ")];
  }
  if (section === "opening_date") {
    const date = value as { year?: number; month?: number; day?: number };
    if (!date?.year) return [];
    return [`${date.year}-${String(date.month ?? 0).padStart(2, "0")}-${String(date.day ?? 0).padStart(2, "0")}`];
  }
  return [];
}

function SourceBadge({
  google,
  status,
  reason,
  copy,
}: {
  google: boolean;
  status?: string | null;
  reason?: string | null;
  copy: LocationsCopy;
}) {
  // Prefer Google's live edit lifecycle (from locations.getExtended); fall
  // back to the stored push report when the alpha API is unavailable. A
  // successful PATCH is not an approval, so the fallback says "awaiting
  // Google" rather than claiming the edit is accepted.
  const resolved: BadgeStatus = status
    ? (status as BadgeStatus)
    : google
      ? "pushed"
      : "unspecified";
  const label =
    resolved === "accepted"
      ? copy.syncedToGoogle
      : resolved === "pending"
        ? copy.pendingOnGoogle
        : resolved === "rejected"
          ? copy.rejectedByGoogle
          : resolved === "google_updated"
            ? copy.updatedByGoogle
            : resolved === "draft"
              ? copy.draftOnGoogle
              : resolved === "pushed"
                ? copy.awaitingGoogle
                : copy.storedInSayvors;
  const title =
    resolved === "pending"
      ? copy.pendingOnGoogleHint
      : resolved === "rejected"
        ? reason || null
        : resolved === "google_updated"
          ? copy.updatedByGoogleHint
          : resolved === "draft"
            ? copy.draftOnGoogleHint
            : resolved === "pushed"
              ? copy.awaitingGoogleHint
              : null;
  return (
    <span
      title={title ?? undefined}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[9.5px] font-bold uppercase tracking-[0.08em] ${BADGE_STYLES[resolved]}`}
    >
      <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-current" />
      {label}
    </span>
  );
}

/** One-line "how fresh is Google's status" bar with a manual refresh. */
function GoogleStatusBar({
  data,
  checking,
  onCheck,
  copy,
}: {
  data?: GoogleStatusResponse;
  checking: boolean;
  onCheck: () => void;
  copy: LocationsCopy;
}) {
  const loading = !data;
  const unavailable = !loading && data.source === "unavailable";
  const stale = data?.source === "stale";
  const age = data?.age_seconds ?? null;
  const checked = loading
    ? copy.googleChecking
    : unavailable
      ? copy.googleStatusUnavailable
      : age !== null && age < 60
        ? copy.googleCheckedNow
        : copy.googleCheckedAgo.replace(
            "{count}",
            String(Math.max(1, Math.round((age ?? 0) / 60)))
          );
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-ink/[0.06] bg-white px-3.5 py-2 dark:border-fog/[0.06] dark:bg-ink">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <span
          aria-hidden
          className={`h-2 w-2 rounded-full ${
            loading
              ? "bg-ink/15 dark:bg-fog/15"
              : unavailable
                ? "bg-ink/25 dark:bg-fog/25"
                : stale
                  ? "bg-amber-500"
                  : "bg-emerald-500"
          }`}
        />
        <span className="font-semibold text-ink dark:text-fog">
          {copy.googleStatusTitle}
        </span>
        <span className="text-ink/65 dark:text-fog/65">{checked}</span>
        {stale && (
          <span className="text-[11px] font-semibold text-amber-600 dark:text-amber-400">
            {copy.googleStatusStale}
          </span>
        )}
      </div>
      <button
        type="button"
        onClick={onCheck}
        disabled={checking}
        className="rounded-lg px-2.5 py-1 text-[11px] font-bold text-deep-violet outline-none transition hover:bg-deep-violet/[0.06] focus-visible:ring-2 focus-visible:ring-deep-violet/40 disabled:opacity-50 dark:text-fog"
      >
        {checking ? copy.googleChecking : copy.googleCheckNow}
      </button>
    </div>
  );
}

/** Section key (from Google's edit status) → the tab that edits it. */
const SECTION_TAB: Record<
  string,
  { tab: string; label: (c: LocationsCopy) => string }
> = {
  name: { tab: "details", label: (c) => c.sectionName },
  phone: { tab: "details", label: (c) => c.fieldPhone },
  website: { tab: "details", label: (c) => c.fieldWebsite },
  address: { tab: "details", label: (c) => c.sectionAddress },
  categories: { tab: "categories", label: (c) => c.tabCategories },
  "hours.regular": { tab: "hours", label: (c) => c.tabHours },
  "hours.special": { tab: "special-hours", label: (c) => c.tabSpecialHours },
  "hours.more": { tab: "more-hours", label: (c) => c.tabMoreHours },
  service_area: { tab: "service-area", label: (c) => c.tabServiceArea },
  attributes: { tab: "attributes", label: (c) => c.tabAttributes },
  description: { tab: "description", label: (c) => c.tabDescription },
  opening_date: { tab: "description", label: (c) => c.openingDateLabel },
  services: { tab: "services", label: (c) => c.tabServices },
};

/** Tabs in display order, so the pending list reads like the tab bar. */
const SECTION_TAB_ORDER = [
  "details",
  "categories",
  "hours",
  "special-hours",
  "more-hours",
  "service-area",
  "attributes",
  "description",
  "services",
];

/** One pending change: the Google section, its label and where to edit it. */
type PendingChange = {
  section: string;
  label: string;
  tab: string;
  branches: { id: string; name: string }[];
};

/**
 * The short list of what the merchant changed that Google has not published
 * yet — only the pending ones. A live change needs no attention, and a
 * rejected one is already red inside its own tab, so mixing them here would
 * bury the thing this strip exists to answer: "what of mine is Google still
 * sitting on?"
 */
function PendingChanges({
  items,
  copy,
  onJump,
}: {
  items: PendingChange[];
  copy: LocationsCopy;
  onJump: (tab: string) => void;
}) {
  if (items.length === 0) return null;
  return (
    <div className="rounded-[10px] border border-amber-300/60 border-s-[3px] border-s-amber-500 bg-amber-50/70 px-3.5 py-2.5 dark:border-amber-500/25 dark:border-s-amber-400 dark:bg-amber-500/10">
      <div className="flex flex-wrap items-center gap-2">
        <span aria-hidden className="h-2 w-2 rounded-full bg-amber-500" />
        <span className="text-[12px] font-bold text-amber-800 dark:text-amber-300">
          {copy.pendingChangesTitle}
        </span>
        <span className="rounded-[8px] bg-amber-500/15 px-1.5 py-0.5 text-[11px] font-bold text-amber-800 dark:text-amber-300">
          {items.length}
        </span>
        <span className="text-[11.5px] text-amber-800/70 dark:text-amber-200/60">
          {copy.pendingChangesHint}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {items.map((item) => (
          <button
            key={item.section}
            type="button"
            onClick={() => onJump(item.tab)}
            title={
              item.branches.length > 0
                ? `${copy.pendingTabHint}: ${item.branches.map((branch) => branch.name).join(", ")}`
                : copy.pendingTabHint
            }
            className="inline-flex min-h-7 flex-col items-start justify-center rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-amber-800 outline-none transition hover:bg-amber-100 focus-visible:ring-2 focus-visible:ring-amber-500/50 dark:border-amber-500/30 dark:bg-ink dark:text-amber-300 dark:hover:bg-amber-500/10"
          >
            <span className="flex items-center gap-1.5">
              {item.label}
              {item.branches.length > 0 && (
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold">
                  {item.branches.length}
                </span>
              )}
              <span aria-hidden>&rarr;</span>
            </span>
            {item.branches.length > 0 && (
              <span className="mt-0.5 max-w-[280px] text-start text-[10px] font-normal text-amber-700/80 break-words dark:text-amber-200/70">
                {item.branches.map((branch) => branch.name).join(", ")}
              </span>
            )}
          </button>
        ))}
      </div>
    </div>
  );
}

/**
 * Google grades a whole field at once — it cannot tell us which individual
 * row is pending. A row is "waiting" only when its field is under review AND
 * the value we hold differs from what Google shows today. That is an
 * inference from two things Google does report, never a claim it made per row.
 */
function isPendingReview(status?: string | null): boolean {
  return status === "pending" || status === "draft";
}

function valuesDiffer(local: unknown, remote: unknown): boolean {
  if (local === remote) return false;
  try {
    return JSON.stringify(local ?? null) !== JSON.stringify(remote ?? null);
  } catch {
    return true;
  }
}

const PENDING_ROW_CLASS =
  "border-amber-400 bg-amber-50 dark:border-amber-500/50 dark:bg-amber-500/10";

function formatRegularDay(
  value: { open: string; close: string; closed: boolean; all_day?: boolean } | undefined,
  copy: LocationsCopy,
): string {
  if (!value) return copy.notSet;
  if (value.closed) return copy.closedLabel;
  if (value.all_day || (value.open === "00:00" && value.close === "00:00"))
    return copy.open24Hours;
  return `${value.open || "?"} - ${value.close || "?"}`;
}

/** Old (live on Google, struck through) → new (ours, applied on approval). */
function PendingDiff({
  before,
  after,
  copy,
  label,
  ltr = false,
}: {
  before: string | null | undefined;
  after: string | null | undefined;
  copy: LocationsCopy;
  label?: string;
  ltr?: boolean;
}) {
  if (before == null && after == null) return null;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-amber-200/70 pt-2 text-[11px] dark:border-amber-500/20">
      <span
        className="rounded bg-amber-500/15 px-1.5 py-0.5 font-bold text-amber-800 dark:text-amber-300"
        title={copy.pendingRowHint}
      >
        {label ?? copy.pendingOnGoogle}
      </span>
      {before != null && (
        <>
          <span dir={ltr ? "ltr" : undefined} className="line-through text-ink/65 dark:text-fog/65">{before}</span>
          <span aria-hidden className="font-bold text-amber-500">&rarr;</span>
        </>
      )}
      <span className={ltr ? "dir-ltr font-semibold text-amber-900 dark:text-amber-200" : "font-semibold text-amber-900 dark:text-amber-200"} dir={ltr ? "ltr" : undefined}>
        {after ?? copy.notSet}
      </span>
    </div>
  );
}

interface HealthCheck {
  key: string;
  label: string;
  status: "ok" | "warn" | "missing";
  points: number;
  max_points: number;
  fix: string;
  detail: string;
}

interface LocationHealth {
  listing_id: string;
  score: number;
  grade: "excellent" | "good" | "fair" | "poor";
  checks: HealthCheck[];
  counts: { ok: number; warn: number; missing: number };
}

type HealthCopy = {
  title: string;
  sub: string;
  grades: Record<LocationHealth["grade"], string>;
  fixNext: string;
  passing: string;
  allDone: string;
  loading: string;
  loadFail: string;
  points: (points: number, max: number) => string;
  aria: (score: number) => string;
  labels: Record<string, string>;
  fixes: Record<string, string>;
};

/**
 * English reads the API's own label/fix text (one source of truth with the
 * backend checks); Arabic overrides by check key and falls back to English
 * for anything not translated yet.
 */
const HEALTH_COPY: Record<"en" | "ar", HealthCopy> = {
  en: {
    title: "Profile health",
    sub: "What Google sees of this location, scored from the data Sayvors already has. Fix the top items to win more searches.",
    grades: { excellent: "Excellent", good: "Good", fair: "Needs work", poor: "Poor" },
    fixNext: "Fix next",
    passing: "Passing",
    allDone: "Everything checks out - this profile is complete.",
    loading: "Scoring this profile…",
    loadFail: "Could not score this profile.",
    points: (points, max) => `${points}/${max} pts`,
    aria: (score) => `Profile health score ${score} out of 100`,
    labels: {},
    fixes: {},
  },
  ar: {
    title: "صحة الملف",
    sub: "ما يراه Google لهذا الموقع، مُقيَّماً من البيانات الموجودة في Sayvors. أصلح الأعلى أولاً لتظهر في بحث أكثر.",
    grades: { excellent: "ممتاز", good: "جيد", fair: "يحتاج عملاً", poor: "ضعيف" },
    fixNext: "أصلح التالي",
    passing: "متوافق",
    allDone: "كل شيء سليم — هذا الملف مكتمل.",
    loading: "جارٍ تقييم الملف…",
    loadFail: "تعذّر تقييم الملف.",
    points: (points, max) => `${points}/${max} نقطة`,
    aria: (score) => `درجة صحة الملف ${score} من 100`,
    labels: {
      name: "اسم النشاط",
      address: "العنوان",
      phone: "رقم الهاتف",
      website: "الموقع الإلكتروني",
      description: "الوصف",
      categories: "التصنيفات",
      hours: "ساعات العمل",
      services: "الخدمات",
      attributes: "الخصائص",
      media: "الصور",
      recent_post: "منشور حديث",
    },
    fixes: {
      name: "حدّد اسم الموقع.",
      address: "أضف العنوان الكامل ليتمكن العملاء وMaps من إيجادك.",
      phone: "أضف رقم هاتف يمكن للعملاء الاتصال به.",
      website: "أضف موقعك الإلكتروني.",
      description: "اكتب 100 حرف على الأقل عما تقدمه.",
      categories: "اختر تصنيفاً رئيسياً وأضف تصنيفاً آخر مناسباً.",
      hours: "حدّد ساعات العمل لكل أيام الأسبوع.",
      services: "أعلن عن ثلاث خدمات على الأقل.",
      attributes: "حدّد ثلاث خصائص على الأقل (الدفع، الوصول، …).",
      media: "انشر خمس صور على الأقل — العملاء يثقون بالمكان الحقيقي.",
      recent_post: "انشر منشوراً على Google خلال آخر 30 يوماً.",
    },
  },
};

function CompletenessCard({ profile }: { profile: LocationSnapshot }) {
  const { locale } = useI18n();
  const hc = HEALTH_COPY[locale === "ar" ? "ar" : "en"];
  const [showPassing, setShowPassing] = useState(false);
  const query = useQuery({
    queryKey: ["location-health", profile.listing_id],
    queryFn: () =>
      apiFetch(`/api/v1/locations/${profile.listing_id}/health`) as Promise<LocationHealth>,
    staleTime: 60_000,
  });

  const card =
    "rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink";
  if (query.isPending) {
    return (
      <div className={card} aria-busy="true">
        <p className="text-[12px] text-ink/65 dark:text-fog/65">{hc.loading}</p>
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <div className={card}>
        <p className="text-[12px] font-semibold text-red-600">{hc.loadFail}</p>
      </div>
    );
  }

  const data = query.data;
  const notOk = data.checks.filter((c) => c.status !== "ok");
  const ok = data.checks.filter((c) => c.status === "ok");
  const tone =
    data.score >= 85 ? "text-emerald-600" : data.score >= 70 ? "text-amber-600" : "text-red-600";
  const bar =
    data.score >= 85 ? "bg-emerald-500" : data.score >= 70 ? "bg-amber-500" : "bg-red-500";
  const label = (c: HealthCheck) => hc.labels[c.key] ?? c.label;
  const fix = (c: HealthCheck) => hc.fixes[c.key] ?? c.fix;

  return (
    <div className={card}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-[14px] font-bold text-ink dark:text-fog">{hc.title}</h2>
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
            data.score >= 85
              ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
              : data.score >= 70
                ? "bg-amber-50 text-amber-700 ring-1 ring-amber-200"
                : "bg-red-50 text-red-600 ring-1 ring-red-200"
          }`}
        >
          {hc.grades[data.grade]}
        </span>
      </div>
      <p className="mt-0.5 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">{hc.sub}</p>

      <div className="mt-3 flex items-center gap-3">
        <p className={`font-display text-[30px] font-bold leading-none tabular-nums ${tone}`}>
          {data.score}
          <span className="text-[13px] font-semibold text-ink/65 dark:text-fog/65">/100</span>
        </p>
        <div
          className="h-2 flex-1 overflow-hidden rounded-full bg-ink/[0.06] dark:bg-fog/[0.08]"
          role="progressbar"
          aria-valuenow={data.score}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={hc.aria(data.score)}
        >
          <div className={`h-full rounded-full ${bar} transition-all`} style={{ width: `${data.score}%` }} />
        </div>
      </div>

      {notOk.length > 0 ? (
        <section className="mt-3">
          <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">
            {hc.fixNext}
          </p>
          <ul className="mt-1.5 space-y-1.5">
            {notOk.map((c) => (
              <li key={c.key} className="flex items-start gap-2 text-[12px]">
                <span
                  aria-hidden
                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ${
                    c.status === "missing"
                      ? "bg-red-500/15 text-red-600"
                      : "bg-amber-100 text-amber-700"
                  }`}
                >
                  {c.status === "missing" ? "✕" : "!"}
                </span>
                <span className="min-w-0">
                  <span className="font-semibold text-ink/80 dark:text-fog/80">{label(c)}</span>
                  <span className="text-ink/65 dark:text-fog/65"> · {fix(c)}</span>
                  {c.detail && (
                    <span className="block text-[10.5px] text-ink/65 dark:text-fog/65">{c.detail}</span>
                  )}
                </span>
                <span className="ml-auto shrink-0 text-[10px] tabular-nums text-ink/65 dark:text-fog/65">
                  {hc.points(c.points, c.max_points)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <p className="mt-3 text-[12px] font-semibold text-emerald-600">{hc.allDone}</p>
      )}

      {ok.length > 0 && (
        <div className="mt-3 border-t border-ink/[0.05] pt-2 dark:border-fog/[0.06]">
          <button
            type="button"
            onClick={() => setShowPassing((v) => !v)}
            aria-expanded={showPassing}
            className="text-[11px] font-semibold text-ink/65 transition hover:text-ink/70 dark:text-fog/65 dark:hover:text-fog/70"
          >
            {hc.passing} ({ok.length}) {showPassing ? "▾" : "▸"}
          </button>
          {showPassing && (
            <ul className="mt-1.5 grid gap-1 sm:grid-cols-2">
              {ok.map((c) => (
                <li
                  key={c.key}
                  className="flex items-center gap-2 text-[11.5px] text-ink/65 dark:text-fog/65"
                >
                  <span
                    aria-hidden
                    className="flex h-4 w-4 items-center justify-center rounded-full bg-emerald-100 text-[9px] font-bold text-emerald-700"
                  >
                    ✓
                  </span>
                  {label(c)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

// English day names are the wire format: the API matches them case-insensitively
// against MONDAY..SUNDAY, so they must stay English as object keys. Only the
// visible label is localised, via DAY_LABEL_KEYS.
const HOURS_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

const DAY_LABEL_KEYS = {
  Monday: "dayMonday",
  Tuesday: "dayTuesday",
  Wednesday: "dayWednesday",
  Thursday: "dayThursday",
  Friday: "dayFriday",
  Saturday: "daySaturday",
  Sunday: "daySunday",
} as const;

const dayLabel = (day: string, copy: LocationsCopy): string => {
  const key = DAY_LABEL_KEYS[day as keyof typeof DAY_LABEL_KEYS];
  return key ? copy[key] : day;
};

type LocationsCopy = ReturnType<typeof useI18n>["t"]["analytics"]["locations"];

/** Location status arrives from the API as an English slug ? label it. */
function statusLabel(status: string | null | undefined, copy: LocationsCopy): string {
  if (status === "active") return copy.statusActive;
  if (status === "inactive") return copy.statusInactive;
  return copy.statusUnknown;
}

/** Verification is colour + text, never colour alone. */
function VerificationBadge({
  verified,
  copy,
}: {
  verified: boolean;
  copy: LocationsCopy;
}) {
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-bold ${
        verified
          ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400"
          : "bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300"
      }`}
    >
      <span
        aria-hidden
        className={`h-1.5 w-1.5 rounded-full ${verified ? "bg-emerald-500" : "bg-amber-500"}`}
      />
      {verified ? copy.verified : copy.unverified}
    </span>
  );
}

/* -- Page ----------------------------------------- */

export interface LocationsExtrasContext {
  selectedId: string | null;
  isBulk: boolean;
  setActiveTab: (tab: string) => void;
}

export type LocationsExtras =
  | ReactNode
  | ((ctx: LocationsExtrasContext) => ReactNode);

export default function LocationsPage({
  extras,
  embedded = false,
  showNetworkMap = true,
  extraTab = null,
}: {
  extras?: LocationsExtras;
  /** Rendered inside Branches: drop the duplicate Locations header/tips. */
  embedded?: boolean;
  showNetworkMap?: boolean;
  /** Optional extra tab (e.g. Photos & posts) that renders `extras`. */
  extraTab?: { key: string; label: string } | null;
} = {}) {
  const queryClient = useQueryClient();
  const router = useRouter();
  const { t } = useI18n();
  const copy = t.analytics.locations;
  const [loading, setLoading] = useState(true);
  const [locations, setLocations] = useState<LocationOption[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<string>("details");
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [snapshot, setSnapshot] = useState<LocationSnapshot | null>(null);
  const [snapshots, setSnapshots] = useState<Record<string, LocationSnapshot>>({});
  const [fullProfile, setFullProfile] = useState<FullProfile | null>(null);
  // bulkProfiles derived from query below (after bulkProfilesQuery)
  const bulkProfileRequestRef = useRef(0);
  const [bulkEditOpen, setBulkEditOpen] = useState(false);
  const [confirmBulk, setConfirmBulk] = useState<null | {
    title: string;
    lines: string[];
    branches: { id: string; name: string }[];
    busy: boolean;
    onConfirm: () => void;
  }>(null);
  const [lastBulkFail, setLastBulkFail] = useState<null | {
    label: string;
    failed: BulkFailed[];
    onRetry: () => void;
  }>(null);
  const groupsQuery = useQuery({
    queryKey: ["locations", "groups"] as const,
    queryFn: async () => {
      const data = await apiFetch("/api/v1/locations/groups");
      return Array.isArray(data) ? (data as LocationGroup[]) : [];
    },
    staleTime: 60_000,
  });
  const groups = groupsQuery.data ?? [];
  const [groupsOpen, setGroupsOpen] = useState(false);

  const selectedGroupId = selectedId ? parseGroupValue(selectedId) : null;
  const selectedGroup = selectedGroupId
    ? groups.find((g) => g.id === selectedGroupId) ?? null
    : null;
  const isBulk = selectedId === ALL || selectedGroup !== null;
  /* A group narrows the bulk scope to its own members. Locations the group
     references but that are no longer connected are dropped rather than
     shown as permanently failing. Memoised because the bulk-profile effect
     keys on it � a fresh array each render would refetch on every keystroke. */
  const bulkBranches = useMemo(
    () =>
      isBulk
        ? (selectedGroup
            ? locations
                .filter((l) => selectedGroup.listing_ids.includes(l.id))
                .map((l) => ({ id: l.id, name: l.name }))
            : locations.map((l) => ({ id: l.id, name: l.name })))
        : [],
    [isBulk, selectedGroup, locations],
  );

  const showBanner = (kind: "ok" | "err", text: string) => setBanner({ kind, text });

  // Bulk pending badges read the per-branch profiles, not the list snapshots.
  // Refresh those profiles after every fan-out so a successful Google push
  // immediately replaces stale accepted/rejected state with pending state.
  const refreshBulkProfiles = async (ids: string[]) => {
    const requestId = ++bulkProfileRequestRef.current;
    const fresh: Record<string, FullProfile> = {};
    const failedIds: string[] = [];
    await Promise.all(
      ids.map(async (id) => {
        try {
          fresh[id] = (await apiFetch(`/api/v1/locations/${id}`)) as FullProfile;
        } catch (error) {
          failedIds.push(id);
          Sentry.captureMessage("Bulk location Google status refresh failed", {
            level: "warning",
            extra: {
              branchId: id,
              error: error instanceof Error ? error.message : String(error),
            },
          });
          // Keep the last known profile for this branch; the save result above
          // still tells the merchant whether the write itself succeeded.
        }
      }),
    );
    if (requestId !== bulkProfileRequestRef.current) {
      return { profiles: {}, failedIds };
    }
    if (Object.keys(fresh).length > 0) {
      queryClient.setQueryData<Record<string, FullProfile>>(
        ["locations", "bulk-profiles", bulkIds],
        (prev = {}) => ({ ...prev, ...fresh }),
      );
    }
    return { profiles: fresh, failedIds };
  };

  const statusRefreshWarning = (
    failedIds: string[],
    targets: { id: string; name: string }[],
  ) => {
    if (failedIds.length === 0) return "";
    const names = failedIds.map(
      (id) => targets.find((target) => target.id === id)?.name ?? id,
    );
    return ` ${copy.googleStatusRefreshWarning.replace("{branches}", names.join(", "))}`;
  };

  const saveProfile = async (patch: Record<string, unknown>, okText: string) => {
    if (!selectedId) return;
    try {
      const updated = await apiFetch(`/api/v1/locations/${selectedId}`, {
        method: "PUT",
        body: JSON.stringify(patch),
      });
      setFullProfile(updated as FullProfile);
      const pushed = (updated as FullProfile)?.google_pushed ?? [];
      const skipped = (updated as FullProfile)?.google_skipped ?? {};
      const failed = Object.entries(skipped);
      if (failed.length > 0) {
        showBanner(
          "err",
          `${okText} Saved in Sayvors, but Google rejected: ${failed
            .map(([section, reason]) => `${section} (${reason})`)
            .join("; ")}.`,
        );
        return;
      }
      showBanner(
        "ok",
        pushed.length > 0
          ? `${okText} � Synced to Google (${pushed.join(", ")}).`
          : okText,
      );
    } catch (e) {
      showBanner("err", e instanceof Error ? e.message.slice(0, 160) : "Could not save.");
    }
  };

  // -- Bulk fan-out: same patch ? every branch, per-branch results --
  const runBulkProfile = async (
    label: string,
    patch: Record<string, unknown>,
    ids?: string[],
  ): Promise<{ ok: number; failed: BulkFailed[]; rejected: BulkFailed[] }> => {
    const targets = (ids ?? bulkBranches.map((b) => b.id)).map((id) => ({
      id,
      name: locations.find((l) => l.id === id)?.name ?? id,
    }));
    const failed: BulkFailed[] = [];
    // Google can refuse a section while the local save still lands: the API
    // answers 200 with google_skipped populated. Counting that as "saved"
    // would tell the merchant Google has it when it does not.
    const rejected: BulkFailed[] = [];
    let ok = 0;
    await Promise.all(
      targets.map(async (t) => {
        try {
          const updated = (await apiFetch(`/api/v1/locations/${t.id}`, {
            method: "PUT",
            body: JSON.stringify(patch),
          })) as FullProfile;
          const refused = Object.entries(updated?.google_skipped ?? {});
          if (refused.length > 0) {
            rejected.push({
              id: t.id,
              name: t.name,
              error: refused.map(([s, r]) => `${s} (${r})`).join("; "),
            });
            return;
          }
          ok++;
        } catch (e) {
          failed.push({
            id: t.id,
            name: t.name,
            error: e instanceof Error ? e.message.slice(0, 120) : "Failed",
          });
        }
      })
    );
    // Refresh the visible profiles.
    const { profiles: fresh, failedIds: statusFailedIds } =
      await refreshBulkProfiles(targets.map((t) => t.id));
    if (!isBulk && selectedId && fresh[selectedId]) setFullProfile(fresh[selectedId]);
    const total = targets.length;
    const statusWarning = statusRefreshWarning(statusFailedIds, targets);
    if (failed.length === 0 && rejected.length === 0) {
      showBanner(
        statusFailedIds.length > 0 ? "err" : "ok",
        `${label} saved to all ${total} branch${total === 1 ? "" : "es"}.${statusWarning}`,
      );
    } else if (failed.length > 0) {
      showBanner(
        "err",
        `${label} saved to ${ok + rejected.length} of ${total} � failed: ${failed.map((f) => f.name).join(", ")}.${statusWarning}`
      );
    } else {
      // Everything saved locally, but Google refused a section on some
      // branches. Say so � the badge on those branches says the same thing.
      showBanner(
        "err",
        `${label} saved to all ${total} branches, but Google rejected it on ${rejected.map((f) => f.name).join(", ")}.${statusWarning}`
      );
    }
    return { ok, failed, rejected };
  };

  const runBulkDetails = async (
    data: { phone?: string; website?: string },
    ids?: string[],
  ): Promise<{ ok: number; failed: BulkFailed[]; rejected: BulkFailed[] }> => {
    const targets = (ids ?? bulkBranches.map((b) => b.id)).map((id) => ({
      id,
      name: locations.find((l) => l.id === id)?.name ?? id,
    }));
    const failed: BulkFailed[] = [];
    // Google can refuse a section while the local save still lands: the API
    // answers 200 with google_skipped populated. Counting that as "saved"
    // would tell the merchant Google has it when it does not.
    const rejected: BulkFailed[] = [];
    let ok = 0;
    await Promise.all(
      targets.map(async (t) => {
        try {
          const updated = (await apiFetch(`/api/v1/locations/${t.id}`, {
            method: "PUT",
            body: JSON.stringify({
              ...(data.phone !== undefined ? { phone: data.phone || undefined } : {}),
              ...(data.website !== undefined ? { website: data.website || undefined } : {}),
            }),
          })) as FullProfile;
          const refused = Object.entries(updated?.google_skipped ?? {});
          if (refused.length > 0) {
            rejected.push({
              id: t.id,
              name: t.name,
              error: refused.map(([s, r]) => `${s} (${r})`).join("; "),
            });
            return;
          }
          ok++;
        } catch (e) {
          failed.push({
            id: t.id,
            name: t.name,
            error: e instanceof Error ? e.message.slice(0, 120) : "Failed",
          });
        }
      })
    );
    try {
      const list = (await apiFetch("/api/v1/locations")) as LocationSnapshot[];
      const byId: Record<string, LocationSnapshot> = {};
      for (const c of list) byId[c.listing_id] = c;
      setSnapshots(byId);
    } catch {
      /* non-fatal */
    }
    const { failedIds: statusFailedIds } = await refreshBulkProfiles(
      targets.map((t) => t.id),
    );
    const total = targets.length;
    const statusWarning = statusRefreshWarning(statusFailedIds, targets);
    if (failed.length === 0 && rejected.length === 0) {
      showBanner(
        statusFailedIds.length > 0 ? "err" : "ok",
        `Details saved to all ${total} branch${total === 1 ? "" : "es"}.${statusWarning}`,
      );
    } else if (failed.length > 0) {
      showBanner(
        "err",
        `Details saved to ${ok + rejected.length} of ${total} � failed: ${failed.map((f) => f.name).join(", ")}.${statusWarning}`
      );
    } else {
      // Everything saved locally, but Google refused a section on some
      // branches. Say so � the badge on those branches says the same thing.
      showBanner(
        "err",
        `Details saved to all ${total} branches, but Google rejected it on ${rejected.map((f) => f.name).join(", ")}.${statusWarning}`
      );
    }
    return { ok, failed, rejected };
  };

  // Bulk entry point for LocationProfile tabs: opens the confirm sheet,
  // then fans the patch out to every branch on confirm.
  const bulkSaveProfile = (
    tabLabel: string,
    patch: Record<string, unknown>,
    lines: string[],
  ) => {
    if (!bulk) return Promise.resolve();
    requestBulkSave(
      `Apply ${tabLabel} to all branches?`,
      lines,
      () => runBulkProfile(tabLabel, patch),
      tabLabel,
      (ids) => runBulkProfile(tabLabel, patch, ids),
    );
    return Promise.resolve();
  };

  // After any fan-out: keep a retry handle while failures remain.
  const finishBulkRun = (
    retryLabel: string,
    retryRun: (ids: string[]) => Promise<{ ok: number; failed: BulkFailed[] }>,
    failed: BulkFailed[],
  ) => {
    if (failed.length === 0) {
      setLastBulkFail(null);
      return;
    }
    setLastBulkFail({
      label: retryLabel,
      failed,
      onRetry: () => {
        setLastBulkFail(null);
        void retryRun(failed.map((f) => f.id)).then(({ failed: still }) =>
          finishBulkRun(retryLabel, retryRun, still)
        );
      },
    });
  };

  // Open the bulk confirm sheet; the fan-out runs only on confirm.
  const requestBulkSave = (
    title: string,
    lines: string[],
    run: () => Promise<{ ok: number; failed: BulkFailed[] }>,
    retryLabel: string,
    retryRun: (ids: string[]) => Promise<{ ok: number; failed: BulkFailed[] }>,
  ) => {
    setLastBulkFail(null);
    setConfirmBulk({
      title,
      lines,
      branches: bulkBranches,
      busy: false,
      onConfirm: () => {
        setConfirmBulk((prev) => (prev ? { ...prev, busy: true } : prev));
        void run().then(({ failed }) => {
          setConfirmBulk(null);
          finishBulkRun(retryLabel, retryRun, failed);
        });
      },
    });
  };

  const locationsQuery = useQuery({
    queryKey: ["locations", "list"],
    queryFn: async () => {
      // Native Google listings only. /locations already returns the merged
      // profile fields (address/phone/website/rating), so the page does not
      // read any second provider.
      try {
        const list = (await apiFetch("/api/v1/locations")) as LocationSnapshot[];
        const byId: Record<string, LocationSnapshot> = {};
        const opts = list.map((l) => {
          byId[l.listing_id] = l;
          return {
            id: l.listing_id,
            name: l.name,
            address: l.address ?? "",
            status: l.status,
            is_verified: l.is_verified ?? false,
          };
        });
        const selectedId = preferredLocationId(opts);
        return {
          snapshots: byId,
          snapshot: selectedId ? byId[selectedId] ?? null : null,
          locations: opts,
          selectedId,
        };
      } catch {
        return { snapshots: {}, snapshot: null, locations: [], selectedId: null };
      }
    },
    staleTime: 5 * 60 * 1000,
  });

  useEffect(() => {
    const d = locationsQuery.data;
    if (!d) return;
    setSnapshots(d.snapshots);
    setSnapshot(d.snapshot);
    setLocations(d.locations);
    try {
      const branchParam = new URLSearchParams(window.location.search).get("branch");
      if (branchParam && d.locations.some((l) => l.id === branchParam)) {
        setSelectedId(branchParam);
      } else if (d.selectedId) {
        setSelectedId((prev) => prev ?? d.selectedId);
      }
    } catch {
      if (d.selectedId) setSelectedId((prev) => prev ?? d.selectedId);
    }
    setLoading(false);
  }, [locationsQuery.data]);

  useEffect(() => {
    if (locationsQuery.isError) setLoading(false);
  }, [locationsQuery.isError]);

   const selectedLocation = isBulk ? null : (locations.find((l) => l.id === selectedId) ?? locations[0] ?? null);

   // Google Maps link for the selected location. The synced maps_url is exact;
   // the search fallback still lands the user on the right place when a
   // location has no Google listing yet (unverified branches).
   const selectedMapsUrl = useMemo(() => {
     if (!selectedLocation) return null;
     const direct = snapshots[selectedLocation.id]?.maps_url ?? null;
     if (direct) return direct;
     const query = [selectedLocation.name, selectedLocation.address]
       .filter(Boolean)
       .join(" ");
     return query
       ? `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`
       : null;
   }, [selectedLocation, snapshots]);

   // Keep the displayed snapshot scoped to the selected branch.
   useEffect(() => {
     if (!selectedId || isBulk) return;
     setSnapshot((prev) => {
       const next = snapshots[selectedId] ?? null;
       return prev?.listing_id === next?.listing_id ? prev : next;
     });
   }, [selectedId, snapshots, isBulk]);

   // Bulk mode: load every branch profile in scope for "varies" comparison.
    const bulkIds = isBulk ? bulkBranches.map((b) => b.id).sort().join(",") : "";
    const bulkProfilesQuery = useQuery({
      queryKey: ["locations", "bulk-profiles", bulkIds] as const,
      queryFn: async () => {
        const entries = await Promise.all(
          bulkBranches.map(async (l) => {
            try {
              const data = await apiFetch(`/api/v1/locations/${l.id}`);
              return [l.id, data as FullProfile] as const;
            } catch {
              return null;
            }
          }),
        );
        const map: Record<string, FullProfile> = {};
        for (const e of entries) if (e) map[e[0]] = e[1];
        return map;
      },
      enabled: isBulk && bulkBranches.length > 0,
      staleTime: 60_000,
    });
    const bulkProfiles = isBulk ? (bulkProfilesQuery.data ?? {}) : {};

   // Per-field "varies across branches" set for bulk mode.
   const bulkVaries = useMemo(() => {
     const set = new Set<string>();
     if (!isBulk || bulkBranches.length < 2) return set;
     const ids = bulkBranches.map((b) => b.id);
     const differs = (fn: (id: string) => unknown) => {
       const vals = ids.map((id) => JSON.stringify(fn(id) ?? null));
       return new Set(vals).size > 1;
     };
     if (differs((id) => snapshots[id]?.phone || "")) set.add("phone");
     if (differs((id) => snapshots[id]?.website || "")) set.add("website");
     if (differs((id) => bulkProfiles[id]?.categories?.primary || "")) set.add("primary");
     if (differs((id) => bulkProfiles[id]?.categories?.additional ?? [])) set.add("additional");
     if (differs((id) => bulkProfiles[id]?.hours?.regular ?? {})) set.add("hours");
     if (differs((id) => bulkProfiles[id]?.hours?.special ?? [])) set.add("special");
     if (differs((id) => bulkProfiles[id]?.hours?.more ?? [])) set.add("more");
     if (differs((id) => bulkProfiles[id]?.service_area ?? [])) set.add("service_area");
     if (differs((id) => bulkProfiles[id]?.attributes ?? {})) set.add("attributes");
     if (differs((id) => bulkProfiles[id]?.description || "")) set.add("description");
     return set;
    }, [isBulk, bulkBranches, snapshots, bulkProfiles]);

const bulk: BulkScope | null = isBulk
      ? {
          branches: bulkBranches,
          varies: bulkVaries,
          fieldValues: Object.fromEntries(
            ["phone", "website"].map((f) => [
              f,
              Object.fromEntries(
                bulkBranches.map((l) => {
                  const c = snapshots[l.id];
                  const v = f === "phone" ? c?.phone : c?.website;
                  return [l.id, (v ?? "").trim()];
                })
              ),
            ])
          ),
        }
      : null;


   // The services tab has its own branch picker, so it stays reachable in
   // bulk mode: a group opens the services of exactly its branches.
   useEffect(() => {
     if (!isBulk && activeTab === "services" && !selectedId) setActiveTab("details");
   }, [isBulk, activeTab, selectedId]);

   // Load the merged profile (Google snapshot + Sayvors store) per location.
   // Bulk mode has no single profile � tabs use blank templates instead.
    const fullProfileQuery = useQuery({
      queryKey: ["locations", "profile", selectedId] as const,
      queryFn: () => apiFetch(`/api/v1/locations/${selectedId}`) as Promise<FullProfile>,
      enabled: !!selectedId && !isBulk,
      staleTime: 60_000,
    });
    const attributeMetadataQuery = useQuery({
      queryKey: [
        "locations",
        "attribute-metadata",
        selectedId,
        fullProfile?.categories?.primary ?? "",
      ] as const,
      queryFn: () =>
        apiFetch(
          `/api/v1/locations/${selectedId}/attributes`
        ) as Promise<AttributeMetadataItem[]>,
      enabled: !!selectedId && !isBulk && activeTab === "attributes",
      staleTime: 5 * 60_000,
      retry: 1,
    });
    const bulkAttributeMetadataQuery = useQuery({
      queryKey: [
        "locations",
        "bulk-attribute-metadata",
        isBulk ? bulkBranches.map((branch) => branch.id).sort().join(",") : "",
      ] as const,
      queryFn: async () => {
        const entries = await Promise.all(
          bulkBranches.map(async (branch) => {
            try {
              const data = (await apiFetch(
                `/api/v1/locations/${branch.id}/attributes`
              )) as AttributeMetadataItem[];
              return [branch.id, data] as const;
            } catch {
              return [branch.id, [] as AttributeMetadataItem[]] as const;
            }
          })
        );
        return Object.fromEntries(entries) as Record<string, AttributeMetadataItem[]>;
      },
      enabled: isBulk && activeTab === "attributes" && bulkBranches.length > 0,
      staleTime: 5 * 60_000,
      retry: 1,
    });
    const bulkAttributeMetadata = useMemo(() => {
      if (!isBulk) return undefined;
      const byId = new Map<string, AttributeMetadataItem>();
      const byBranch = bulkAttributeMetadataQuery.data ?? {};
      for (const branch of bulkBranches) {
        for (const item of byBranch[branch.id] ?? []) {
          if (item.deprecated || byId.has(item.id)) continue;
          byId.set(item.id, item);
        }
      }
      return Array.from(byId.values());
    }, [isBulk, bulkBranches, bulkAttributeMetadataQuery.data]);
    useEffect(() => {
      if (!selectedId || isBulk) {
        setFullProfile(null);
        return;
      }
      if (fullProfileQuery.data) setFullProfile(fullProfileQuery.data as FullProfile);
      if (fullProfileQuery.isError) setFullProfile(null);
    }, [selectedId, isBulk, fullProfileQuery.data, fullProfileQuery.isError]);

    // Google's edit lifecycle, polled while the page is open. The server
    // caches the snapshot and picks the cadence (60s while something is in
    // review, 5 min once everything is live), so open tabs never multiply
    // the project's Google quota.
    const statusQuery = useQuery({
      queryKey: ["locations", "google-status", selectedId],
      enabled: !!selectedId && !isBulk,
      queryFn: async () =>
        ({
          listingId: selectedId,
          ...((await apiFetch(
            `/api/v1/locations/${selectedId}/google-status`
          )) as GoogleStatusResponse),
        }) as GoogleStatusResponse,
      refetchInterval: (query) => {
        if (
          typeof document !== "undefined" &&
          document.visibilityState !== "visible"
        ) {
          return false;
        }
        const data = query.state.data as GoogleStatusResponse | undefined;
        return (data?.next_poll_after ?? 60) * 1000;
      },
      refetchIntervalInBackground: false,
      staleTime: 30_000,
      retry: 1,
    });

    // Merge each poll into the profile the tabs already read, so every
    // section badge and "Currently on Google" panel updates in place.
    useEffect(() => {
      const data = statusQuery.data;
      if (!data) return;
      setFullProfile((prev) =>
        prev && (!data.listingId || data.listingId === prev.listing_id)
          ? {
              ...prev,
              google_status: data.sections,
              google_current: data.current,
              google_checked_at: data.checked_at,
            }
          : prev
      );
    }, [statusQuery.data]);

    const [checking, setChecking] = useState(false);
    const checkGoogleNow = async () => {
      if (!selectedId || isBulk) return;
      setChecking(true);
      try {
        // force=true bypasses the cache TTL on the server but still respects
        // the per-minute budget, so one user cannot spend the quota.
        const data = (await apiFetch(
          `/api/v1/locations/${selectedId}/google-status?force=true`
        )) as GoogleStatusResponse;
        queryClient.setQueryData(
          ["locations", "google-status", selectedId],
          { ...data, listingId: selectedId }
        );
      } catch {
        /* keep the last known status; the age line still tells the truth */
      } finally {
        setChecking(false);
      }
    };

    // Use fullProfile.name (actual business name) over the list snapshot when available.
    useEffect(() => {
      const name = fullProfile?.name?.trim();
      if (!name || !selectedId) return;
      setLocations((prev) =>
        prev.map((l) => (l.id === selectedId ? { ...l, name } : l))
      );
    }, [fullProfile, selectedId]);


  const tabs = [
    { key: "details", label: copy.tabDetails },
    { key: "categories", label: copy.tabCategories },
    { key: "hours", label: copy.tabHours },
    { key: "special-hours", label: copy.tabSpecialHours },
    { key: "more-hours", label: copy.tabMoreHours },
    { key: "service-area", label: copy.tabServiceArea },
    { key: "attributes", label: copy.tabAttributes },
    { key: "description", label: copy.tabDescription },
    { key: "services", label: copy.tabServices },
    ...(extraTab && !isBulk ? [extraTab] : []),
  ];
  const isExtrasTab = Boolean(extraTab && !isBulk && activeTab === extraTab.key);
  useEffect(() => {
    if (extraTab && isBulk && activeTab === extraTab.key) setActiveTab("details");
  }, [extraTab, isBulk, activeTab]);

  // Visual grouping only: profile fields, then hours, then reach. The keys and
  // handlers are untouched; this only decides the order the buttons appear in.
  const tabGroups: string[][] = [
    ["details", "categories", "description", "attributes"],
    ["hours", "special-hours", "more-hours"],
    ["service-area", "services"],
    ...(extraTab ? [[extraTab.key]] : []),
  ];

  // Google's review queue: the sections the merchant changed that are not
  // live yet. Single-branch mode reads the polled profile; bulk mode groups
  // the loaded branch profiles and is refreshed immediately after a fan-out.
  const pendingChanges = useMemo<PendingChange[]>(() => {
    if (isBulk) {
      const branchesBySection = new Map<
        string,
        { id: string; name: string }[]
      >();
      for (const branch of bulkBranches) {
        for (const [section, entry] of Object.entries(
          bulkProfiles[branch.id]?.google_status ?? {},
        )) {
          // Drafts are saved but unpublished, so they wait on Google too.
          if (entry?.stage !== "pending" && entry?.stage !== "draft") continue;
          const meta = SECTION_TAB[section];
          if (!meta) continue;
          const branches = branchesBySection.get(section) ?? [];
          if (!branches.some((candidate) => candidate.id === branch.id)) {
            branches.push({ id: branch.id, name: branch.name });
          }
          branchesBySection.set(section, branches);
        }
      }
      const items: PendingChange[] = [];
      for (const [section, branches] of branchesBySection) {
        const meta = SECTION_TAB[section];
        items.push({
          section,
          label: meta.label(copy),
          tab: meta.tab,
          branches,
        });
      }
      items.sort(
        (a, b) =>
          SECTION_TAB_ORDER.indexOf(a.tab) - SECTION_TAB_ORDER.indexOf(b.tab),
      );
      return items;
    }
    if (!fullProfile) return [];
    const items: PendingChange[] = [];
    for (const [section, entry] of Object.entries(
      fullProfile.google_status ?? {},
    )) {
      // Drafts are saved but unpublished, so they wait on Google too.
      if (entry?.stage !== "pending" && entry?.stage !== "draft") continue;
      const meta = SECTION_TAB[section];
      if (!meta) continue;
      items.push({ section, label: meta.label(copy), tab: meta.tab, branches: [] });
    }
    items.sort(
      (a, b) =>
        SECTION_TAB_ORDER.indexOf(a.tab) - SECTION_TAB_ORDER.indexOf(b.tab),
    );
    return items;
  }, [isBulk, bulkBranches, bulkProfiles, fullProfile, copy]);

  const pendingTabs = useMemo(
    () => new Set(pendingChanges.map((item) => item.tab)),
    [pendingChanges],
  );

  // What Google shows today, per branch, for the whole bulk scope. A bulk
  // save changes every branch at once, so the merchant needs to see each
  // branch's live value before they change it.
  const bulkCurrent = useMemo(() => {
    const out: Record<string, { id: string; name: string; lines: string[] }[]> = {};
    if (!isBulk) return out;
    for (const branch of bulkBranches) {
      const current = bulkProfiles[branch.id]?.google_current;
      if (!current) continue;
      for (const [section, value] of Object.entries(current as Record<string, unknown>)) {
        const lines = googleCurrentLines(section, value, copy);
        if (!lines.length) continue;
        (out[section] ??= []).push({ id: branch.id, name: branch.name, lines });
      }
    }
    return out;
  }, [isBulk, bulkBranches, bulkProfiles, copy]);

  // The live service list per branch, for the bulk scope.
  const bulkServices = useMemo(
    () =>
      (bulkCurrent["services"] ?? []).map((row) => ({
        id: row.id,
        name: row.name,
        services: row.lines.map((name) => ({ name })),
      })),
    [bulkCurrent],
  );

  // Groups are shared across pages, so fetch once on mount and refresh from
  // the modal. A failure here must not block the page � groups are optional.

  // Deep links: /dashboard/locations?tab=hours etc.
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const tab = params.get("section") ?? params.get("tab");
      if (tab && tabs.some((t) => t.key === tab)) setActiveTab(tab);
    } catch {
      /* non-browser or malformed query � ignore */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Stable identity for the map: a fresh array every render would re-run the
  // map effect (and re-geocode) on every parent update.
  const mapLocations = useMemo(
    () =>
      locations.map((l) => {
        const snap = snapshots[l.id];
        return {
          id: l.id,
          name: l.name,
          address: l.address,
          rating: snap?.rating ?? null,
          reviews: snap?.reviews ?? null,
          is_verified: snap?.is_verified ?? false,
          latitude: snap?.latitude ?? null,
          longitude: snap?.longitude ?? null,
          logoUrl: snap?.logo_url ?? null,
          mapsUrl: snap?.maps_url ?? null,
          status: l.status,
        };
      }),
    [locations, snapshots]
  );
  const hasExpired = locations.some((l) => l.status === "expired");

  return (
    <div className="h-full space-y-5 overflow-y-auto p-4 sm:p-6">
      {/* Header — the Branches section already supplies the title/subtitle. */}
      <div className="flex flex-col gap-3">
        {!embedded && (
        <div className="flex flex-col gap-1">
          <div className="flex items-center gap-2">
            <h1 className="text-[20px] font-bold tracking-tight text-ink dark:text-fog">{copy.title}</h1>
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${hasExpired ? "bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-400" : locations.length ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400" : "bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-400"}`}>
              {hasExpired ? copy.googleExpired : locations.length ? copy.googleConnected : copy.googleNotConnected}
            </span>
          </div>
          <p className="text-[13px] text-ink/65 dark:text-fog/65">{copy.subtitle}</p>
          <Link
            href="/dashboard/help#verification"
            className="inline-flex text-[11px] font-semibold text-deep-violet underline underline-offset-2"
          >
            {copy.helpVerified}
          </Link>
          {hasExpired && (
            <p className="rounded-[8px] border border-amber-500/20 bg-amber-50 px-3.5 py-2 text-[12px] text-amber-800 dark:border-amber-400/20 dark:bg-amber-900/20 dark:text-amber-200">
              {copy.reconnectGoogle}
            </p>
          )}
        </div>
        )}
        {embedded && hasExpired && (
          <p className="rounded-[8px] border border-amber-500/20 bg-amber-50 px-3.5 py-2 text-[12px] text-amber-800 dark:border-amber-400/20 dark:bg-amber-900/20 dark:text-amber-200">
            {copy.reconnectGoogle}
          </p>
        )}

        {/* Branch switcher + actions. Same values and handlers as before:
            this pass only changes the surface. */}
        <div className="rounded-[12px] border border-ink/[0.07] bg-white p-3 shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none sm:p-4">
          <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
            <div className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center">
              <div className="relative min-w-0 flex-1 sm:max-w-[380px]">
                <select
                  aria-label={copy.title}
                  value={selectedId ?? ""}
                  onChange={(e) => {
                    setSelectedId(e.target.value);
                    setLastBulkFail(null);
                  }}
                  className="h-10 w-full appearance-none rounded-[8px] border border-ink/[0.08] bg-white pl-3 pr-9 text-[13px] font-semibold text-ink outline-none transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet dark:border-fog/[0.08] dark:bg-ink dark:text-fog"
                >
                  {locations.length > 1 && (
                    <option value={ALL}>{copy.allBranches.replace("{count}", String(locations.length))}</option>
                  )}
                  {groups.map((g) => (
                    <option key={g.id} value={groupValue(g.id)}>
                      {g.name} ({g.listing_ids.filter((id) => locations.some((l) => l.id === id)).length})
                    </option>
                  ))}
                  {locations.map((loc) => (
                    <option key={loc.id} value={loc.id}>
                      {loc.name} — {loc.is_verified ? copy.verified : copy.unverified}
                    </option>
                  ))}
                  {locations.length === 0 && <option value="">{copy.noLocations}</option>}
                </select>
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className="pointer-events-none absolute end-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink/65 dark:text-fog/65">
                  <path d="M4 6l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </div>
              {!isBulk && selectedLocation && (
                <div className="flex flex-wrap items-center gap-2">
                  <VerificationBadge
                    verified={selectedLocation.is_verified === true}
                    copy={copy}
                  />
                  {selectedMapsUrl && (
                    <a
                      href={selectedMapsUrl}
                      target="_blank"
                      rel="noreferrer"
                      title={`${copy.viewOnMaps}: ${selectedLocation.name}`}
                      className="inline-flex h-8 items-center gap-1.5 rounded-[8px] px-2.5 text-[11.5px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] hover:text-deep-violet dark:text-fog/60 dark:hover:bg-fog/[0.06] dark:hover:text-violet-soft"
                    >
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-3.5 w-3.5" aria-hidden>
                        <path d="M12 21s7-5.1 7-11a7 7 0 1 0-14 0c0 5.9 7 11 7 11Z" strokeLinejoin="round" />
                        <circle cx="12" cy="10" r="2.5" />
                      </svg>
                      {copy.viewOnMaps}
                    </a>
                  )}
                </div>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2 sm:flex sm:items-center">
              <button
                onClick={() => setGroupsOpen(true)}
                className="inline-flex h-9 items-center justify-center rounded-[8px] border border-ink/[0.08] bg-white px-3.5 text-[12px] font-semibold text-ink/70 transition hover:bg-ink/[0.04] dark:border-fog/[0.08] dark:bg-ink dark:text-fog/70 dark:hover:bg-fog/[0.06]"
              >
                {copy.manageGroups}
                {groups.length > 0 && (
                  <span className="ms-1.5 rounded-full bg-deep-violet/10 px-1.5 py-0.5 text-[10px] font-bold text-deep-violet dark:bg-violet-soft/15 dark:text-violet-soft">
                    {groups.length}
                  </span>
                )}
              </button>
              <button
                onClick={() => setBulkEditOpen(true)}
                title={copy.bulkEditCsvTitle}
                className="inline-flex h-9 items-center justify-center rounded-[8px] border border-ink/[0.08] bg-white px-3.5 text-[12px] font-semibold text-ink/70 transition hover:bg-ink/[0.04] dark:border-fog/[0.08] dark:bg-ink dark:text-fog/70 dark:hover:bg-fog/[0.06]"
              >
                {copy.bulkEditCsv}
              </button>
              <button
                onClick={() => router.push("/dashboard/locations/new")}
                title={copy.createLocationTitle}
                data-tour="add-location"
                className="col-span-2 inline-flex h-9 items-center justify-center rounded-[8px] bg-deep-violet px-3.5 text-[12px] font-semibold text-white shadow-sm transition hover:bg-deep-violet/90 dark:bg-violet-soft dark:text-ink dark:hover:bg-violet-soft/90 sm:col-span-1"
              >
                {copy.createLocation}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Multi-location hint */}
      {!embedded && locations.length > 0 && !isBulk && (
        <p className="rounded-[8px] border border-ink/[0.06] bg-white/60 p-3 text-[12px] text-ink/65 dark:border-fog/[0.06] dark:bg-ink/60 dark:text-fog/65">
          {copy.multiLocationHint}
        </p>
      )}

      {/* Verification help: short tips, not an essay. Remount per branch so the
          card opens fresh (expanded only while that branch is unverified).
          Inside Branches this lives on the Verification settings page. */}
      {!embedded && !isBulk && selectedLocation && (
        <VerificationGuide
          key={selectedLocation.id}
          verified={selectedLocation.is_verified === true}
        />
      )}

      {/* Bulk scope banner � unmissable: button labels and receipts repeat it */}
      {isBulk && locations.length > 0 && (
        <div className="rounded-[8px] border-2 border-amber-300 bg-amber-50 p-3 text-[12.5px] dark:border-amber-500/40 dark:bg-amber-500/[0.08]">
          <p className="font-bold text-amber-800 dark:text-amber-200">
            {copy.bulkEditingAll
              .replace("{count}", String(locations.length))
              .replace("{branches}", locations.map((l) => l.name).join(", "))}
          </p>
          <p className="mt-0.5 text-amber-700/80 dark:text-amber-200/70">
            {copy.bulkEditingAllSub}
          </p>
        </div>
      )}

      {/* Banner */}
      {banner && (
        <div className={`rounded-[8px] border p-3 text-[13px] ${banner.kind === "ok" ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-red-200 bg-red-50 text-red-700"}`}>
          <div className="flex items-center justify-between gap-3">
            <span>{banner.text}</span>
            <button className="shrink-0 text-[12px] underline underline-offset-2" onClick={() => setBanner(null)}>{copy.dismiss}</button>
          </div>
        </div>
      )}

      {/* Bulk retry � re-runs the same save for failed branches only */}
      {lastBulkFail && (
        <div className="flex items-center justify-between gap-3 rounded-[8px] border border-red-200 bg-red-50 p-3 text-[13px] text-red-700">
          <span>
            {lastBulkFail.label} failed on: {lastBulkFail.failed.map((f) => f.name).join(", ")}.
          </span>
          <button
            onClick={lastBulkFail.onRetry}
            className="shrink-0 rounded-lg bg-red-600 px-3 py-1.5 text-[12px] font-semibold text-white transition hover:bg-red-700"
          >
            Retry failed ({lastBulkFail.failed.length})
          </button>
        </div>
      )}

      {/* Bulk confirm sheet � the final guard before a mass edit */}
      {confirmBulk && (
        <div
          role="alertdialog"
          aria-modal="true"
          aria-label="Confirm bulk edit"
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-md rounded-[8px] border border-ink/[0.06] bg-white p-5 shadow-2xl dark:border-fog/[0.08] dark:bg-ink">
            <h2 className="text-[15px] font-bold text-ink dark:text-fog">
              {confirmBulk.title}
            </h2>
            <p className="mt-1 text-[12px] text-ink/65 dark:text-fog/65">
              Applies to {confirmBulk.branches.length} branches:{" "}
              {confirmBulk.branches.map((b) => b.name).join(", ")}
            </p>
            <ul className="mt-3 max-h-48 space-y-1.5 overflow-y-auto rounded-[8px] bg-ink/[0.03] p-3 text-[12.5px] text-ink/70 dark:bg-fog/[0.04] dark:text-fog/70">
              {confirmBulk.lines.map((line, i) => (
                <li key={i} className="flex gap-2">
                  <span aria-hidden className="text-deep-violet">�</span>
                  <span className="break-words">{line}</span>
                </li>
              ))}
            </ul>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setConfirmBulk(null)}
                disabled={confirmBulk.busy}
                className="rounded-lg px-3.5 py-2 text-[12px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] dark:text-fog/60 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={confirmBulk.onConfirm}
                disabled={confirmBulk.busy}
                className="rounded-lg bg-amber-500 px-3.5 py-2 text-[12px] font-bold text-white shadow-sm transition hover:bg-amber-600 disabled:opacity-50"
              >
                {confirmBulk.busy
                  ? "Applying..."
                  : `Apply to ${confirmBulk.branches.length} branch${confirmBulk.branches.length === 1 ? "" : "es"}`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Location groups � create, rename, reassign members */}
      {groupsOpen && (
        <GroupsModal
          groups={groups}
          locations={locations}
          copy={copy}
          onClose={() => setGroupsOpen(false)}
          onChanged={(next) => {
            queryClient.setQueryData(["locations", "groups"], next);
            /* If the open group just lost members or was deleted, fall back
               to a single location rather than an empty bulk scope. */
            if (selectedGroupId) {
              const still = next.find((g) => g.id === selectedGroupId);
              if (!still) setSelectedId(locations[0]?.id ?? null);
              else if (!locations.some((l) => l.id === still.listing_ids[0])) setSelectedId(locations[0]?.id ?? null);
            }
          }}
        />
      )}

      {/* Add-location wizard: Google duplicate check ? create ? verification */}
      {bulkEditOpen && (
    <BulkEditSheet onClose={() => setBulkEditOpen(false)} />
  )}

      {/* Profile completeness (native Google listing) � per-branch only */}
      {!isBulk && snapshot && <CompletenessCard profile={snapshot} />}

      {loading ? (
        <div className="flex items-center justify-center py-20">
          <LogoLoader size={32} />
        </div>
      ) : (
        <>
          {/* Google's real edit status — refreshed on the server's cadence */}
          {!isExtrasTab && !isBulk && selectedId && (
            <GoogleStatusBar
              data={statusQuery.data}
              checking={checking}
              onCheck={checkGoogleNow}
              copy={copy}
            />
          )}
          {!isExtrasTab && selectedId && (
            <PendingChanges
              items={pendingChanges}
              copy={copy}
              onJump={setActiveTab}
            />
          )}
          {/* Tabs, grouped by what they edit (same keys and handlers). */}
          <div className="-mx-1 overflow-x-auto px-1 pb-1 lg:overflow-visible">
            <div role="tablist" className="flex w-max gap-1 rounded-[8px] bg-ink/[0.03] p-1 dark:bg-fog/[0.04] lg:w-full lg:flex-wrap">
              {tabGroups.map((group, index) => (
                <Fragment key={index}>
                  {index > 0 && (
                    <span
                      aria-hidden
                      className="mx-1 h-5 w-px shrink-0 self-center bg-ink/10 dark:bg-fog/10"
                    />
                  )}
                  {group.map((key) => {
                    const tab = tabs.find((item) => item.key === key);
                    if (!tab) return null;
                    return (
                      <button
                        key={tab.key}
                        role="tab"
                        aria-selected={activeTab === tab.key}
                        onClick={() => setActiveTab(tab.key)}
                        title={pendingTabs.has(tab.key) ? copy.pendingTabHint : undefined}
                        className={`min-h-9 whitespace-nowrap rounded-[6px] px-3 py-1.5 text-[12px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
                          activeTab === tab.key
                            ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog"
                            : "text-ink/65 hover:bg-white/60 hover:text-ink/70 dark:text-fog/65 dark:hover:bg-ink/40"
                        }`}
                      >
                        {tab.label}
                        {pendingTabs.has(tab.key) && (
                          <span
                            aria-hidden
                            className="ml-1.5 inline-block h-1.5 w-1.5 rounded-full bg-amber-500 align-middle"
                          />
                        )}
                      </button>
                    );
                  })}
                </Fragment>
              ))}
            </div>
          </div>
          {!embedded && !isBulk && locations.length > 1 && (
            <p className="rounded-[8px] border border-deep-violet/15 bg-deep-violet/[0.04] px-3.5 py-2 text-[12px] text-ink/65 dark:text-fog/65">
              ?? {copy.bulkTipBefore}{" "}
              <button
                onClick={() => setSelectedId(ALL)}
                className="font-bold text-deep-violet underline underline-offset-2 outline-none transition hover:text-deep-violet/80 focus-visible:ring-2 focus-visible:ring-deep-violet/40"
              >
                {t.dashboard.pulse.allBusinesses}
              </button>{" "}
              {copy.bulkTipAfter}
            </p>
          )}

          {/* Tab content */}
          {!isExtrasTab && (
          <div className="rounded-[12px] border border-ink/[0.07] bg-white p-4 shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none sm:p-6">
            {activeTab === "details" && (
              <DetailsTab
                location={selectedLocation}
                profile={isBulk ? null : snapshot}
                fullProfile={isBulk ? null : fullProfile}
                copy={copy}
                onSave={(text, kind) => showBanner(kind ?? "ok", text)}
                onSaved={() => {
                  void locationsQuery.refetch();
                  if (selectedId && !isBulk) {
                    apiFetch(`/api/v1/locations/${selectedId}`)
                      .then((refreshed) => setFullProfile(refreshed as FullProfile))
                      .catch(() => {
                        /* ignore refresh failure � locations update already applied */
                      });
                  }
                }}
                bulk={bulk}
                onBulkSave={
                  bulk
                    ? (data) => {
                        const lines = [
                          `Phone ? ${data.phone || "(cleared)"}`,
                          `Website ? ${data.website || "(cleared)"}`,
                        ];
                        requestBulkSave(
                          "Apply business details to all branches?",
                          lines,
                          () => runBulkDetails(data),
                          "Details",
                          (ids) => runBulkDetails(data, ids),
                        );
                      }
                    : null
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "categories" && (
              <CategoriesTab
                initial={isBulk ? undefined : fullProfile?.categories}
                synced={!isBulk && !!fullProfile?.google_synced?.includes("categories")}
                status={!isBulk ? fullProfile?.google_status?.categories?.stage ?? null : null}
                reason={!isBulk ? fullProfile?.google_status?.categories?.rejection_reason ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                region={fullProfile?.country ?? ""}
                bulk={bulk}
                copy={copy}
                onSave={(patch) =>
                  isBulk
                    ? bulkSaveProfile(copy.tabCategories, { categories: patch }, [
                        `${copy.primaryCategory} ? ${patch.primary || copy.cleared}`,
                        `${copy.additionalCategories} (${patch.additional.length}): ${patch.additional.join(", ") || copy.cleared}`,
                      ])
                    : saveProfile({ categories: patch }, copy.categoriesSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "hours" && (
              <HoursTab
                initial={isBulk ? undefined : fullProfile?.hours?.regular}
                bulk={bulk}
                copy={copy}
                synced={!isBulk && !!fullProfile?.google_synced?.includes("hours.regular")}
                status={!isBulk ? fullProfile?.google_status?.["hours.regular"]?.stage ?? null : null}
                reason={!isBulk ? fullProfile?.google_status?.["hours.regular"]?.rejection_reason ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                onSave={(regular) =>
                  isBulk
                    ? bulkSaveProfile(copy.tabHours, { hours: { regular } }, describeHours(regular, copy))
                    : saveProfile({ hours: { regular } }, copy.hoursSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "special-hours" && (
              <SpecialHoursTab
                initial={isBulk ? undefined : fullProfile?.hours?.special}
                bulk={bulk}
                copy={copy}
                synced={!isBulk && !!fullProfile?.google_synced?.includes("hours.special")}
                status={!isBulk ? fullProfile?.google_status?.["hours.special"]?.stage ?? null : null}
                reason={!isBulk ? fullProfile?.google_status?.["hours.special"]?.rejection_reason ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                onSave={(special) =>
                  isBulk
                    ? bulkSaveProfile(copy.specialHoursTitle, { hours: { special } }, [
                        copy.specialHoursCount.replace("{count}", String(special.length)),
                        ...special.slice(0, 8).map(
                          (e) => `${e.date || "?"}: ${e.hours}${e.reason ? ` (${e.reason})` : ""}`
                        ),
                      ])
                    : saveProfile({ hours: { special } }, copy.specialHoursSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "more-hours" && (
              <MoreHoursTab
                initial={isBulk ? undefined : fullProfile?.hours?.more}
                bulk={bulk}
                copy={copy}
                synced={!isBulk && !!fullProfile?.google_synced?.includes("hours.more")}
                status={!isBulk ? fullProfile?.google_status?.["hours.more"]?.stage ?? null : null}
                reason={!isBulk ? fullProfile?.google_status?.["hours.more"]?.rejection_reason ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                onSave={(more) =>
                  isBulk
                    ? bulkSaveProfile(copy.tabMoreHours, { hours: { more } }, [
                        copy.moreHoursCount.replace("{count}", String(more.length)),
                        ...more
                          .slice(0, 8)
                          .map(
                            (e) =>
                              `${serviceTypeLabel(e.type, copy)}: ${e.open}�${e.close}`
                          ),
                      ])
                    : saveProfile({ hours: { more } }, copy.moreHoursSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "service-area" && (
              <ServiceAreaTab
                initial={isBulk ? undefined : fullProfile?.service_area}
                synced={!isBulk && !!fullProfile?.google_synced?.includes("service_area")}
                status={!isBulk ? fullProfile?.google_status?.service_area?.stage ?? null : null}
                reason={!isBulk ? fullProfile?.google_status?.service_area?.rejection_reason ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                bulk={bulk}
                copy={copy}
                onSave={(service_area) =>
                  isBulk
                    ? bulkSaveProfile(copy.tabServiceArea, { service_area }, [
                        service_area.length === 0
                          ? copy.serviceAreaCleared
                          : copy.serviceAreaSummary.replace("{areas}", service_area.join(", ")),
                      ])
                    : saveProfile({ service_area }, copy.serviceAreaSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "attributes" && (
              <AttributesTab
                initial={isBulk ? undefined : fullProfile?.attributes}
                metadata={isBulk ? bulkAttributeMetadata : attributeMetadataQuery.data}
                metadataLoading={
                  isBulk
                    ? bulkAttributeMetadataQuery.isLoading
                    : attributeMetadataQuery.isLoading
                }
                metadataFailed={
                  isBulk
                    ? bulkAttributeMetadataQuery.isError
                    : attributeMetadataQuery.isError
                }
                synced={!isBulk && !!fullProfile?.google_synced?.includes("attributes")}
                status={!isBulk ? fullProfile?.google_status?.attributes?.stage ?? null : null}
                reason={!isBulk ? fullProfile?.google_status?.attributes?.rejection_reason ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                bulk={bulk}
                copy={copy}
                onSave={(attributes) =>
                  isBulk
                    ? bulkSaveProfile(
                        copy.tabAttributes,
                        { attributes },
                        Object.keys(attributes).length === 0
                          ? [copy.attributesCleared]
                          : Object.entries(attributes).map(([k, v]) => `${k}: ${v}`)
                      )
                    : saveProfile({ attributes }, copy.attributesSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "description" && (
              <DescriptionTab
                initial={isBulk ? "" : fullProfile?.description ?? ""}
                initialOpeningDate={isBulk ? null : fullProfile?.opening_date ?? null}
                synced={!isBulk && !!fullProfile?.google_synced?.includes("description")}
                status={!isBulk ? resolveSectionStatus([
                  fullProfile?.google_status?.description?.stage,
                  fullProfile?.google_status?.opening_date?.stage,
                ]) : null}
                reason={!isBulk ? fullProfile?.google_status?.description?.rejection_reason
                  ?? fullProfile?.google_status?.opening_date?.rejection_reason
                  ?? null : null}
                current={!isBulk ? fullProfile?.google_current : undefined}
                bulk={bulk}
                copy={copy}
                onSave={(description, openingDate) =>
                  isBulk
                    ? bulkSaveProfile(copy.tabDescription, { description, opening_date: openingDate }, [
                        copy.descriptionSummary.replace(
                          "{text}",
                          `${description.slice(0, 120)}${description.length > 120 ? "�" : ""}`
                        ),
                      ])
                    : saveProfile({ description, opening_date: openingDate }, copy.descriptionSaved)
                }
              
                bulkCurrent={bulkCurrent}/>
            )}
            {activeTab === "services" && (
              <div className="space-y-3">
                {!isBulk && fullProfile?.google_status?.services && (
                  <div className="flex flex-wrap items-center gap-2">
                    <SourceBadge
                      google={true}
                      status={fullProfile.google_status.services.stage}
                      reason={fullProfile.google_status.services.rejection_reason ?? null}
                      copy={copy}
                    />
                    <span className="text-[11px] text-ink/65 dark:text-fog/65">
                      {copy.servicesStatusHint}
                    </span>
                  </div>
                )}
                <ServicesPanel
                  embedded
                  listingId={isBulk ? undefined : snapshot?.listing_id}
                  scopeId={isBulk ? (selectedId ?? undefined) : undefined}
                  googleCurrent={!isBulk ? fullProfile?.google_current?.services : undefined}
                  bulkGoogleCurrent={isBulk ? bulkServices : undefined}
                  onChanged={() => {
                    if (!selectedId || isBulk) return;
                    apiFetch(`/api/v1/locations/${selectedId}`)
                      .then((refreshed) => setFullProfile(refreshed as FullProfile))
                      .catch(() => {
                        /* ignore - the save already landed */
                      });
                    void statusQuery.refetch();
                  }}
                />
              </div>
            )}
          </div>
          )}

          {showNetworkMap && (
          <div className="mt-6">
            <HQNetworkMap
              locations={mapLocations}
              labels={{
                title: copy.networkTitle,
                subtitle: copy.networkSubtitle,
                approximate: copy.networkApproximate,
                empty: copy.networkEmpty,
                verified: copy.verified,
                unverified: copy.unverified,
                satellite: copy.networkSatellite,
                streets: copy.networkStreets,
                globe: copy.networkGlobe,
                mapView: copy.networkMapView,
                globeHint: copy.networkGlobeHint,
                globeUnavailable: copy.networkGlobeUnavailable,
                globeReset: copy.networkGlobeReset,
                avgRating: copy.networkAvgRating,
                totalReviews: copy.networkTotalReviews,
                reviewsWord: copy.networkReviewsWord,
                verifiedCount: copy.networkVerifiedCount,
                openLocation: copy.networkOpenLocation,
                zoomTo: copy.networkZoomTo,
                allLocations: copy.networkAllLocations,
                connect: copy.networkConnect,
                noRating: copy.networkNoRating,
              }}
            />
          </div>
          )}

          {isExtrasTab && (
            <div className="rounded-[12px] border border-ink/[0.07] bg-white p-4 shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none sm:p-6">
              {typeof extras === "function"
                ? extras({ selectedId, isBulk, setActiveTab })
                : extras}
            </div>
          )}
          {!extraTab && (typeof extras === "function"
            ? extras({ selectedId, isBulk, setActiveTab })
            : extras)}

        </>
      )}
    </div>
  );
}

/* -- Tab Panels ------------------------------------ */

function DetailsTab({
  location,
  profile,
  fullProfile,
  onSave,
  onSaved,
  bulk,
  onBulkSave,
  copy,
  bulkCurrent,
}: {
  location: LocationOption | null;
  profile: LocationSnapshot | null;
  fullProfile?: FullProfile | null;
  onSave: (text: string, kind?: "ok" | "err") => void;
  onSaved: () => void;
  bulk?: BulkScope | null;
  onBulkSave?: ((data: { phone: string; website: string }) => void) | null;
  copy: LocationsCopy;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const displayName = fullProfile?.name ?? location?.name ?? "";
  const [name, setName] = useState(displayName);
  const [address, setAddress] = useState(location?.address ?? "");
  const [phone, setPhone] = useState(profile?.phone ?? "");
  const [website, setWebsite] = useState(profile?.website ?? "");
  const [saving, setSaving] = useState(false);
  // Details is a long form; collapsed by default so the map and the other
  // tabs stay reachable without scrolling past every field.
  const [open, setOpen] = useState(false);
  const detailFailures = fullProfile?.google_skipped ?? {};
  const detailStatuses = fullProfile?.google_status;
  const detailsStatus = resolveSectionStatus([
    detailStatuses?.name?.stage,
    detailStatuses?.phone?.stage,
    detailStatuses?.website?.stage,
  ]);
  const detailsReason =
    detailStatuses?.name?.rejection_reason ||
    detailStatuses?.phone?.rejection_reason ||
    detailStatuses?.website?.rejection_reason ||
    null;
  const detailsSynced =
    !!profile &&
    !detailFailures.name &&
    !detailFailures.phone &&
    !detailFailures.website;

  const pendingDetail = (section: "name" | "phone" | "website", value: string) => {
    if (!isPendingReview(detailStatuses?.[section]?.stage)) return null;
    const was = (fullProfile?.google_current as Record<string, unknown> | undefined)?.[section];
    const before = typeof was === "string" && was.trim() ? was : null;
    if ((before ?? "") === value) return null;
    return { before, after: value || copy.notSet };
  };

  useEffect(() => {
    setName(fullProfile?.name ?? location?.name ?? "");
    setAddress(location?.address ?? "");
    setPhone(profile?.phone ?? "");
    setWebsite(profile?.website ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location?.id, profile?.listing_id, fullProfile?.name]);

  const handleSave = async () => {
    if (profile?.status === "expired") {
      onSave(copy.reconnectGoogle, "err");
      return;
    }
    if (bulk && onBulkSave) {
      onBulkSave({ phone: phone.trim(), website: website.trim() });
      return;
    }
    if (!profile) {
      onSave("Details saved.");
      return;
    }
    setSaving(true);
    try {
      const updated = await apiFetch(`/api/v1/locations/${profile.listing_id}`, {
        method: "PUT",
        body: JSON.stringify({
          name: name.trim() || undefined,
          phone: phone.trim() || undefined,
          website: website.trim() || undefined,
        }),
      });
      const pushed = (updated as FullProfile)?.google_pushed ?? [];
      const skipped = (updated as FullProfile)?.google_skipped ?? {};
      const failed = Object.entries(skipped);
      onSave(
        failed.length > 0
          ? `Details saved locally, but Google rejected: ${failed
              .map(([section, reason]) => `${section} (${reason})`)
              .join("; ")}.`
          : pushed.length > 0
            ? `Details saved � Synced to Google (${pushed.join(", ")}).`
            : "Details saved.",
        failed.length > 0 ? "err" : "ok",
      );
      onSaved();
    } catch (e) {
      onSave(e instanceof Error ? e.message.slice(0, 160) : "Could not save details.", "err");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="flex items-center gap-2 text-left"
        >
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-ink/[0.06] text-[13px] font-bold text-ink/60 dark:bg-fog/[0.08] dark:text-fog/60">
            <svg viewBox="0 0 12 12" className={`h-3 w-3 transition-transform ${open ? "rotate-180" : ""}`} fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M2 4l4 4 4-4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
          <SectionTitle title={copy.tabDetails} subtitle={copy.detailsSubtitle} />
        </button>
        {!bulk && (
          <SourceBadge google={detailsSynced} status={detailsStatus} reason={detailsReason} copy={copy} />
        )}
      </div>
      {(bulk || fullProfile?.google_current) && (
        <div className="space-y-2">
          {(["name", "phone", "website", "address"] as const).map((section) => (
            <CurrentPanel
              key={section}
              section={section}
              current={fullProfile?.google_current}
              bulkRows={bulkCurrent}
              copy={copy}
            />
          ))}
        </div>
      )}
      {open && (
      <>
      {profile && (
        <p className="-mt-2 text-[11px] text-ink/65 dark:text-fog/65">
          {copy.syncedViaGoogle}
          {profile.maps_url && (
            <> � <a href={profile.maps_url} target="_blank" rel="noreferrer" className="font-semibold text-deep-violet underline underline-offset-2">{copy.viewOnMaps}</a></>
          )}
        </p>
      )}
      {!bulk && (
        <>
          <Field label={copy.essentialName}>
            <input value={name} onChange={(e) => setName(e.target.value)} className="input-field" />
            {pendingDetail("name", name) && <PendingDiff {...pendingDetail("name", name)!} copy={copy} />}
          </Field>
          <Field label={copy.essentialAddress}>
            <input
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              readOnly={!!profile}
              title={profile ? copy.addressReadOnlyTitle : undefined}
              className={`input-field ${profile ? "opacity-60" : ""}`}
            />
          </Field>
          {profile && (
            <p className="-mt-2 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
              Address and country are managed by Google. Open{" "}
              <a
                href="https://business.google.com/"
                target="_blank"
                rel="noreferrer"
                className="font-semibold text-deep-violet underline underline-offset-2"
              >
                Google Business Profile
              </a>{" "}
              to change them. If Google will not let you change the country,
              delete the location and recreate it with the correct country.
            </p>
          )}
        </>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={copy.fieldPhone} varies={bulk?.varies.has("phone") ?? false}>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+966 55 000 0000" dir="ltr" className="input-field" />
          {pendingDetail("phone", phone) && <PendingDiff {...pendingDetail("phone", phone)!} copy={copy} ltr />}
          {bulk?.fieldValues?.phone ? (
            <BranchValues
              branches={bulk.branches}
              values={bulk.fieldValues.phone}
              missingLabel={copy.notSet}
            />
          ) : null}
        </Field>
        <Field label={copy.fieldWebsite} varies={bulk?.varies.has("website") ?? false}>
          <input value={website} onChange={(e) => setWebsite(e.target.value)} placeholder="https://..." dir="ltr" className="input-field" />
          {pendingDetail("website", website) && <PendingDiff {...pendingDetail("website", website)!} copy={copy} ltr />}
          {bulk?.fieldValues?.website ? (
            <BranchValues
              branches={bulk.branches}
              values={bulk.fieldValues.website}
              missingLabel={copy.notSet}
            />
          ) : null}
        </Field>
      </div>
      {!bulk && (
        <Field label={copy.fieldStatus}>
          <div className="flex items-center gap-2">
            <span className={`inline-flex h-5 w-5 items-center justify-center rounded-full ${location?.status === "active" ? "bg-emerald-100 text-emerald-600" : "bg-ink/10 text-ink/65"}`}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" className="h-3 w-3"><path d="M20 6L9 17l-5-5" strokeLinecap="round" strokeLinejoin="round" /></svg>
            </span>
            <span className="text-[13px] text-ink dark:text-fog">
              {statusLabel(location?.status, copy)}
            </span>
          </div>
        </Field>
      )}
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving || profile?.status === "expired"} className="btn-primary w-full justify-center sm:w-auto">
          {saving
            ? <span className="inline-flex items-center gap-1.5"><LogoLoader size={14} /> {copy.saving}</span>
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveChanges}
        </button>
      </div>
      </>
      )}
    </div>
  );
}

function CategoriesTab({ initial, onSave, bulk, copy, synced, status, reason, current, region, bulkCurrent}: {
  initial?: { primary?: string; additional?: string[] };
  onSave: (patch: { primary: string; additional: string[] }) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  region: string;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const [primary, setPrimary] = useState(initial?.primary ?? "");
  const [additional, setAdditional] = useState<string[]>(initial?.additional ?? []);
  const [saving, setSaving] = useState(false);

  const pendingPrimary = () => {
    const remote = current?.categories;
    if (!isPendingReview(status) || !remote || (remote.primary ?? "") === primary)
      return null;
    return { before: remote.primary ?? null, after: primary || copy.notSet };
  };
  const pendingAdditional = () => {
    const remote = current?.categories;
    if (!isPendingReview(status) || !remote) return null;
    if (!valuesDiffer(remote.additional ?? [], additional)) return null;
    return {
      before: (remote.additional ?? []).join(", ") || null,
      after: additional.join(", ") || copy.notSet,
    };
  };

  useEffect(() => {
    setPrimary(initial?.primary ?? "");
    setAdditional(initial?.additional ?? []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial)]);

  const removeCategory = (cat: string) => setAdditional(additional.filter((c) => c !== cat));

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave({ primary: primary.trim(), additional });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.tabCategories} subtitle={copy.categoriesSubtitle} />
        {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
      </div>
      {(bulk || current) && (
        <CurrentPanel section="categories" current={current} bulkRows={bulkCurrent} copy={copy} />
      )}
      <Field label={copy.primaryCategory} varies={bulk?.varies.has("primary") ?? false}>
        <CategoryPicker value={primary} region={region} onChange={setPrimary} />
        <p className="mt-1 text-[11px] text-ink/65 dark:text-fog/65">{copy.primaryCategoryHint}</p>
        {pendingPrimary() && <PendingDiff {...pendingPrimary()!} copy={copy} />}
      </Field>
      <Field label={copy.additionalCategories} varies={bulk?.varies.has("additional") ?? false}>
        <p className="mb-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.additionalCategoriesHint}</p>
        {additional.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-2">
            {additional.map((cat) => (
              <span key={cat} className="inline-flex items-center gap-1 rounded-full bg-deep-violet/10 px-2.5 py-1 text-[12px] font-medium text-deep-violet">
                {cat}
                <button onClick={() => removeCategory(cat)} className="ml-0.5 text-deep-violet/75 hover:text-deep-violet" aria-label={`Remove ${cat}`}>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3"><path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" /></svg>
                </button>
              </span>
            ))}
          </div>
        )}
        <CategoryPicker
          value=""
          region={region}
          showSelected={false}
          showPopular={false}
          placeholder="Search Google categories to add..."
          onChange={(name) => {
            const category = name.trim();
            if (!category) return;
            setAdditional((current) =>
              current.includes(category) ? current : [...current, category],
            );
          }}
        />
      </Field>
      {pendingAdditional() && <PendingDiff {...pendingAdditional()!} copy={copy} />}
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveCategories}
        </button>
      </div>
    </div>
  );
}

function HoursTab({ initial, onSave, bulk, copy, synced, status, reason, current, bulkCurrent}: {
  initial?: Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>;
  onSave: (regular: Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const blank = () => Object.fromEntries(HOURS_DAYS.map((d) => [d, { open: "", close: "", closed: false }]));
  const googleRegular = current?.["hours.regular"] as
    | Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>
    | undefined;
  const dayIsComplete = (
    cfg: { open: string; close: string; closed: boolean; all_day?: boolean } | undefined,
  ): boolean => !!cfg && (cfg.closed || !!cfg.all_day || (!!cfg.open && !!cfg.close));
  // Per-day merge, not a whole-record choice: a saved week where only Friday
  // is closed used to count as "meaningful" and the other six days rendered
  // as blank rows. Complete saved days win (local edits first); every other
  // day takes Google's live value so the form never shows an empty template.
  const mergedInitial = {} as Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>;
  let prefilledFromGoogle = false;
  for (const day of HOURS_DAYS) {
    const saved = initial?.[day];
    const live = googleRegular?.[day];
    if (dayIsComplete(saved) && saved) mergedInitial[day] = saved;
    else if (dayIsComplete(live) && live) {
      mergedInitial[day] = live;
      prefilledFromGoogle = true;
    } else mergedInitial[day] = { open: "", close: "", closed: true };
  }
  const [hours, setHours] = useState<Record<string, { open: string; close: string; closed: boolean; all_day?: boolean }>>(
    { ...blank(), ...mergedInitial }
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const userEdited = useRef(false);

  // Google reports one stage for the whole hours block; the exact waiting
  // rows are our local values that differ from what Google shows today.
  const pendingDay = (day: string) => {
    const remote = current?.["hours.regular"];
    if (!isPendingReview(status) || !remote) return null;
    // Compare the rendered values, not the raw objects: the two sides carry
    // the same opening in different shapes (Google uses 00:00-24:00, the form
    // uses all_day; a closed day may or may not carry an all_day:false flag).
    // Comparing objects marks every identical day as "changed".
    const before = formatRegularDay(remote[day], copy);
    const after = formatRegularDay(hours[day], copy);
    return before !== after ? { before, after } : null;
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset form when switching locations
    setHours({ ...blank(), ...mergedInitial });
    setError(null);
    userEdited.current = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial), JSON.stringify(googleRegular)]);

  const updateDay = (day: string, field: string, value: string | boolean) => {
    userEdited.current = true;
    setError(null);
    setHours({ ...hours, [day]: { ...hours[day], [field]: value, ...(field === "open" || field === "close" ? { all_day: false } : {}) } });
  };
  const toggleAllDay = (day: string) => {
    userEdited.current = true;
    setError(null);
    const next = !hours[day].all_day;
    setHours({
      ...hours,
      [day]: { ...hours[day], closed: false, all_day: next, open: next ? "00:00" : "", close: next ? "00:00" : "" },
    });
  };

  const handleSave = async () => {
    const incomplete = HOURS_DAYS.filter((day) => {
      const cfg = hours[day];
      return !cfg?.closed && !cfg?.all_day && (!cfg?.open || !cfg?.close);
    });
    if (incomplete.length > 0) {
      setError(copy.hoursIncomplete);
      return;
    }
    setError(null);
    setSaving(true);
    try {
      await onSave(hours);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.regularHours} subtitle={copy.regularHoursSubtitle} />
        <div className="flex items-center gap-2">
          {bulk?.varies.has("hours") ? <VariesBadge /> : null}
          {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
        </div>
      </div>
      <p className="-mt-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.hoursHint}</p>
      {prefilledFromGoogle ? (
        <p className="-mt-2 text-[11px] font-medium text-sky-700 dark:text-sky-300">{copy.hoursPrefilledFromGoogle}</p>
      ) : null}
      <TemplatePicker
        templates={HOURS_TEMPLATES}
        copy={copy}
        onApply={(id) => {
          const template = HOURS_TEMPLATES.find((t) => t.id === id);
          if (template) setHours(applyHoursTemplate(hours, template));
        }}
      />
      {(bulk || current) && (
        <CurrentPanel section="hours.regular" current={current} bulkRows={bulkCurrent} copy={copy} />
      )}
      <div className="space-y-2">
        {HOURS_DAYS.map((day) => (
          <div key={day} className={`flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[10px] border border-ink/[0.06] bg-ink/[0.02] p-3 sm:flex-nowrap dark:border-fog/[0.06] dark:bg-fog/[0.02] ${pendingDay(day) ? PENDING_ROW_CLASS : ""}`}>
            <span className="w-24 shrink-0 text-[13px] font-medium text-ink dark:text-fog">{dayLabel(day, copy)}</span>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={!hours[day].closed}
                onChange={(e) => updateDay(day, "closed", !e.target.checked)}
                className="h-4 w-4 rounded border-ink/20 text-deep-violet focus:ring-deep-violet/40"
              />
              <span className="text-[12px] text-ink/65 dark:text-fog/65">{copy.openLabel}</span>
            </label>
            {!hours[day].closed ? (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => toggleAllDay(day)}
                  aria-pressed={!!hours[day].all_day}
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-bold transition ${hours[day].all_day ? "border-deep-violet/30 bg-deep-violet/10 text-deep-violet" : "border-ink/10 text-ink/65 dark:border-fog/10 dark:text-fog/65"}`}
                >
                  24h
                </button>
                {hours[day].all_day ? (
                  <span className="text-[12px] font-medium text-ink/60 dark:text-fog/60">{copy.open24Hours}</span>
                ) : (
                  <>
                    <input type="time" value={hours[day].open} onChange={(e) => updateDay(day, "open", e.target.value)} className="input-field w-28" />
                    <span className="text-[12px] text-ink/65">{copy.toLabel}</span>
                    <input type="time" value={hours[day].close} onChange={(e) => updateDay(day, "close", e.target.value)} className="input-field w-28" />
                  </>
                )}
              </div>
            ) : (
              <span className="text-[12px] font-medium text-ink/65 dark:text-fog/65">{copy.closedLabel}</span>
            )}
            {pendingDay(day) && <PendingDiff {...pendingDay(day)!} copy={copy} />}
          </div>
        ))}
      </div>
      {error ? (
        <p className="text-[12px] font-medium text-red-600 dark:text-red-400" role="alert">
          {error}
        </p>
      ) : null}
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveHours}
        </button>
      </div>
    </div>
  );
}

function SpecialHoursTab({ initial, onSave, bulk, copy, synced, status, reason, current, bulkCurrent}: {
  initial?: { date: string; hours: string; reason: string }[];
  onSave: (special: { date: string; hours: string; reason: string }[]) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const [entries, setEntries] = useState<{ date: string; hours: string; reason: string }[]>(initial ?? []);
  const [saving, setSaving] = useState(false);
  // Where a special-hours template starts and how many days it spans.
  const [templateStart, setTemplateStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [templateDays, setTemplateDays] = useState(1);

  const pendingEntry = (
    entry: { date: string; hours: string; reason: string },
    i: number,
  ) => {
    const remote = current?.["hours.special"];
    if (!isPendingReview(status) || !remote) return null;
    const was = remote.find((r) => r.date === entry.date) ?? remote[i];
    if (
      was &&
      was.date === entry.date &&
      was.hours === entry.hours &&
      (was.reason ?? "") === entry.reason
    ) return null;
    return {
      before: was ? `${was.hours}${was.reason ? ` · ${was.reason}` : ""}` : null,
      after: `${entry.hours}${entry.reason ? ` · ${entry.reason}` : ""}`,
    };
  };
  const addEntry = () => setEntries([...entries, { date: "", hours: "09:00 - 17:00", reason: "" }]);
  const removeEntry = (i: number) => setEntries(entries.filter((_, idx) => idx !== i));
  const updateEntry = (i: number, field: string, value: string) => {
    const next = [...entries];
    (next[i] as any)[field] = value;
    setEntries(next);
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset form when switching locations
    setEntries(initial ?? []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial)]);

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(entries);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.specialHoursTitle} subtitle={copy.specialHoursSubtitle} />
        <div className="flex items-center gap-2">
          {bulk?.varies.has("special") ? <VariesBadge /> : null}
          {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
        </div>
      </div>
      <p className="-mt-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.specialHoursHint}</p>
      <TemplatePicker
        templates={SPECIAL_HOURS_TEMPLATES}
        copy={copy}
        range={{
          startDate: templateStart,
          days: templateDays,
          onStartDate: setTemplateStart,
          onDays: setTemplateDays,
        }}
        onApply={(id) => {
          const template = SPECIAL_HOURS_TEMPLATES.find((t) => t.id === id);
          if (!template) return;
          setEntries(applySpecialHoursTemplate(entries, template, templateStart, templateDays));
        }}
      />
      {(bulk || current) && (
        <CurrentPanel section="hours.special" current={current} bulkRows={bulkCurrent} copy={copy} />
      )}
      {entries.map((entry, i) => (
        <div key={i} className={`grid grid-cols-1 items-start gap-3 rounded-[10px] border border-ink/[0.06] bg-ink/[0.02] p-3 sm:grid-cols-[150px_150px_1fr_auto] dark:border-fog/[0.06] dark:bg-fog/[0.02] ${pendingEntry(entry, i) ? PENDING_ROW_CLASS : ""}`}>
          <input type="date" value={entry.date} onChange={(e) => updateEntry(i, "date", e.target.value)} className="input-field" />
          {/* "09:00 - 17:00" / "closed" are Google wire values � not translated. */}
          <input value={entry.hours} onChange={(e) => updateEntry(i, "hours", e.target.value)} placeholder="09:00 - 17:00" className="input-field" />
          <input value={entry.reason} onChange={(e) => updateEntry(i, "reason", e.target.value)} placeholder={copy.reasonPlaceholder} className="input-field" />
          <button onClick={() => removeEntry(i)} className="mt-1 text-ink/65 transition hover:text-red-500 dark:text-fog/65">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4"><path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" /></svg>
          </button>
          {pendingEntry(entry, i) && (
            <div className="sm:col-span-4">
              <PendingDiff {...pendingEntry(entry, i)!} copy={copy} />
            </div>
          )}
        </div>
      ))}
      <button onClick={addEntry} className="btn-secondary">{copy.addSpecialHours}</button>
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveSpecialHours}
        </button>
      </div>
    </div>
  );
}

// Google wire values for additionalHoursTypes � stored and sent as-is, so these
// stay English. MORE_HOURS_TYPE_KEYS only localises the visible option label.
const MORE_HOURS_OPTIONS = ["Access", "Brunch", "Delivery", "Dinner", "Happy Hour", "Lunch", "Takeout", "Drive-through"];

const MORE_HOURS_TYPE_KEYS = {
  Access: "typeAccess",
  Brunch: "typeBrunch",
  Delivery: "typeDelivery",
  Dinner: "typeDinner",
  "Happy Hour": "typeHappyHour",
  Lunch: "typeLunch",
  Takeout: "typeTakeout",
  "Drive-through": "typeDriveThrough",
} as const;

const serviceTypeLabel = (type: string, copy: LocationsCopy): string => {
  const key = MORE_HOURS_TYPE_KEYS[type as keyof typeof MORE_HOURS_TYPE_KEYS];
  return key ? copy[key] : type;
};

function MoreHoursTab({ initial, onSave, bulk, copy, synced, status, reason, current, bulkCurrent}: {
  initial?: { type: string; open: string; close: string }[];
  onSave: (more: { type: string; open: string; close: string }[]) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const [entries, setEntries] = useState<{ type: string; open: string; close: string }[]>(initial ?? []);
  const [saving, setSaving] = useState(false);
  const addEntry = () => setEntries([...entries, { type: MORE_HOURS_OPTIONS[0], open: "09:00", close: "17:00" }]);

  const pendingEntry = (
    entry: { type: string; open: string; close: string },
    i: number,
  ) => {
    const remote = current?.["hours.more"];
    if (!isPendingReview(status) || !remote) return null;
    const was = remote.find((r) => (r.type ?? "") === entry.type) ?? remote[i];
    if (was && was.type === entry.type && was.open === entry.open && was.close === entry.close)
      return null;
    return {
      before: was ? `${serviceTypeLabel(was.type ?? "", copy)} ${was.open ?? "?"} - ${was.close ?? "?"}` : null,
      after: `${serviceTypeLabel(entry.type, copy)} ${entry.open} - ${entry.close}`,
    };
  };
  const removeEntry = (i: number) => setEntries(entries.filter((_, idx) => idx !== i));
  const updateEntry = (i: number, field: string, value: string) => {
    const next = [...entries];
    (next[i] as any)[field] = value;
    setEntries(next);
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset form when switching locations
    setEntries(initial ?? []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial)]);

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(entries);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.tabMoreHours} subtitle={copy.moreHoursSubtitle} />
        <div className="flex items-center gap-2">
          {bulk?.varies.has("more") ? <VariesBadge /> : null}
          {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
        </div>
      </div>
      <p className="-mt-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.moreHoursHint}</p>
      <TemplatePicker
        templates={MORE_HOURS_TEMPLATES}
        copy={copy}
        onApply={(id) => {
          const template = MORE_HOURS_TEMPLATES.find((t) => t.id === id);
          if (template) setEntries(applyMoreHoursTemplate(entries, template));
        }}
      />
      {(bulk || current) && (
        <CurrentPanel section="hours.more" current={current} bulkRows={bulkCurrent} copy={copy} />
      )}
      {entries.length === 0 && (
        <p className="text-[12px] text-ink/65 dark:text-fog/65">{copy.moreHoursEmpty}</p>
      )}
      {entries.map((entry, i) => (
        <div key={i} className={`grid grid-cols-1 items-center gap-3 rounded-[10px] border border-ink/[0.06] bg-ink/[0.02] p-3 sm:grid-cols-[150px_120px_auto_120px_auto] dark:border-fog/[0.06] dark:bg-fog/[0.02] ${pendingEntry(entry, i) ? PENDING_ROW_CLASS : ""}`}>
          <select value={entry.type} onChange={(e) => updateEntry(i, "type", e.target.value)} className="input-field">
            {/* value stays the English wire value; only the label is localised */}
            {MORE_HOURS_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>{serviceTypeLabel(opt, copy)}</option>
            ))}
          </select>
          <input type="time" value={entry.open} onChange={(e) => updateEntry(i, "open", e.target.value)} className="input-field" />
          <span className="text-[12px] text-ink/65">{copy.toLabel}</span>
          <input type="time" value={entry.close} onChange={(e) => updateEntry(i, "close", e.target.value)} className="input-field" />
          <button onClick={() => removeEntry(i)} className="text-ink/65 transition hover:text-red-500 dark:text-fog/65">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4"><path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" /></svg>
          </button>
          {pendingEntry(entry, i) && (
            <div className="sm:col-span-5">
              <PendingDiff {...pendingEntry(entry, i)!} copy={copy} />
            </div>
          )}
        </div>
      ))}
      <button onClick={addEntry} className="btn-secondary">{copy.addMoreHours}</button>
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveMoreHours}
        </button>
      </div>
    </div>
  );
}

function ServiceAreaTab({ initial, onSave, bulk, copy, synced, status, reason, current, bulkCurrent}: {
  initial?: string[];
  onSave: (areas: string[]) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const [areas, setAreas] = useState<string[]>(initial ?? []);
  const [newArea, setNewArea] = useState("");
  const [saving, setSaving] = useState(false);

  const pendingArea = () => {
    const remote = current?.service_area;
    if (!isPendingReview(status) || !remote) return null;
    const was = googleCurrentLines("service_area", remote, copy);
    if (!valuesDiffer(was, areas)) return null;
    return { before: was.join(", ") || null, after: areas.join(", ") || copy.notSet };
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset form when switching locations
    setAreas(initial ?? []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial)]);

  const addArea = () => {
    if (newArea.trim() && !areas.includes(newArea.trim())) {
      setAreas([...areas, newArea.trim()]);
      setNewArea("");
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(areas);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.tabServiceArea} subtitle={copy.serviceAreaSubtitle} />
        <div className="flex items-center gap-2">
          {bulk?.varies.has("service_area") ? <VariesBadge /> : null}
          {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
        </div>
      </div>
      <p className="-mt-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.serviceAreaHint}</p>
      {(bulk || current) && (
        <CurrentPanel section="service_area" current={current} bulkRows={bulkCurrent} copy={copy} />
      )}
      <div className="flex flex-wrap gap-2 mb-3">
        {areas.map((area) => (
          <span key={area} className="inline-flex items-center gap-1 rounded-full bg-sky-100 px-2.5 py-1 text-[12px] font-medium text-sky-700 dark:bg-sky-500/10 dark:text-sky-300">
            {area}
            <button onClick={() => setAreas(areas.filter((a) => a !== area))} className="ml-0.5 text-sky-500/50 hover:text-sky-700">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3"><path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" /></svg>
            </button>
          </span>
        ))}
      </div>
      {pendingArea() && <PendingDiff {...pendingArea()!} copy={copy} />}
      <div className="grid grid-cols-[1fr_auto] items-center gap-2">
        <input value={newArea} onChange={(e) => setNewArea(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addArea()} placeholder={copy.serviceAreaPlaceholder} className="input-field" />
        <button onClick={addArea} className="btn-secondary">{copy.add}</button>
      </div>
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveServiceArea}
        </button>
      </div>
    </div>
  );
}

// Attribute values are compared against the API's canonical IDs/types, so the
// stored keys stay stable; only labels and bool choices are localized.
const ATTRIBUTE_TRUE_VALUES = new Set(["yes", "true", "1", "y", "on", "available", "offered"]);
const ATTRIBUTE_FALSE_VALUES = new Set(["no", "false", "0", "n", "off", "unavailable", "not offered"]);

function normaliseAttributeKey(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/^attributes\//, "")
    .replace(/[-_]+/g, " ")
    .replace(/\s+/g, " ");
}

function metadataForAttribute(
  key: string,
  metadata?: AttributeMetadataItem[],
): AttributeMetadataItem | undefined {
  if (!metadata?.length) return undefined;
  const raw = key.trim();
  const id = raw.replace(/^attributes\//, "");
  const direct = metadata.find((item) => item.id === id);
  if (direct) return direct;
  const norm = normaliseAttributeKey(raw);
  return metadata.find(
    (item) =>
      normaliseAttributeKey(item.display_name) === norm ||
      normaliseAttributeKey(item.id) === norm ||
      (item.aliases ?? []).some((alias) => normaliseAttributeKey(alias) === norm),
  );
}

function normaliseBoolAttributeValue(value: string): string {
  const lowered = value.trim().toLowerCase();
  if (ATTRIBUTE_TRUE_VALUES.has(lowered)) return "yes";
  if (ATTRIBUTE_FALSE_VALUES.has(lowered)) return "no";
  return value;
}

function AttributeValueEditor({
  item,
  value,
  onChange,
  copy,
  allowEmpty = false,
}: {
  item?: AttributeMetadataItem;
  value: string;
  onChange: (value: string) => void;
  copy: LocationsCopy;
  allowEmpty?: boolean;
}) {
  if (!item) {
    return (
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={copy.attributeValuePlaceholder}
        className="input-field"
      />
    );
  }
  if (item.value_type === "BOOL") {
    const boolValue = normaliseBoolAttributeValue(value);
    return (
      <select
        value={boolValue}
        onChange={(e) => onChange(e.target.value)}
        aria-label={item.display_name}
        className="input-field cursor-pointer text-center text-[12px] font-bold"
      >
        <option value="yes">{copy.attrYes}</option>
        <option value="no">{copy.attrNo}</option>
        {boolValue !== "yes" && boolValue !== "no" && (
          <option value={boolValue}>{boolValue}</option>
        )}
      </select>
    );
  }
  if (item.value_type === "ENUM") {
    const options = item.values ?? [];
    const hasValue = options.some((option) => option.value === value);
    return (
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label={item.display_name}
        className="input-field cursor-pointer text-[12px] font-semibold"
      >
        {(allowEmpty || !value) && (
          <option value="">{copy.attributeChooseValue}</option>
        )}
        {!hasValue && value && <option value={value}>{value}</option>}
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    );
  }
  if (item.value_type === "REPEATED_ENUM") {
    const selected = value
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
    return (
      <div className="flex flex-wrap gap-1">
        {(item.values ?? []).map((option) => {
          const active = selected.includes(option.value);
          return (
            <button
              key={option.value}
              type="button"
              aria-pressed={active}
              onClick={() =>
                onChange(
                  (active
                    ? selected.filter((part) => part !== option.value)
                    : [...selected, option.value]
                  ).join(","),
                )
              }
              className={`rounded-full px-2 py-1 text-[10.5px] font-semibold transition ${
                active
                  ? "bg-deep-violet text-white"
                  : "bg-ink/[0.05] text-ink/65 hover:bg-deep-violet/10 dark:bg-fog/[0.07] dark:text-fog/65"
              }`}
            >
              {option.label}
            </button>
          );
        })}
      </div>
    );
  }
  return (
    <input
      type="url"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={copy.attributeUrlPlaceholder}
      className="input-field"
    />
  );
}

function AttributesTab({ initial, onSave, bulk, copy, synced, status, reason, current, bulkCurrent, metadata, metadataLoading, metadataFailed }: {
  initial?: Record<string, string>;
  onSave: (attrs: Record<string, string>) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;
  metadata?: AttributeMetadataItem[];
  metadataLoading?: boolean;
  metadataFailed?: boolean;
}) {
  const [attrs, setAttrs] = useState<Record<string, string>>(initial ?? {});
  const [newKey, setNewKey] = useState("");
  const [newValue, setNewValue] = useState("yes");
  const [saving, setSaving] = useState(false);

  const pendingAttr = (key: string, value: string) => {
    const remote = current?.attributes;
    const resolved = metadataForAttribute(key, metadata);
    const remoteValue = remote
      ? (remote[key] ?? (resolved ? remote[resolved.id] : undefined))
      : undefined;
    if (!isPendingReview(status) || !remote || remoteValue === value) return null;
    return { before: remoteValue ?? null, after: value };
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset form when switching locations
    setAttrs(initial ?? {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial)]);

  const usableMetadata = (metadata ?? []).filter((item) => !item.deprecated);
  const metadataReady = Array.isArray(metadata) && metadata.length > 0;
  const presentIds = new Set(
    Object.keys(attrs)
      .map((key) => metadataForAttribute(key, metadata)?.id)
      .filter((id): id is string => Boolean(id)),
  );
  const availableMetadata = usableMetadata.filter((item) => !presentIds.has(item.id));
  const selectedNewItem = metadataReady
    ? usableMetadata.find((item) => item.id === newKey)
    : undefined;

  const groupedAvailable = (() => {
    const groups = new Map<string, AttributeMetadataItem[]>();
    for (const item of availableMetadata) {
      const label = item.group?.trim() || copy.attributeGroupOther;
      const rows = groups.get(label) ?? [];
      rows.push(item);
      groups.set(label, rows);
    }
    return Array.from(groups.entries());
  })();

  const chooseNewKey = (value: string) => {
    setNewKey(value);
    const item = usableMetadata.find((entry) => entry.id === value);
    if (!item) {
      setNewValue(value ? "" : "yes");
      return;
    }
    if (item.value_type === "BOOL") setNewValue("yes");
    else if (item.value_type === "ENUM") setNewValue(item.values?.[0]?.value ?? "");
    else setNewValue("");
  };

  const addValue = newValue.trim();
  const canAdd = metadataReady
    ? !!selectedNewItem &&
      (selectedNewItem.value_type === "BOOL"
        ? ["yes", "no"].includes(addValue || "yes")
        : selectedNewItem.value_type === "URL"
          ? /^https?:\/\//i.test(addValue)
          : selectedNewItem.value_type === "ENUM"
            ? (selectedNewItem.values ?? []).some((option) => option.value === addValue)
            : addValue.split(",").some((part) => part.trim().length > 0))
    : newKey.trim().length > 0 && newValue.trim().length > 0;

  const addAttr = () => {
    if (!canAdd) return;
    const key = metadataReady && selectedNewItem ? selectedNewItem.id : newKey.trim();
    if (!key || key in attrs) return;
    let value = newValue.trim();
    if (metadataReady && selectedNewItem?.value_type === "BOOL" && !value) value = "yes";
    setAttrs({ ...attrs, [key]: value });
    setNewKey("");
    setNewValue(metadataReady ? "" : "yes");
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(attrs);
    } finally {
      setSaving(false);
    }
  };

  const displayCurrent: GoogleCurrent | undefined =
    current && metadataReady && current.attributes
      ? {
          ...current,
          attributes: Object.fromEntries(
            Object.entries(current.attributes).map(([key, value]) => {
              const item = metadataForAttribute(key, metadata);
              if (!item) return [key, value];
              let shown = value;
              if (item.value_type === "BOOL") {
                shown = normaliseBoolAttributeValue(value) === "yes" ? copy.attrYes : copy.attrNo;
              } else if (item.value_type === "ENUM" || item.value_type === "REPEATED_ENUM") {
                shown = value
                  .split(",")
                  .map((part) => part.trim())
                  .filter(Boolean)
                  .map(
                    (part) =>
                      item.values?.find((option) => option.value === part)?.label ?? part,
                  )
                  .join(", ");
              }
              return [item.display_name, shown];
            }),
          ),
        }
      : current;

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.tabAttributes} subtitle={copy.attributesSubtitle} />
        <div className="flex items-center gap-2">
          {bulk?.varies.has("attributes") ? <VariesBadge /> : null}
          {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
        </div>
      </div>
      <p className="-mt-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.attributesHint}</p>
      {(bulk || current) && (
        <CurrentPanel section="attributes" current={displayCurrent} bulkRows={bulkCurrent} copy={copy} />
      )}
      <div className="space-y-3">
        {Object.entries(attrs).length === 0 && (
          <p className="text-[12px] text-ink/65 dark:text-fog/65">
            {copy.attributesEmpty}
          </p>
        )}
        {Object.entries(attrs).map(([key, value]) => {
          const item = metadataForAttribute(key, metadata);
          const unsupported = metadataReady && !item;
          return (
            <div
              key={key}
              className={`grid grid-cols-[minmax(0,1fr)_minmax(150px,220px)_auto] items-center gap-3 rounded-[10px] p-2 ${
                pendingAttr(key, value) ? PENDING_ROW_CLASS : ""
              }`}
            >
              <div className="min-w-0">
                <span
                  className="block truncate text-[13px] font-medium text-ink dark:text-fog"
                  title={item?.id ?? key}
                >
                  {item?.display_name ?? key}
                </span>
                {unsupported && (
                  <span className="text-[10px] font-semibold text-amber-600 dark:text-amber-400">
                    {copy.attributeNotOnGoogle}
                  </span>
                )}
              </div>
              <AttributeValueEditor
                item={item}
                value={value}
                onChange={(next) => setAttrs({ ...attrs, [key]: next })}
                copy={copy}
              />
              <button
                onClick={() =>
                  setAttrs(
                    Object.fromEntries(
                      Object.entries(attrs).filter(([k]) => k !== key),
                    ),
                  )
                }
                aria-label={copy.removeAttribute.replace(
                  "{name}",
                  item?.display_name ?? key,
                )}
                className="text-ink/65 transition hover:text-red-500 dark:text-fog/65"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4">
                  <path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" />
                </svg>
              </button>
              {pendingAttr(key, value) && (
                <div className="col-span-3">
                  <PendingDiff {...pendingAttr(key, value)!} copy={copy} />
                </div>
              )}
            </div>
          );
        })}
      </div>
      {metadataLoading && (
        <p className="text-[11px] text-ink/65 dark:text-fog/65">
          {copy.attributesLoading}
        </p>
      )}
      {metadataFailed && (
        <p className="text-[11px] font-medium text-amber-600 dark:text-amber-400">
          {copy.attributesMetaUnavailable}
        </p>
      )}
      {metadataReady ? (
        <div className="grid grid-cols-1 items-center gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(160px,220px)_auto]">
          <select
            value={selectedNewItem?.id ?? ""}
            onChange={(e) => chooseNewKey(e.target.value)}
            aria-label={copy.attributeSelectLabel}
            className="input-field cursor-pointer text-[12px] font-semibold"
            disabled={availableMetadata.length === 0}
          >
            <option value="">
              {availableMetadata.length === 0
                ? copy.attributesAllAdded
                : copy.attributeSelectPlaceholder}
            </option>
            {groupedAvailable.map(([group, items]) => (
              <optgroup key={group} label={group}>
                {items.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.display_name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
          <AttributeValueEditor
            item={selectedNewItem}
            value={newValue}
            onChange={setNewValue}
            copy={copy}
            allowEmpty
          />
          <button
            onClick={addAttr}
            disabled={!canAdd}
            className="btn-secondary justify-self-start disabled:opacity-40 sm:justify-self-auto"
          >
            {copy.add}
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 items-center gap-3 sm:grid-cols-[1fr_140px_auto]">
          <input
            value={newKey}
            onChange={(e) => setNewKey(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && addAttr()}
            placeholder={copy.attributesKeyPlaceholder}
            className="input-field"
          />
          <input
            value={newValue}
            onChange={(e) => setNewValue(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && addAttr()}
            placeholder={copy.attributeValuePlaceholder}
            aria-label={copy.attributeValueLabel}
            className="input-field"
          />
          <button onClick={addAttr} disabled={!canAdd} className="btn-secondary justify-self-start disabled:opacity-40 sm:justify-self-auto">
            {copy.add}
          </button>
        </div>
      )}
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveAttributes}
        </button>
      </div>
    </div>
  );
}

function DescriptionTab({ initial, initialOpeningDate, onSave, bulk, copy, synced, status, reason, current, bulkCurrent}: {
  initial?: string;
  initialOpeningDate?: string | null;
  onSave: (description: string, openingDate: string | null) => Promise<void>;
  bulk?: BulkScope | null;
  copy: LocationsCopy;
  synced?: boolean;
  status?: string | null;
  reason?: string | null;
  current?: GoogleCurrent;
  bulkCurrent?: Record<string, { id: string; name: string; lines: string[] }[]>;

}) {
  const [desc, setDesc] = useState(initial ?? "");
  const [openingDate, setOpeningDate] = useState(initialOpeningDate ?? "");
  const [saving, setSaving] = useState(false);

  const pendingDesc = () => {
    if (!isPendingReview(status)) return null;
    const was = current?.description ?? null;
    if ((was ?? "") === desc) return null;
    return { before: was, after: desc || copy.notSet };
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset form when switching locations
    setDesc(initial ?? "");
    setOpeningDate(initialOpeningDate ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(initial), initialOpeningDate]);

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(desc.trim(), openingDate || null);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col items-start gap-1.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
        <SectionTitle title={copy.descriptionTitle} subtitle={copy.descriptionSubtitle} />
        <div className="flex items-center gap-2">
          {bulk?.varies.has("description") ? <VariesBadge /> : null}
          {!bulk && (
          <SourceBadge google={!!synced} status={status} reason={reason} copy={copy} />
        )}
        </div>
      </div>
      <textarea
        value={desc}
        onChange={(e) => setDesc(e.target.value)}
        rows={6}
        maxLength={750}
        placeholder={copy.descriptionPlaceholder}
        className={`w-full resize-y rounded-[8px] border bg-white p-3 text-[13px] text-ink outline-none transition placeholder:text-ink/65 focus:ring-2 dark:bg-ink dark:text-fog ${pendingDesc() ? "border-amber-400 focus:border-amber-400 focus:ring-amber-500/20 dark:border-amber-500/50" : "border-ink/[0.08] focus:border-deep-violet/30 focus:ring-deep-violet/[0.1] dark:border-fog/[0.1]"}`}
      />
      {pendingDesc() && <PendingDiff {...pendingDesc()!} copy={copy} />}
      <p className="text-right text-[11px] text-ink/65 dark:text-fog/65">
        {copy.descriptionCounter.replace("{count}", String(desc.length))}
      </p>
      <div>
        <label className="mb-1 block text-[12px] font-medium text-ink/60 dark:text-fog/60">
          {copy.openingDateLabel}
          <span className="ml-1.5 font-normal text-ink/65 dark:text-fog/65">{copy.openingDateHint}</span>
        </label>
        <input
          type="date"
          value={openingDate}
          onChange={(e) => setOpeningDate(e.target.value)}
          className="w-full max-w-xs rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[13px] text-ink outline-none transition focus:border-deep-violet/30 dark:border-fog/[0.1] dark:bg-ink dark:text-fog"
        />
      </div>
      {(bulk || current) && (
        <div className="space-y-2">
          <CurrentPanel section="description" current={current} bulkRows={bulkCurrent} copy={copy} />
          <CurrentPanel section="opening_date" current={current} bulkRows={bulkCurrent} copy={copy} />
        </div>
      )}
      <div className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-4 flex justify-end rounded-b-[11px] border-t border-ink/[0.06] bg-white px-4 py-3 dark:border-fog/[0.06] dark:bg-[#1d1636] sm:-mx-6 sm:-mb-6 sm:px-6">
        <button onClick={handleSave} disabled={saving} className="btn-primary disabled:opacity-50">
          {saving
            ? copy.saving
            : bulk
              ? copy.applyToBranches.replace("{count}", String(bulk.branches.length))
              : copy.saveDescription}
        </button>
      </div>
    </div>
  );
}

/* -- Add Location Modal ---------------------------- */

/* -- Shared pieces --------------------------------- */

/* Add Location Modal � Google's recommended create-location workflow:
   details ? duplicate search ? create ? verify. The duplicate search and
   creation call the Business Information API; Google's create response is the
   authority, and only then does Sayvors persist a native channel. */

function GroupsModal({
  groups,
  locations,
  copy,
  onClose,
  onChanged,
}: {
  groups: LocationGroup[];
  locations: LocationOption[];
  copy: LocationsCopy;
  onClose: () => void;
  onChanged: (next: LocationGroup[]) => void;
}) {
  const [name, setName] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const editing = editingId ? groups.find((g) => g.id === editingId) ?? null : null;

  const startEdit = (g: LocationGroup) => {
    setEditingId(g.id);
    setName(g.name);
    setPicked(g.listing_ids);
    setError(null);
  };

  const reset = () => {
    setEditingId(null);
    setName("");
    setPicked([]);
    setError(null);
  };

  const toggle = (id: string) =>
    setPicked((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  /* Group members that are no longer connected still show as checked-but-
     missing rather than vanishing, so an accidental disconnect doesn't
     silently rewrite somebody's group. */
  const missingIds = editing
    ? editing.listing_ids.filter((id) => !locations.some((l) => l.id === id))
    : [];

  const save = async () => {
    const trimmed = name.trim();
    if (!trimmed) return;
    if (picked.length === 0) {
      setError(copy.groupNeedsLocations);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const next = editingId
        ? await apiFetch(`/api/v1/locations/groups/${editingId}`, {
            method: "PATCH",
            body: JSON.stringify({ name: trimmed, listing_ids: picked }),
          })
        : await apiFetch("/api/v1/locations/groups", {
            method: "POST",
            body: JSON.stringify({ name: trimmed, listing_ids: picked }),
          });
      onChanged(editingId ? groups.map((g) => (g.id === editingId ? (next as LocationGroup) : g)) : [...groups, next as LocationGroup]);
      reset();
    } catch (e) {
      const detail = e instanceof Error ? e.message : "";
      setError(/already have a group/i.test(detail) ? copy.groupNameTaken : detail || copy.groupNameTaken);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (g: LocationGroup) => {
    if (!window.confirm(copy.groupDeleteConfirm)) return;
    setBusy(true);
    try {
      await apiFetch(`/api/v1/locations/groups/${g.id}`, { method: "DELETE" });
      onChanged(groups.filter((x) => x.id !== g.id));
      if (editingId === g.id) reset();
    } catch (e) {
      setError(e instanceof Error ? e.message : "");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4 backdrop-blur-[2px]" role="presentation" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={copy.manageGroupsTitle}
        onClick={(e) => e.stopPropagation()}
        className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-[8px] border border-ink/[0.06] bg-white p-5 dark:border-fog/[0.06] dark:bg-ink"
      >
        <div className="flex items-start justify-between gap-3">
          <SectionTitle title={copy.manageGroupsTitle} subtitle={copy.manageGroupsSubtitle} />
          <button onClick={onClose} aria-label="Close" className="rounded-lg px-2 py-1 text-[16px] font-bold text-ink/65 transition hover:bg-ink/[0.04] dark:text-fog/65">
            �
          </button>
        </div>

        {groups.length > 0 && (
          <ul className="mb-4 space-y-1.5">
            {groups.map((g) => {
              const live = g.listing_ids.filter((id) => locations.some((l) => l.id === id));
              return (
                <li key={g.id} className="flex items-center gap-2 rounded-[8px] border border-ink/[0.06] px-3 py-2 dark:border-fog/[0.06]">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[13px] font-semibold text-ink dark:text-fog">{g.name}</p>
                    <p className="text-[11px] text-ink/65 dark:text-fog/65">
                      {live.length === 0 ? copy.groupEmpty : `${live.length} � ${live.map((id) => locations.find((l) => l.id === id)?.name ?? id).join(", ")}`}
                    </p>
                  </div>
                  <button onClick={() => startEdit(g)} className="rounded-lg px-2 py-1 text-[12px] font-semibold text-ink/65 transition hover:bg-ink/[0.04] dark:text-fog/65">
                    {copy.groupEdit}
                  </button>
                  <button onClick={() => remove(g)} disabled={busy} className="rounded-lg px-2 py-1 text-[12px] font-semibold text-red-600 transition hover:bg-red-50 disabled:opacity-40 dark:text-red-400">
                    {copy.groupDelete}
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        <div className="space-y-3 border-t border-ink/[0.06] pt-4 dark:border-fog/[0.06]">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium text-ink/60 dark:text-fog/60">{copy.groupName}</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={copy.groupNamePlaceholder}
              className="input-field w-full"
            />
          </label>

          <div>
            <p className="mb-1.5 text-[12px] font-medium text-ink/60 dark:text-fog/60">{copy.groupLocations}</p>
            {locations.length === 0 ? (
              <p className="text-[12px] text-ink/65 dark:text-fog/65">{copy.groupNoLocationsYet}</p>
            ) : (
              <ul className="max-h-56 space-y-1 overflow-y-auto rounded-[8px] border border-ink/[0.06] p-2 dark:border-fog/[0.06]">
                {locations.map((l) => (
                  <li key={l.id}>
                    <label className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 transition hover:bg-ink/[0.03] dark:hover:bg-fog/[0.04]">
                      <input
                        type="checkbox"
                        checked={picked.includes(l.id)}
                        onChange={() => toggle(l.id)}
                        className="h-4 w-4 accent-deep-violet"
                      />
                      <span className="min-w-0 flex-1 truncate text-[13px] text-ink dark:text-fog">{l.name}</span>
                      <VerificationBadge verified={l.is_verified === true} copy={copy} />
                    </label>
                  </li>
                ))}
              </ul>
            )}
            {missingIds.length > 0 && (
              <p className="mt-1.5 text-[11px] text-amber-600 dark:text-amber-400">
                {missingIds.length} no longer connected
              </p>
            )}
          </div>

          {error && <p className="text-[12px] font-medium text-red-600 dark:text-red-400">{error}</p>}

          <div className="flex items-center gap-2 pt-1">
            <button onClick={save} disabled={busy} className="btn-primary disabled:opacity-50">
              {editing ? copy.groupSave : copy.newGroup}
            </button>
            {editing && (
              <button onClick={reset} className="rounded-[8px] px-3 py-2 text-[12px] font-semibold text-ink/65 transition hover:bg-ink/[0.04] dark:text-fog/65">
                {copy.groupCancel}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function SectionTitle({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <div className="mb-1">
      <h3 className="text-[16px] font-bold tracking-tight text-ink dark:text-fog">
        {title}
      </h3>
      <p className="mt-0.5 max-w-2xl text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
        {subtitle}
      </p>
    </div>
  );
}

function Field({ label, children, varies }: { label: string; children: React.ReactNode; varies?: boolean }) {
  return (
    <div>
      <label className="mb-1.5 flex items-center text-[11.5px] font-semibold text-ink/60 dark:text-fog/60">
        {label}
        {varies ? <VariesBadge /> : null}
      </label>
      {children}
    </div>
  );
}

function VariesBadge() {
  return (
    <span
      title="Different values across branches � saving will overwrite all of them"
      className="ml-1.5 inline-flex items-center rounded-full bg-amber-100 px-1.5 py-px align-middle text-[9px] font-bold uppercase tracking-wide text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
    >
      varies
    </span>
  );
}

/**
 * The value each branch currently holds, listed under the input in
 * "All branches" mode. The inputs start blank there (no single profile to
 * prefill from), so this is the only place the merchant can see what is
 * actually set per branch � and, after a save, proof it landed.
 */
function BranchValues({
  branches,
  values,
  missingLabel,
}: {
  branches: { id: string; name: string }[];
  values: Record<string, string>;
  missingLabel: string;
}) {
  if (branches.length < 2) return null;
  return (
    <ul className="mt-1.5 space-y-0.5 rounded-lg bg-ink/[0.03] p-2 dark:bg-fog/[0.04]">
      {branches.map((b) => {
        const v = (values[b.id] ?? "").trim();
        return (
          <li key={b.id} className="flex items-baseline gap-2 text-[11px] leading-snug">
            <span className="min-w-0 flex-1 truncate text-ink/65 dark:text-fog/65">
              {b.name}
            </span>
            <span
              className={`shrink-0 tabular-nums ${v ? "font-medium text-ink/70 dark:text-fog/70" : "italic text-ink/65 dark:text-fog/65"}`}
              dir="ltr"
            >
              {v || missingLabel}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function describeHours(
  regular: Record<string, { open: string; close: string; closed: boolean }>,
  copy: LocationsCopy
): string[] {
  const open = Object.entries(regular).filter(([, v]) => !v.closed);
  if (open.length === 0) return [copy.hoursAllClosed];
  const days = open
    .map(([d, v]) => `${dayLabel(d, copy)} ${v.open || "?"}�${v.close || "?"}`)
    .join(", ");
  return [copy.hoursSummary.replace("{days}", days)];
}

function EmptyState() {
  return (
    <div className="flex flex-col items-center py-10">
      <p className="text-[13px] text-ink/65 dark:text-fog/65">Select a location to manage.</p>
    </div>
  );
}

function LocationIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className={className}>
      <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0118 0z" />
      <circle cx="12" cy="10" r="3" />
    </svg>
  );
}

