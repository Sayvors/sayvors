"use client";

import type { ReactNode } from "react";

/*
 * Shared presentation primitives for the Meta channel hubs (Instagram and
 * Facebook) - one home so the two never drift into near-copies of the same
 * chip, skeleton, empty box or age formatter.
 *
 * The per-platform `ui.tsx` files re-export this module, so existing imports
 * (`./ui`, `../instagram/ui`) keep working unchanged.
 */

export const INK = "text-[var(--ui-text)]";
export const INK2 = "text-[var(--ui-ink-2)]";

let rtfAr: Intl.RelativeTimeFormat | null = null;

/**
 * Instagram-style compact age: 5m · 3h · 2d · 6w · 1y.
 *
 * With an Arabic locale it switches to `Intl.RelativeTimeFormat` so the
 * units read as real MSA ("قبل ٥ دقائق", "أمس") instead of Latin letter
 * suffixes bolted onto Arabic digits.
 */
export function timeAgo(iso: string | null, locale?: string): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const s = Math.max(1, Math.floor((Date.now() - then) / 1000));
  if (locale?.startsWith("ar")) {
    rtfAr ??= new Intl.RelativeTimeFormat("ar", { numeric: "auto" });
    const mins = Math.floor(s / 60);
    if (mins < 1) return "الآن";
    if (mins < 60) return rtfAr.format(-mins, "minute");
    const hours = Math.floor(mins / 60);
    if (hours < 24) return rtfAr.format(-hours, "hour");
    const days = Math.floor(hours / 24);
    if (days < 7) return rtfAr.format(-days, "day");
    const weeks = Math.floor(days / 7);
    if (weeks < 52) return rtfAr.format(-weeks, "week");
    return rtfAr.format(-Math.floor(weeks / 52), "year");
  }
  if (s < 60) return "now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h`;
  const d = Math.floor(h / 24);
  if (d < 7) return `${d}d`;
  const w = Math.floor(d / 7);
  if (w < 52) return `${w}w`;
  return `${Math.floor(w / 52)}y`;
}

/** Initial-in-a-circle, the stand-in for avatars the API never gives us. */
export function Avatar({ name }: { name: string }) {
  return (
    <span
      aria-hidden
      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--ui-line)] bg-[var(--ui-sunken)] text-[12px] font-bold text-[var(--ui-text)]"
    >
      {name.charAt(0).toUpperCase()}
    </span>
  );
}

export function Icon({ path, className }: { path: string; className: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className={className} fill="currentColor">
      <path d={path} />
    </svg>
  );
}

export const HEART_PATH =
  "M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z";
export const BUBBLE_PATH =
  "M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2z";

export const HeartIcon = ({ className }: { className: string }) => (
  <Icon path={HEART_PATH} className={className} />
);

export const BubbleIcon = ({ className }: { className: string }) => (
  <Icon path={BUBBLE_PATH} className={className} />
);

/** Substitutes `{name}` placeholders without pulling in the i18n machinery. */
export function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

/**
 * Every tab opens with the same header: a bold title, one sentence saying
 * what the section is for, and an optional chip on the right for counts or
 * live state.
 */
export function Section({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="ui-panel bg-[var(--ui-surface)] p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-[16px] font-bold leading-snug text-[var(--ui-text)]">
            {title}
          </h2>
          {description && (
            <p className={`mt-1 max-w-2xl text-[12.5px] leading-relaxed ${INK2}`}>
              {description}
            </p>
          )}
        </div>
        {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
      </div>
      <div className="mt-4">{children}</div>
    </section>
  );
}

/** Data chip: a read-only badge (hidden, scheduled, failed), never a button. */
export function Chip({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "danger";
}) {
  const toneClass =
    tone === "danger"
      ? "border-red-300 text-red-600 dark:border-red-500/40 dark:text-red-400"
      : "border-[var(--ui-line)] text-[var(--ui-ink-2)]";
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${toneClass}`}
    >
      {children}
    </span>
  );
}

/** Label above value - the number is what people scan, so it is the large part. */
export function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[8px] bg-[var(--ui-sunken)] px-3.5 py-3">
      <dt className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
        {label}
      </dt>
      <dd className="mt-1 font-display text-[20px] font-bold leading-none tabular-nums text-[var(--ui-text)]">
        {value}
      </dd>
    </div>
  );
}

/**
 * Empty state that says what will fill it and offers the next step - a bare
 * "No comments yet" leaves people stuck.
 */
export function EmptyState({
  icon,
  title,
  body,
  action,
}: {
  icon?: ReactNode;
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-5 py-9 text-center">
      {icon && (
        <span
          aria-hidden
          className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[var(--ui-sunken)]"
        >
          {icon}
        </span>
      )}
      <p className="mt-3 text-[15px] font-bold text-[var(--ui-text)]">{title}</p>
      <p className={`mx-auto mt-1.5 max-w-md text-[13px] leading-relaxed ${INK2}`}>
        {body}
      </p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

/** Load failure that keeps the section frame and offers the way back. */
export function ErrorPanel({
  message,
  onRetry,
  retryLabel,
}: {
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  return (
    <div
      role="alert"
      className="rounded-[8px] border border-[var(--ui-ink)] bg-[var(--ui-sunken)] p-4"
    >
      <p className={`text-[13px] font-semibold ${INK}`}>{message}</p>
      {onRetry && retryLabel && (
        <button
          type="button"
          onClick={onRetry}
          className="ui-btn mt-3 bg-[var(--ui-surface)] px-4 py-2 text-[12px] font-semibold text-[var(--ui-text)]"
        >
          {retryLabel}
        </button>
      )}
    </div>
  );
}

/**
 * Loading placeholder shaped like the list that is coming, so the layout
 * does not jump when the rows land. Announced once, not per bar.
 */
export function SkeletonRows({
  count = 3,
  height = "h-16",
  label,
}: {
  count?: number;
  height?: string;
  label: string;
}) {
  return (
    <div className="space-y-2" role="status" aria-busy="true">
      <span className="sr-only">{label}</span>
      {Array.from({ length: count }).map((_, i) => (
        <div
          key={i}
          aria-hidden
          className={`${height} animate-pulse rounded-[8px] bg-[var(--ui-sunken)]`}
        />
      ))}
    </div>
  );
}
