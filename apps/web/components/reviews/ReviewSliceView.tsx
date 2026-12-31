"use client";

import type { ReactNode } from "react";

/**
 * Second-level view for one review summary card (all reviews, replied,
 * positive, unanswered, ...). Owns the internal breadcrumb back to the cards.
 */
export default function ReviewSliceView({
  label,
  count,
  backLabel,
  onBack,
  right,
  children,
}: {
  label: string;
  count: number;
  backLabel: string;
  onBack: () => void;
  right?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <nav
          aria-label={label}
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
            {label} ({count})
          </span>
        </nav>
        {right}
      </div>
      {children}
    </div>
  );
}
