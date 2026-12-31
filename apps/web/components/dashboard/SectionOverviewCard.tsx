"use client";

import Link from "next/link";

/** Never render a failed or unloaded figure as 0. */
export const UNAVAILABLE = "—";

export interface SectionCardStat {
  label: string;
  value: number | string | null;
  tone?: "danger" | "ok";
}

export interface SectionCardBadge {
  text: string;
  tone: "ok" | "warn" | "pilot";
}

export interface SectionOverviewCardData {
  key: string;
  title: string;
  description: string;
  stats: SectionCardStat[];
  badge?: SectionCardBadge;
  dot?: boolean;
}

export function formatCardFigure(
  value: number | string | null | undefined,
  locale: string,
): string {
  if (value === null || value === undefined || value === "") return UNAVAILABLE;
  if (typeof value === "number") {
    return new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(value);
  }
  return value;
}

/** Distinct, simple line glyph per surface so cards are scannable at a glance. */
function CardGlyph({ kind }: { kind: string }) {
  const common = {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.8,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className: "h-5 w-5",
    "aria-hidden": true,
  };
  switch (kind) {
    case "performance":
      return (
        <svg {...common}>
          <path d="M4 19h16" />
          <rect x="5" y="11" width="3.5" height="8" rx="1" />
          <rect x="10.25" y="7" width="3.5" height="12" rx="1" />
          <rect x="15.5" y="4" width="3.5" height="15" rx="1" />
        </svg>
      );
    case "reviewRequests":
      return (
        <svg {...common}>
          <path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v9a2.5 2.5 0 0 1-2.5 2.5H9l-5 3V6.5Z" />
          <path d="m9.2 11.2 1.7 1.7 3.8-3.8" />
        </svg>
      );
    case "visibility":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="8.5" />
          <circle cx="12" cy="12" r="4.5" />
          <circle cx="12" cy="12" r="1" fill="currentColor" stroke="none" />
        </svg>
      );
    case "content":
      return (
        <svg {...common}>
          <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
          <circle cx="9" cy="9.5" r="1.5" />
          <path d="m4.5 17 4.7-4.5 3.4 3.2 3-2.8 4 3.6" />
        </svg>
      );
    case "scanningMonitoring":
      return (
        <svg {...common}>
          <circle cx="11" cy="11" r="7" />
          <path d="m16.5 16.5 4 4" />
          <circle cx="11" cy="11" r="3" />
        </svg>
      );
    case "branchChanges":
      return (
        <svg {...common}>
          <path d="M4 8h11l-3-3M20 16H9l3 3" />
          <path d="M17 8h3M4 16h3" />
        </svg>
      );
    case "alertsCases":
      return (
        <svg {...common}>
          <path d="M6 9a6 6 0 0 1 12 0c0 4 1.5 5.5 2 6H4c.5-.5 2-2 2-6Z" />
          <path d="M10 19a2 2 0 0 0 4 0" />
        </svg>
      );
    case "info":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="8.5" />
          <path d="M12 11v5" />
          <circle cx="12" cy="8" r="0.8" fill="currentColor" stroke="none" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <rect x="4" y="4" width="6.5" height="6.5" rx="1.5" />
          <rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5" />
          <rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5" />
          <rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5" />
        </svg>
      );
  }
}

/**
 * Shared clickable fact-and-figure card for section overview grids.
 * Solid white surface, soft top-left shadow stack, 3px focus ring, clay press.
 */
export default function SectionOverviewCard({
  data,
  href,
  onOpen,
  locale,
  openLabel,
  dotLabel,
  badges,
}: {
  data: SectionOverviewCardData;
  href: string;
  onOpen: () => void;
  locale: string;
  openLabel: string;
  dotLabel?: string;
  badges?: SectionCardBadge[];
}) {
  const cardBadges = badges && badges.length > 0 ? badges : data.badge ? [data.badge] : [];
  const badgeClass = (tone: SectionCardBadge["tone"]) =>
    tone === "pilot"
      ? "bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300"
      : tone === "ok"
        ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300"
        : "bg-amber-50 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300";

  return (
    <Link
      href={href}
      scroll={false}
      onClick={(event) => {
        event.preventDefault();
        onOpen();
      }}
      className="group flex h-full flex-col justify-between rounded-[32px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-6 text-left shadow-[inset_0_1px_0_rgba(255,255,255,0.95),inset_0_-1px_0_rgba(20,16,31,0.05),0_18px_38px_-20px_rgba(20,16,31,0.24)] transition duration-150 hover:-translate-y-1 active:translate-y-[2px] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-deep-violet"
    >
      <div>
        <div className="flex items-start justify-between gap-3">
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[16px] bg-deep-violet/[0.08] text-deep-violet dark:bg-violet-soft/15 dark:text-violet-soft">
            <CardGlyph kind={data.key} />
          </span>
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            {cardBadges.map((cardBadge) => (
              <span
                key={cardBadge.text}
                className={`inline-flex items-center rounded-full px-2.5 py-1 text-[10.5px] font-bold ${badgeClass(cardBadge.tone)}`}
              >
                {cardBadge.text}
              </span>
            ))}
            {data.dot && (
              <>
                <span
                  aria-hidden="true"
                  data-testid="section-tab-dot"
                  className="inline-flex h-2.5 w-2.5 shrink-0 animate-signal rounded-full bg-red-500 ring-2 ring-white shadow-[0_0_0_3px_rgba(239,68,68,0.28)]"
                />
                {dotLabel && <span className="sr-only">{dotLabel}</span>}
              </>
            )}
          </div>
        </div>

        <h2 className="mt-5 text-[16px] font-bold tracking-tight text-[var(--ui-text)]">
          {data.title}
        </h2>
        <p className="mt-1 text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
          {data.description}
        </p>

        <dl className="mt-5 grid grid-cols-2 gap-x-4 gap-y-4 border-t border-[var(--ui-line)] pt-4">
          {data.stats.map((stat) => (
            <div key={stat.label} className="min-w-0">
              <dt className="text-[10px] font-semibold uppercase tracking-[0.07em] text-[var(--ui-ink-2)]">
                {stat.label}
              </dt>
              <dd
                className={`mt-1 text-[21px] font-extrabold leading-tight tabular-nums ${
                  stat.tone === "danger"
                    ? "text-red-600 dark:text-red-400"
                    : stat.tone === "ok"
                      ? "text-emerald-700 dark:text-emerald-300"
                      : "text-[var(--ui-text)]"
                }`}
              >
                {formatCardFigure(stat.value, locale)}
              </dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="mt-6 flex items-center justify-between gap-3 border-t border-[var(--ui-line)] pt-4">
        <span className="text-[11.5px] font-bold text-deep-violet dark:text-violet-soft">
          {openLabel}
        </span>
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-deep-violet text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.25),0_4px_10px_-4px_rgba(61,29,110,0.55)] transition duration-150 group-hover:scale-105">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden>
            <path d="M9 18l6-6-6-6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
      </div>
    </Link>
  );
}

/** Back control from an opened card to its section's overview grid. */
export function SectionBackButton({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="mb-4 inline-flex items-center gap-1.5 rounded-full border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-ink-2)] transition hover:text-[var(--ui-text)] focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-deep-violet"
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3.5 w-3.5" aria-hidden>
        <path d="M15 18l-6-6 6-6" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      {label}
    </button>
  );
}
