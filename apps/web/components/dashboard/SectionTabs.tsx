"use client";

import Link from "next/link";
import { useI18n } from "@/lib/i18n/I18nProvider";

export interface SectionTabItem {
  key: string;
  label: string;
  href: string;
  active?: boolean;
  /** Red attention dot (e.g. open alerts). */
  dot?: boolean;
  /** Screen-reader text for the attention dot. */
  dotLabel?: string;
  /** Shows a "Pilot" badge when granted per account (Q2). */
  pilot?: boolean;
}

/**
 * Accessible section tab bar (real links so tabs are deep-linkable and
 * preserve the new IA's URL contract). RTL-safe: flex order follows dir.
 */
export default function SectionTabs({
  tabs,
  ariaLabel,
  className = "mb-4",
}: {
  tabs: SectionTabItem[];
  ariaLabel: string;
  className?: string;
}) {
  const { t } = useI18n();
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={`flex w-full gap-1 overflow-x-auto rounded-[8px] bg-ink/[0.04] p-1 dark:bg-fog/[0.06] sm:w-auto sm:self-start ${className}`}
    >
      {tabs.map((tab) => (
        <Link
          key={tab.key}
          href={tab.href}
          role="tab"
          aria-selected={Boolean(tab.active)}
          scroll={false}
          className={`inline-flex min-h-8 shrink-0 items-center rounded-[6px] px-2.5 py-1 text-[11px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 sm:min-h-9 sm:px-3.5 sm:py-1.5 sm:text-[12px] ${
            tab.active
              ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog"
              : "text-ink/65 hover:bg-white/60 hover:text-ink/80 dark:text-fog/65 dark:hover:bg-ink/40"
          }`}
        >
          {tab.label}
          {tab.pilot && (
            <span className="ms-1.5 rounded-full bg-amber-100 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
              {t.ia.pilotLabel}
            </span>
          )}
          {tab.dot && (
            <>
              <span
                aria-hidden="true"
                data-testid="section-tab-dot"
                className="ms-1.5 inline-flex h-2 w-2 shrink-0 animate-signal rounded-full bg-red-500 ring-2 ring-white shadow-[0_0_0_3px_rgba(239,68,68,0.28)] dark:ring-ink"
              />
              {tab.dotLabel && <span className="sr-only">{tab.dotLabel}</span>}
            </>
          )}
        </Link>
      ))}
    </div>
  );
}
