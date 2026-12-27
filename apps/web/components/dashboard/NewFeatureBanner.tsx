"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";

/* Small "new feature" announcement that sits at the top of a page, below the
 * page guide. Dismissal is remembered per feature id in this browser, so a
 * feature is announced once and never nags again.
 *
 * Usage:
 *   <NewFeatureBanner
 *     id="focused-keywords-v1"
 *     title="Focused keywords"
 *     body="Track what people say about one topic across every location."
 *     href="/dashboard/benchmark/compare"
 *     linkLabel="Try it"
 *   />
 *
 * Keep `id` stable per announcement and bump the suffix for a re-launch.
 */

const STORAGE_PREFIX = "sayvors.feature-seen:";

export interface NewFeatureBannerProps {
  /** Stable id; dismissal is remembered per id in this browser. */
  id: string;
  title: string;
  body?: string;
  href?: string;
  linkLabel?: string;
  onDismiss?: () => void;
  /** Slim one-line variant for dense surfaces like the home dashboard. */
  compact?: boolean;
  className?: string;
}

export default function NewFeatureBanner({
  id,
  title,
  body,
  href,
  linkLabel,
  onDismiss,
  compact = false,
  className = "",
}: NewFeatureBannerProps) {
  const { t } = useI18n();
  const [visible, setVisible] = useState(false);

  // Read storage after mount: rendering it during SSR would hydration-mismatch.
  useEffect(() => {
    try {
      setVisible(window.localStorage.getItem(STORAGE_PREFIX + id) !== "1");
    } catch {
      setVisible(true);
    }
  }, [id]);

  if (!visible) return null;

  const dismiss = () => {
    setVisible(false);
    try {
      window.localStorage.setItem(STORAGE_PREFIX + id, "1");
    } catch {
      /* private mode: dismiss for this view only */
    }
    onDismiss?.();
  };

  return (
    <div
      role="note"
      aria-label={title}
      className={`flex items-center rounded-[8px] border border-deep-violet/20 bg-deep-violet/[0.06] dark:border-violet-soft/25 dark:bg-violet-soft/[0.08] ${
        compact ? "gap-2 px-2.5 py-1.5" : "items-start gap-3 px-3.5 py-2.5"
      } ${className}`}
    >
      <span
        aria-hidden
        className={`flex shrink-0 items-center justify-center rounded-full bg-deep-violet text-white ${
          compact ? "h-5 w-5" : "mt-0.5 h-6 w-6"
        }`}
      >
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-3.5 w-3.5">
          <path d="M10 3v3M10 14v3M3 10h3M14 10h3M5.5 5.5l2 2M12.5 12.5l2 2M14.5 5.5l-2 2M7.5 12.5l-2 2" strokeLinecap="round" />
        </svg>
      </span>
      <div className="min-w-0 flex-1">
        <p
          className={`flex items-center gap-1.5 font-bold text-deep-violet dark:text-violet-soft ${
            compact ? "text-[11.5px]" : "flex-wrap text-[12.5px]"
          }`}
        >
          <span className="truncate">{title}</span>
          <span className="shrink-0 rounded-full bg-deep-violet px-1.5 py-px text-[9px] font-bold uppercase tracking-wide text-white">
            {t.common.new}
          </span>
        </p>
        {body ? (
          <p
            className={`mt-0.5 text-ink/65 dark:text-fog/70 ${
              compact
                ? "line-clamp-1 text-[10.5px] leading-snug"
                : "text-[11.5px] leading-relaxed"
            }`}
          >
            {body}
          </p>
        ) : null}
      </div>
      {href && linkLabel ? (
        <Link
          href={href}
          onClick={dismiss}
          className={`inline-flex shrink-0 items-center gap-1 rounded-[8px] bg-deep-violet font-bold text-white outline-none transition hover:bg-deep-violet/90 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 ${
            compact ? "px-2 py-0.5 text-[10.5px]" : "mt-1.5 px-2.5 py-1 text-[11px]"
          }`}
        >
          {linkLabel}
          <span aria-hidden>→</span>
        </Link>
      ) : null}
      <button
        type="button"
        onClick={dismiss}
        aria-label={t.common.dismiss}
        className={`flex shrink-0 items-center justify-center rounded-full text-deep-violet/60 outline-none transition hover:bg-deep-violet/10 hover:text-deep-violet focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 dark:text-violet-soft/60 dark:hover:bg-violet-soft/10 dark:hover:text-violet-soft ${
          compact ? "h-5 w-5" : "h-6 w-6"
        }`}
      >
        <svg viewBox="0 0 14 14" className="h-2.5 w-2.5" aria-hidden>
          <path d="M2 2l10 10M12 2L2 12" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      </button>
    </div>
  );
}
