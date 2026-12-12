"use client";

import type { ReactNode } from "react";
import { INK, INK2 } from "../instagram/ui";

/*
 * Presentation primitives for the Facebook hub — one home so Profile,
 * Messages, Posts and Comments open the same way instead of each inventing
 * its own header, empty box and error strip. Copy and data stay in the tabs;
 * only the shape lives here.
 */

export { INK, INK2 };

/**
 * Every tab opens with the same header: a bold title, one sentence saying
 * what the section is for (the single biggest readability win — four bare
 * "Posts"/"Comments" headings told people nothing), and an optional chip on
 * the right for counts or live state.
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
          <h2 className="text-[16px] font-bold leading-snug text-[var(--ui-ink)]">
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

/** Label above value — the number is what people scan, so it is the large part. */
export function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[8px] bg-[var(--ui-sunken)] px-3.5 py-3">
      <dt className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
        {label}
      </dt>
      <dd className="mt-1 text-[20px] font-bold leading-none tabular-nums text-[var(--ui-ink)]">
        {value}
      </dd>
    </div>
  );
}

/**
 * Empty state that says what will fill it and offers the next step — a bare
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
      <p className="mt-3 text-[15px] font-bold text-[var(--ui-ink)]">{title}</p>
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
          className="ui-btn mt-3 bg-[var(--ui-surface)] px-4 py-2 text-[12px] font-semibold text-[var(--ui-ink)]"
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

/** One-sentence explainer + count, used where a tab has no Section header. */
export function fill(
  s: string,
  vars: Record<string, string | number>,
): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}
