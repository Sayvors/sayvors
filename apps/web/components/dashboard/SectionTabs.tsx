"use client";

import Link from "next/link";

export interface SectionTabItem {
  key: string;
  label: string;
  href: string;
  active?: boolean;
}

/**
 * Accessible section tab bar (real links so tabs are deep-linkable and
 * preserve the new IA's URL contract). RTL-safe: flex order follows dir.
 */
export default function SectionTabs({
  tabs,
  ariaLabel,
}: {
  tabs: SectionTabItem[];
  ariaLabel: string;
}) {
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className="mb-4 flex w-full gap-1 overflow-x-auto rounded-[8px] bg-ink/[0.04] p-1 dark:bg-fog/[0.06] sm:w-auto sm:self-start"
    >
      {tabs.map((tab) => (
        <Link
          key={tab.key}
          href={tab.href}
          role="tab"
          aria-selected={Boolean(tab.active)}
          scroll={false}
          className={`inline-flex min-h-9 shrink-0 items-center rounded-[6px] px-3.5 py-1.5 text-[12px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
            tab.active
              ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog"
              : "text-ink/65 hover:bg-white/60 hover:text-ink/80 dark:text-fog/65 dark:hover:bg-ink/40"
          }`}
        >
          {tab.label}
        </Link>
      ))}
    </div>
  );
}
