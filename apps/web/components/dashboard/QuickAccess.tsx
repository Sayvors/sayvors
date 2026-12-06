"use client";

import Link from "next/link";

import { useI18n } from "@/lib/i18n/I18nProvider";

/* The six places an owner opens between tasks. One hairline panel, each cell
 * a real tile: icon, label, and a chevron that only shows on hover/focus --
 * so the row reads as navigation, not as six more KPI cards. */

function Icon({ children }: { children: React.ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-[18px] w-[18px]"
      aria-hidden
    >
      {children}
    </svg>
  );
}

const ICONS = {
  verification: (
    <Icon>
      <path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6l7-3z" />
      <path d="M9 12l2 2 4-4" />
    </Icon>
  ),
  team: (
    <Icon>
      <circle cx="9" cy="8" r="3" />
      <path d="M3.5 20a5.5 5.5 0 0111 0" />
      <path d="M16 5.5a3 3 0 010 5.5M17.5 14.5A5.5 5.5 0 0121 20" />
    </Icon>
  ),
  settings: (
    <Icon>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2.5v3M12 18.5v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2.5 12h3M18.5 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" />
    </Icon>
  ),
  channels: (
    <Icon>
      <path d="M9 3v5a3 3 0 003 3h6" />
      <path d="M15 21v-5a3 3 0 00-3-3H6" />
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="18" cy="18" r="2.5" />
    </Icon>
  ),
  billing: (
    <Icon>
      <rect x="2.5" y="5" width="19" height="14" rx="2.5" />
      <path d="M2.5 10h19M6.5 15h4" />
    </Icon>
  ),
  locations: (
    <Icon>
      <path d="M12 21s7-5.1 7-11a7 7 0 10-14 0c0 5.9 7 11 7 11z" />
      <circle cx="12" cy="10" r="2.5" />
    </Icon>
  ),
} as const;

export default function QuickAccess() {
  const { t } = useI18n();
  const copy = t.dashboard.quickAccess;
  const items = [
    { href: "/dashboard/verification", label: copy.verification, icon: ICONS.verification },
    { href: "/dashboard/team", label: copy.team, icon: ICONS.team },
    { href: "/dashboard/settings", label: copy.settings, icon: ICONS.settings },
    { href: "/dashboard/channels", label: copy.channels, icon: ICONS.channels },
    { href: "/dashboard/billing", label: copy.billing, icon: ICONS.billing },
    { href: "/dashboard/locations", label: copy.locations, icon: ICONS.locations },
  ];

  return (
    <section
      aria-label={copy.title}
      className="overflow-hidden rounded-[12px] border border-ink/[0.07] bg-white shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none"
    >
      <div className="flex items-center gap-2 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
        <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-deep-violet dark:bg-violet-soft" />
        <p className="font-mono text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/40 dark:text-fog/40">
          {copy.title}
        </p>
      </div>
      <div className="grid grid-cols-2 gap-px bg-ink/[0.06] dark:bg-fog/[0.06] sm:grid-cols-3 lg:grid-cols-6">
        {items.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className="group flex min-w-0 flex-col gap-2.5 bg-white p-4 outline-none transition hover:bg-[#FAF8FE] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-deep-violet dark:bg-[#1d1636] dark:hover:bg-violet-soft/[0.05]"
          >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] bg-deep-violet/[0.07] text-deep-violet shadow-[inset_0_1px_0_rgba(255,255,255,0.85)] transition group-hover:bg-deep-violet group-hover:text-white group-hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.2),0_6px_14px_-6px_rgba(61,29,110,0.55)] dark:bg-violet-soft/[0.08] dark:text-violet-soft dark:shadow-none dark:group-hover:bg-violet-soft dark:group-hover:text-ink">
              {item.icon}
            </span>
            <span className="flex items-center justify-between gap-1">
              <span className="truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                {item.label}
              </span>
              <svg
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                aria-hidden
                className="h-3 w-3 shrink-0 text-ink/20 transition group-hover:translate-x-0.5 group-hover:text-deep-violet dark:text-fog/25 dark:group-hover:text-violet-soft"
              >
                <path d="M5.5 3l5 5-5 5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
          </Link>
        ))}
      </div>
    </section>
  );
}
