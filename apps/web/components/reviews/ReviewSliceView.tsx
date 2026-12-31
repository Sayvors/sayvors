"use client";

import type { ReactNode } from "react";
import { sliceCopy, type ReviewSliceKey } from "./review-slices";

/**
 * Drill-down component for one fact card: an internal breadcrumb that names the
 * exact slice and count, an accurate description of what the slice includes,
 * and the filtered review list as children.
 */
export default function ReviewSliceView({
  slice,
  count,
  backLabel,
  onBack,
  locale,
  right,
  children,
}: {
  slice: ReviewSliceKey;
  count: number;
  backLabel: string;
  onBack: () => void;
  locale: string;
  right?: ReactNode;
  children: ReactNode;
}) {
  const copy = sliceCopy(locale);
  const fmt = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-2.5">
        <nav
          aria-label={copy.labels[slice]}
          className="flex items-center gap-1.5 text-[12px] text-ink/65 dark:text-fog/65"
        >
          <button
            type="button"
            onClick={onBack}
            className="font-medium hover:text-deep-violet focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-deep-violet/40"
          >
            {backLabel}
          </button>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3" aria-hidden>
            <path d="M9 18l6-6-6-6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="font-semibold text-ink dark:text-fog">
            {copy.labels[slice]} ({fmt(count)})
          </span>
        </nav>
        {right}
      </div>
      <p className="px-1 text-[11.5px] text-[var(--ui-ink-2)]">{copy.descriptions[slice]}</p>
      {children}
    </div>
  );
}
